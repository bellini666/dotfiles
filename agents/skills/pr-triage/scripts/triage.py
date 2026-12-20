"""Triage open pull requests into a private GitHub Project.

Subcommands: setup (build, verify or prune the project), collect (write per-PR dossiers,
author files and a run plan), ingest (copy verdicts out of classifier transcripts),
apply (validate verdicts and write them to the project).
Stdlib only; every GitHub call goes through the `gh` CLI.
"""

import argparse
import collections
import datetime as dt
import hashlib
import json
import pathlib
import re
import statistics
import subprocess
import sys
import time
import tomllib
from typing import NotRequired, TypedDict, cast

HERE = pathlib.Path(__file__).resolve().parent
RUBRIC = HERE.parent / "references" / "rubric.md"
REST_VERSION = "2026-03-10"
SIZE_LINES = (10, 50, 250, 1000)
SIZE_FILES = (1, 3, 10, 30)
# Short lines let the classifier page a large dossier with Read offsets.
LINE_CAP = 1000
BATCH_FILES = 8
BATCH_BYTES = 250_000
# GitHub asks clients to wait at least a second between mutations to stay under secondary rate limits.
MUTATION_GAP = 1.0
# Secondary limits allow 2,000 GraphQL points a minute and each mutation costs 5, so pace 0.15 s per aliased mutation.
POINTS_GAP = 60 * 5 / 2000
# Search allows 30 requests a minute.
SEARCH_GAP = 2.0
RETRIES = 3
ITEMS_PER_WRITE = 5
ABANDONED_DAYS = 90
CREATE_MUTATION = re.compile(r"^\s*mutation\b.*\bcreate[A-Z]\w*\(", re.DOTALL)
# Author signal thresholds: anti-slop's 30% merge ratio; a burst is many unrelated repos in a month.
NEW_ACCOUNT_DAYS = 90
BURST_PRS_30D = 10
BURST_REPOS_30D = 5
MERGE_RATIO_MIN_SAMPLE = 5
LOW_MERGE_RATIO = 0.3
REJECTED_HERE_CLOSES = 2
TEST_PATH = re.compile(r"(^|/)tests?/|(^|/)test_[^/]*$|_test\.[^/]+$")
SKIPPED_DIFF = re.compile(r"\.lock$|(^|/)(package-lock\.json|pnpm-lock\.yaml)$|\.(snap|ambr)$|(^|/)_*snapshots_*/")
SUPPORT_PATH = re.compile(rf"{TEST_PATH.pattern}|{SKIPPED_DIFF.pattern}|(^|/)docs?/|\.(md|rst)$|^\.github/")
BODY_REF = r"(?<![\w/])#(\d+)\b"
STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "into",
        "when",
        "that",
        "this",
        "not",
        "are",
        "was",
        "use",
        "add",
        "adds",
        "added",
        "fix",
        "fixes",
        "fixed",
        "support",
        "allow",
        "make",
        "update",
        "handle",
        "feat",
        "chore",
        "docs",
        "refactor",
        "test",
        "tests",
        "issue",
        "bug",
    }
)

type Option = tuple[str, str]
type FieldValues = dict[str, str | list[str]]

STATUSES: dict[str, Option] = {
    "Untriaged": ("GRAY", "Not classified yet"),
    "Quick win": ("GREEN", "Small and wanted; review and merge in one sitting"),
    "Review": ("BLUE", "Wanted work that needs a dedicated review"),
    "Decide": ("YELLOW", "Needs a yes/no or a design call before any review"),
    "Salvage": ("ORANGE", "Real problem, but the PR is unusable as written"),
    "Close": ("RED", "Slop, superseded, abandoned or already declined"),
    "Done": ("GRAY", "Closed or merged"),
}
CATEGORY_STATUS = {"quick": "Quick win", "review": "Review", "decide": "Decide", "salvage": "Salvage", "close": "Close"}
# Stamps written before the lane change hold these letters; cards still on the old options stay bot-owned.
LEGACY_STATUS = {
    "A": "A · Slop",
    "B": "B · Salvage?",
    "C": "C · Quick win",
    "D": "D · Heavy review",
    "E": "E · Maintainer-backed",
}
CLOSE_REASONS = ("slop", "superseded", "abandoned", "declined")
CONFIDENCES = ("High", "Medium", "Low")
WAITING = ("Maintainer", "Author")
ACCOUNT_SIGNALS = ("new-account", "pr-burst", "low-merge-ratio", "rejected-here", "returning-contributor")
PR_SIGNALS = (
    "no-release-file",
    "no-issue",
    "ci-failing",
    "no-tests",
    "draft",
    "conflicts",
    "abandoned",
    "from-default-branch",
    "no-maintainer-edits",
    "competing-pr",
    "maintainer-approved",
    "maintainer-commit",
    "changes-requested",
    "maintainer-engaged",
)
MECHANICAL_SIGNALS = ACCOUNT_SIGNALS + PR_SIGNALS
JUDGMENT_SIGNALS = (
    "cosmetic-churn",
    "unrelated-changes",
    "duplicate",
    "description-mismatch",
    "templated-cross-repo",
    "over-engineered",
    "hard-to-review",
    "clear-scope",
    "real-bug",
    "agreed-feature",
    "implements-maintainer-design",
    "conflicts-with-decision",
    "needs-discussion",
    "touches-core",
)
A_CONTENT_SIGNALS = {"cosmetic-churn", "unrelated-changes", "duplicate", "description-mismatch"}
A_ACCOUNT_SIGNALS = {"pr-burst", "low-merge-ratio", "rejected-here", "templated-cross-repo"}
AUTHOR_BLOCKERS = {"draft", "conflicts", "no-release-file", "ci-failing"}
ADOPT_SIGNALS = {"agreed-feature", "implements-maintainer-design", "real-bug"}
SIZES = ("XS", "S", "M", "L", "XL")
QUICK_SIZES = ("XS", "S")
FOLLOW_UPS = ("Author answered", "Maintainer engaged", "Untouched", "Awaiting author")
NOTE_PARTS = (("why", "Why", 180), ("risk", "Risk", 80), ("next", "Next", 50))


def options(names: tuple[str, ...], color: str = "GRAY") -> dict[str, Option]:
    return dict.fromkeys(names, (color, ""))


FIELDS: dict[str, tuple[str, dict[str, Option] | None]] = {
    "Status": ("SINGLE_SELECT", STATUSES),
    "Confidence": ("SINGLE_SELECT", {"High": ("GREEN", ""), "Medium": ("YELLOW", ""), "Low": ("RED", "")}),
    "Alt lane": (
        "SINGLE_SELECT",
        {name: (color, "") for name, (color, _) in STATUSES.items() if name in CATEGORY_STATUS.values()},
    ),
    "Waiting on": ("SINGLE_SELECT", {"Maintainer": ("BLUE", ""), "Author": ("GRAY", "")}),
    "Follow-up": ("SINGLE_SELECT", options(FOLLOW_UPS)),
    "Size": ("SINGLE_SELECT", options(SIZES)),
    "Signals": ("MULTI_SELECT", options(MECHANICAL_SIGNALS) | options(JUDGMENT_SIGNALS, "PURPLE")),
    "Notes": ("TEXT", None),
    "Author active": ("DATE", None),
    "Maintainer active": ("DATE", None),
    "Triaged on": ("DATE", None),
    "Bot verdict": ("SINGLE_SELECT", {name: (color, "") for name, (color, _) in STATUSES.items()}),
    "Triage stamp": ("TEXT", None),
}
TABLE_FIELDS = (
    "Title",
    "Repository",
    "Status",
    "Confidence",
    "Alt lane",
    "Size",
    "Waiting on",
    "Signals",
    "Notes",
    "Author active",
    "Maintainer active",
)
VIEWS = (
    ("Board", "board", "is:open", TABLE_FIELDS, "Author active", "desc"),
    ("All open", "table", "is:open", TABLE_FIELDS, "Author active", "desc"),
    ("Our turn", "table", "is:open waiting-on:Maintainer", TABLE_FIELDS, "Maintainer active", "asc"),
    ("Quick wins", "table", 'is:open status:"Quick win"', TABLE_FIELDS, "Author active", "desc"),
    ("Decide", "table", "is:open status:Decide", TABLE_FIELDS, "Author active", "desc"),
    ("Close queue", "table", "is:open status:Close", TABLE_FIELDS, "Author active", "asc"),
    ("Stale", "table", "is:open -status:Close", TABLE_FIELDS, "Author active", "asc"),
    (
        "Maintainer-backed",
        "table",
        "is:open signals:maintainer-approved,maintainer-commit,agreed-feature,implements-maintainer-design",
        TABLE_FIELDS,
        "Maintainer active",
        "asc",
    ),
    (
        "Merge-ready",
        "table",
        "is:open signals:maintainer-approved -signals:ci-failing,conflicts,draft,no-release-file",
        TABLE_FIELDS,
        "Maintainer active",
        "asc",
    ),
    ("Low confidence", "table", "is:open confidence:Low", (*TABLE_FIELDS, "Bot verdict"), "Confidence", "asc"),
)
VIEW_GROUPS = {"Quick wins": "Follow-up"}
README_TEMPLATE = """Private PR triage board, filled by the `pr-triage` skill.

```toml
repos = ["OWNER/REPO"]
maintainer_team = "core"
trusted_teams = []
exclude_authors = ["pre-commit-ci", "renovate", "dependabot"]
# release_file = "RELEASE.md"
```
"""
WORKFLOWS = {
    "Item added to project": "set Status to Untriaged",
    "Item reopened": "set Status to Untriaged",
    "Item closed": "set Status to Done",
    "Pull request merged": "set Status to Done",
    "Auto-archive items": "filter `is:closed updated:<@today-14d`",
}
UNVERIFIABLE = (
    """The API can't read these; check them once in the project UI:
- Settings > Manage access: base role "No access".
- Workflows: """
    + "; ".join(f"{name}: {what}" for name, what in WORKFLOWS.items())
    + """; Auto-add: filter `is:pr is:open`."""
)

FIELD_NAME = "field { ... on ProjectV2FieldCommon { name } }"
ITEM_FIELDS = f"""
  id isArchived project {{ id }}
  fieldValues(first: 30) {{ nodes {{
    ... on ProjectV2ItemFieldSingleSelectValue {{ name {FIELD_NAME} }}
    ... on ProjectV2ItemFieldTextValue {{ text {FIELD_NAME} }}
    ... on ProjectV2ItemFieldDateValue {{ date {FIELD_NAME} }}
    ... on ProjectV2ItemFieldMultiSelectValue {{ options {{ name }} {FIELD_NAME} }}
  }} }}
"""
WHO = "author { __typename login }"
COMMENTS = f"comments(last: 30) {{ totalCount nodes {{ {WHO} body createdAt }} }}"
ITEM_COMMON = f"number url title body {WHO} labels(first: 10) {{ nodes {{ name }} }} {COMMENTS}"
ISSUE_FIELDS = f"{ITEM_COMMON} state stateReason"
LINKED_PR_FIELDS = f"{ITEM_COMMON} state merged"
DISCUSSION_FIELDS = f"{ITEM_COMMON} closed stateReason"
RELATED_FIELDS = f"""
  ... on Issue {{ number url title state stateReason createdAt repository {{ nameWithOwner }}
    labels(first: 10) {{ nodes {{ name }} }} {COMMENTS} }}
  ... on PullRequest {{ number url title state merged createdAt repository {{ nameWithOwner }}
    labels(first: 10) {{ nodes {{ name }} }} {COMMENTS} }}
  ... on Discussion {{ number url title closed stateReason createdAt repository {{ nameWithOwner }}
    labels(first: 10) {{ nodes {{ name }} }} {COMMENTS} }}
"""
CLOSER = "timelineItems(itemTypes: CLOSED_EVENT, last: 1) { nodes { ... on ClosedEvent { actor { login } } } }"
PR_FIELDS = f"""
  id number title body url state merged isDraft createdAt lastEditedAt headRefName headRefOid mergeable
  maintainerCanModify additions deletions changedFiles authorAssociation
  author {{ __typename login ... on User {{ createdAt }} }}
  headRepositoryOwner {{ login }}
  baseRefName
  statusCheckRollup {{ state }}
  files(first: 100) {{ nodes {{ path additions deletions }} }}
  commits(last: 30) {{ totalCount nodes {{ commit {{
    messageHeadline authoredDate committedDate
    parents {{ totalCount }}
    author {{ user {{ login }} }}
    signature {{ isValid signer {{ login }} }}
  }} }} }}
  closingIssuesReferences(first: 5) {{ nodes {{ {ISSUE_FIELDS} }} }}
  reviews(last: 20) {{ nodes {{ {WHO} state body submittedAt }} }}
  reviewThreads(last: 30) {{ nodes {{ isResolved path comments(first: 5) {{ nodes {{ {WHO} body createdAt }} }} }} }}
  comments(last: 20) {{ totalCount nodes {{ {WHO} body createdAt }} }}
  {CLOSER}
  projectItems(first: 10, includeArchived: true) {{ nodes {{ {ITEM_FIELDS} }} }}
"""
AUTHOR_PR = f"""... on PullRequest {{ number url title state merged createdAt closedAt
  repository {{ nameWithOwner }} {CLOSER} comments(last: 10) {{ nodes {{ {WHO} body createdAt }} }} }}"""
EXTERNAL_PR = """... on PullRequest { title state merged createdAt closedAt additions deletions
  repository { nameWithOwner stargazerCount } }"""


class Id(TypedDict):
    id: str


class Login(TypedDict):
    login: str


class Named(TypedDict):
    name: str


Author = TypedDict("Author", {"__typename": str, "login": str, "createdAt": NotRequired[str]})


class Nodes[T](TypedDict):
    nodes: list[T]


class Counted[T](TypedDict):
    totalCount: int
    nodes: list[T]


class FileNode(TypedDict):
    path: str
    additions: int
    deletions: int


class Signature(TypedDict):
    isValid: bool
    signer: Login | None


class CommitAuthor(TypedDict):
    user: Login | None


class Commit(TypedDict):
    messageHeadline: str
    authoredDate: str
    committedDate: str
    parents: Counted[object]
    author: CommitAuthor | None
    signature: Signature | None


class CommitNode(TypedDict):
    commit: Commit


class Comment(TypedDict):
    author: Author | None
    body: str
    createdAt: str


class Review(TypedDict):
    author: Author | None
    state: str
    body: str
    submittedAt: str


class Thread(TypedDict):
    isResolved: bool
    path: str
    comments: Nodes[Comment]


class Issue(TypedDict):
    """An issue, pull request or discussion as the item queries return it."""

    number: int
    title: str
    labels: Nodes[Named]
    comments: Counted[Comment]
    url: NotRequired[str]
    body: NotRequired[str]
    author: NotRequired[Author | None]
    state: NotRequired[str]
    stateReason: NotRequired[str | None]
    merged: NotRequired[bool]
    closed: NotRequired[bool]
    createdAt: NotRequired[str]
    repository: NotRequired[dict[str, str]]


class Closer(TypedDict):
    actor: Login | None


class FieldValue(TypedDict, total=False):
    name: str
    text: str
    date: str
    options: list[Named]
    field: Named


class ProjectItemNode(TypedDict):
    id: str
    isArchived: bool
    project: Id
    fieldValues: Nodes[FieldValue]
    content: NotRequired[dict[str, str] | None]


class PageInfo(TypedDict):
    hasNextPage: bool
    endCursor: str | None


class ItemPage(TypedDict):
    pageInfo: PageInfo
    nodes: list[ProjectItemNode]


class Rollup(TypedDict):
    state: str


class PullRequest(TypedDict):
    id: str
    number: int
    title: str
    body: str
    url: str
    state: str
    merged: bool
    isDraft: bool
    createdAt: str
    lastEditedAt: str | None
    headRefName: str
    headRefOid: str
    mergeable: str
    maintainerCanModify: bool
    additions: int
    deletions: int
    changedFiles: int
    authorAssociation: str
    author: Author | None
    headRepositoryOwner: Login | None
    baseRefName: str
    statusCheckRollup: Rollup | None
    files: Nodes[FileNode]
    commits: Counted[CommitNode]
    closingIssuesReferences: Nodes[Issue]
    reviews: Nodes[Review]
    reviewThreads: Nodes[Thread]
    comments: Counted[Comment]
    timelineItems: Nodes[Closer]
    projectItems: Nodes[ProjectItemNode]


class PrPage(TypedDict):
    pageInfo: PageInfo
    nodes: list[PullRequest]


class OptionNode(TypedDict):
    id: str
    name: str


class FieldNode(TypedDict):
    id: str
    databaseId: int
    name: str
    dataType: str
    options: NotRequired[list[OptionNode]]
    multiSelectOptions: NotRequired[list[OptionNode]]


class ProjectNode(TypedDict):
    id: str
    url: str
    readme: str | None
    public: bool
    fields: Nodes[FieldNode]
    views: Nodes[dict[str, str]]


class SortNode(TypedDict):
    direction: str
    field: Named


class ViewNode(TypedDict):
    id: str
    name: str
    layout: str
    filter: str | None
    fields: Nodes[Named]
    groupByFields: Nodes[Named]
    sortByFields: Nodes[SortNode]


class WorkflowNode(TypedDict):
    name: str
    enabled: bool


class SetupNode(TypedDict):
    views: Nodes[ViewNode]
    workflows: Nodes[WorkflowNode]


class OwnerNode(TypedDict):
    id: str
    projectV2: ProjectNode | None


class SearchPr(TypedDict, total=False):
    number: int
    url: str
    title: str
    state: str
    merged: bool
    createdAt: str
    closedAt: str | None
    additions: int
    deletions: int
    repository: dict[str, str | int]
    timelineItems: Nodes[Closer]
    comments: Nodes[Comment]


class Search[T](TypedDict, total=False):
    issueCount: int
    discussionCount: int
    nodes: list[T | None]


class Context(TypedDict, total=False):
    name: str
    context: str
    conclusion: str | None
    state: str
    isRequired: bool


class Blob(TypedDict, total=False):
    text: str


class GqlError(TypedDict):
    message: str
    path: NotRequired[list[str | int]]


class Response(TypedDict):
    data: object
    errors: NotRequired[list[GqlError]]


class Field(TypedDict):
    id: str
    databaseId: int
    type: str
    options: dict[str, str]


class Project(TypedDict):
    id: str
    url: str
    readme: str
    public: bool
    fields: dict[str, Field]
    views: dict[str, str]


class Config(TypedDict):
    repos: list[str]
    maintainer_team: str
    trusted_teams: list[str]
    exclude_authors: list[str]
    release_file: str | None


class Profile(TypedDict):
    """Author track record in the 90 days before the PR was opened, and in the org up to then."""

    known: bool
    window_end: str
    account_age_days: int | None
    org_prs: int
    org_merged: int
    org_closed_by_core_last_year: int
    org_first_pr: str | None
    org_issues: int
    org_discussions: int
    ext_prs_90d: int
    ext_sampled: int
    ext_prs_30d: int
    ext_repos_30d: int
    ext_closed_sampled: int
    ext_merge_ratio: float | None
    ext_median_hours_to_unmerged_close: float | None
    ext_repeated_title_share: float | None


class ItemState(TypedDict):
    id: str
    archived: bool
    values: dict[str, str]


class Stamp(TypedDict):
    state: str
    notes: set[str]
    verdicts: set[str]


class Entry(TypedDict):
    who: str
    login: str | None
    at: str
    body: str
    state: NotRequired[str]


class ThreadEntry(TypedDict):
    path: str
    resolved: bool
    comments: list[Entry]


class Item(TypedDict):
    ref: str
    kind: str
    title: str
    state: str
    state_reason: str | None
    labels: list[str]
    created: NotRequired[str]
    opened_by: NotRequired[str]
    body: NotRequired[list[str]]
    comments: list[Entry]


class Sibling(TypedDict):
    pr: str
    title: str
    author: str
    size: str
    checks: str | None
    created: str
    core_reviews: dict[str, str]


class Facts(TypedDict):
    url: str
    draft: bool
    created: str
    size: str
    source_lines: int
    source_files: int
    additions: int
    deletions: int
    changed_files: int
    author_association: str
    author_is_trusted: bool
    author: Profile
    author_file: str
    author_open_prs_in_run: int
    checks: str | None
    failing_checks: list[str]
    mergeable: str
    head_branch: str
    commits: int
    competing_prs: list[str]
    core_reviews: dict[str, str]
    core_approved: bool
    core_commit: bool
    author_active: str
    maintainer_active: str | None
    follow_up: str
    signals: list[str]
    guidelines_file: str


class Untrusted(TypedDict):
    title: str
    body: list[str]
    files: list[str]
    commit_headlines: list[str]
    reviews: list[Entry]
    threads: list[ThreadEntry]
    comments: list[Entry]
    linked: list[Item]
    related: list[Item]
    competing: list[Sibling]
    diff: list[str]


class Meta(TypedDict):
    pr_id: str
    repo: str
    item: ItemState | None
    state_hash: str
    trusted: bool
    open: bool
    refs: list[str]
    pr_refs: list[str]
    core_refs: list[str]


class Dossier(TypedDict):
    pr: str
    facts: Facts
    untrusted: Untrusted
    meta: Meta


class Verdict(TypedDict):
    category: str
    status: str
    alt_lane: str
    close_reason: str | None
    confidence: str
    waiting_on: str
    signals: list[str]
    notes: str
    size: str
    author_active: str
    maintainer_active: str
    follow_up: str


class PlanEntry(TypedDict):
    pr: str
    dossier: str
    outcome: str


class Skipped(TypedDict):
    pr: str
    reason: str


class Archive(TypedDict):
    pr: str
    item: str


class Refresh(TypedDict):
    pr: str
    item: str
    values: FieldValues


class Plan(TypedDict):
    url: str
    as_of: bool
    classify: list[PlanEntry]
    batches: list[list[str]]
    skipped: list[Skipped]
    archive: list[Archive]
    refresh: list[Refresh]


type Row = tuple[str, str, Verdict, bool, list[str], str]


class GhError(RuntimeError):
    pass


def gh(*args: str, stdin: str | None = None, graphql_body: bool = False) -> str:
    result = subprocess.run(["gh", *args], input=stdin, capture_output=True, text=True, check=False)
    # gh exits 1 on GraphQL errors too; graphql() inspects those bodies itself.
    if result.returncode != 0 and not graphql_body:
        msg = f"gh {' '.join(args[:3])}: {(result.stderr or result.stdout).strip()[:500]}"
        raise GhError(msg)
    return result.stdout


def graphql(query: str, *, partial: bool = False, **variables: object) -> Response:
    if query.lstrip().startswith("mutation"):
        time.sleep(MUTATION_GAP)
    elif "search(" in query:
        time.sleep(SEARCH_GAP)
    payload = json.dumps({"query": query, "variables": variables})
    for attempt in range(RETRIES):
        out = gh("api", "graphql", "--input", "-", stdin=payload, graphql_body=True)
        try:
            body = json.loads(out)
        except json.JSONDecodeError:
            body = None
        problem = (json.dumps([body.get("errors"), body.get("message")]) if isinstance(body, dict) else out).lower()
        if "rate limit" in problem and attempt < RETRIES - 1:
            time.sleep(60 * (attempt + 1))
            continue
        # Gateway errors come back as HTML or a bare message. Field writes are idempotent, so a retry is safe;
        # a create may have landed before the error, so retrying it can make a duplicate.
        transient = not CREATE_MUTATION.search(query) and (
            not isinstance(body, dict)
            or re.search(r"\b50[234]\b|bad gateway|server error|timed? ?out|something went wrong", problem) is not None
        )
        if transient and attempt < RETRIES - 1:
            time.sleep(10 * (attempt + 1))
            continue
        if not isinstance(body, dict):
            msg = f"GraphQL HTTP error: {out.strip()[:500]}"
            raise GhError(msg)
        if "data" not in body:
            msg = f"GraphQL HTTP error: {out.strip()[:500]}"
            raise GhError(msg)
        if body.get("errors") and not partial:
            raise GhError(json.dumps(body["errors"])[:2000])
        return cast("Response", body)
    msg = "GraphQL errors persisted after retries"
    raise GhError(msg)


def short_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:10]


def parse_project_url(url: str) -> tuple[str, str, int]:
    match = re.search(r"github\.com/(orgs|users)/([^/]+)/projects/(\d+)", url)
    if not match:
        msg = f"not a project URL: {url}"
        raise SystemExit(msg)
    kind, owner, number = match.groups("")
    return ("organization" if kind == "orgs" else "user"), owner, int(number)


def parse_config(readme: str) -> Config:
    match = re.search(r"```toml\n(.*?)```", readme, re.DOTALL)
    if not match:
        msg = "project README has no ```toml config block; run setup first"
        raise SystemExit(msg)
    raw = tomllib.loads(match[1])
    return Config(
        repos=[str(repo) for repo in raw["repos"]],
        maintainer_team=str(raw["maintainer_team"]),
        trusted_teams=[str(team) for team in raw.get("trusted_teams", [])],
        exclude_authors=[str(login) for login in raw.get("exclude_authors", [])],
        release_file=str(raw["release_file"]) if raw.get("release_file") else None,
    )


def load_project(kind: str, owner: str, number: int) -> Project:
    query = (
        "query($owner: String!, $number: Int!) { "
        + kind
        + """(login: $owner) { id projectV2(number: $number) {
      id url readme public
      fields(first: 50) { nodes {
        ... on ProjectV2FieldCommon { id databaseId name dataType }
        ... on ProjectV2SingleSelectField { options { id name } }
        ... on ProjectV2MultiSelectField { multiSelectOptions { id name } }
      } }
      views(first: 50) { nodes { name filter } }
    } } }"""
    )
    project = cast("dict[str, OwnerNode]", graphql(query, owner=owner, number=number)["data"])[kind]["projectV2"]
    if project is None:
        msg = f"project {owner}/{number} not found or not visible to this token"
        raise SystemExit(msg)

    fields: dict[str, Field] = {}
    for node in project["fields"]["nodes"]:
        opts = node.get("options") or node.get("multiSelectOptions") or []
        fields[node["name"]] = Field(
            id=node["id"],
            databaseId=node["databaseId"],
            type=node["dataType"],
            options={opt["name"]: opt["id"] for opt in opts},
        )
    return Project(
        id=project["id"],
        url=project["url"],
        readme=project["readme"] or "",
        public=project["public"],
        fields=fields,
        views={view["name"]: view.get("filter") or "" for view in project["views"]["nodes"]},
    )


def check_project(project: Project) -> None:
    """Refuse to read or write triage data unless the project is private and has every field and option."""
    if project["public"]:
        msg = f"{project['url']} is public; triage notes must stay private. Make it private first."
        raise SystemExit(msg)
    missing = []
    for name, (data_type, spec) in FIELDS.items():
        field = project["fields"].get(name)
        if field is None or field["type"] != data_type:
            missing.append(name)
            continue
        missing += [f"{name}: {opt}" for opt in spec or {} if opt not in field["options"]]
    if missing:
        msg = f"project is missing {', '.join(missing)}; run setup again"
        raise SystemExit(msg)


def option_inputs(spec: dict[str, Option], existing: dict[str, str]) -> list[dict[str, str]]:
    return [
        {**({"id": existing[name]} if name in existing else {}), "name": name, "color": color, "description": desc}
        for name, (color, desc) in spec.items()
    ]


def cmd_setup(args: argparse.Namespace) -> int:
    kind = "organization" if args.org else "user"
    owner = cast(
        "dict[str, Id]", graphql("query($o: String!) { " + kind + "(login: $o) { id } }", o=args.owner)["data"]
    )
    number = cast("int | None", args.number)
    fresh = number is None
    if number is None:
        created = graphql(
            'mutation($o: ID!) { createProjectV2(input: {ownerId: $o, title: "PR triage"}) { projectV2 { number } } }',
            o=owner[kind]["id"],
        )
        number = cast("dict[str, dict[str, dict[str, int]]]", created["data"])["createProjectV2"]["projectV2"]["number"]
        print(f"created project #{number}")
    project = load_project(kind, args.owner, number)
    if project["public"]:
        graphql(
            "mutation($p: ID!) { updateProjectV2(input: {projectId: $p, public: false}) { clientMutationId } }",
            p=project["id"],
        )

    for name, (data_type, spec) in FIELDS.items():
        field = project["fields"].get(name)
        if field and field["type"] != data_type:
            msg = f"field {name!r} exists as {field['type']}, expected {data_type}"
            raise SystemExit(msg)
        key = "multiSelectOptions" if data_type == "MULTI_SELECT" else "singleSelectOptions"
        if field is None:
            create: dict[str, object] = {"projectId": project["id"], "dataType": data_type, "name": name}
            if spec is not None:
                create[key] = option_inputs(spec, {})
            graphql(
                "mutation($i: CreateProjectV2FieldInput!) { createProjectV2Field(input: $i) { clientMutationId } }",
                i=create,
            )
            print(f"created field {name}")
        elif spec is not None and list(field["options"])[: len(spec)] != list(spec):
            # On an existing project, unknown options stay at the end so no item loses its value.
            extra = {} if fresh else {opt: ("GRAY", "") for opt in field["options"] if opt not in spec}
            update = {"fieldId": field["id"], key: option_inputs(spec | extra, field["options"])}
            graphql(
                "mutation($i: UpdateProjectV2FieldInput!) { updateProjectV2Field(input: $i) { clientMutationId } }",
                i=update,
            )
            print(f"updated options of {name}")

    project = load_project(kind, args.owner, number)
    fields = project["fields"]
    if kind == "organization":
        base = f"orgs/{args.owner}/projectsV2/{number}/views"
    else:
        base = f"users/{json.loads(gh('api', f'users/{args.owner}'))['id']}/projectsV2/{number}/views"
    query = """query($p: ID!) { node(id: $p) { ... on ProjectV2 {
      views(first: 50) { nodes { id name layout filter
        fields(first: 50) { nodes { ... on ProjectV2FieldCommon { name } } }
        groupByFields(first: 5) { nodes { ... on ProjectV2FieldCommon { name } } }
        sortByFields(first: 5) { nodes { direction field { ... on ProjectV2FieldCommon { name } } } } } }
      workflows(first: 50) { nodes { name enabled } } } } }"""
    node = cast("dict[str, SetupNode]", graphql(query, p=project["id"])["data"])["node"]
    views = {view["name"]: view for view in node["views"]["nodes"]}
    if "View 1" in views:
        graphql(
            "mutation($v: ID!) { deleteProjectV2View(input: {viewId: $v}) { clientMutationId } }",
            v=views["View 1"]["id"],
        )
        print("deleted the default View 1")
    for name, layout, filter_, visible, sort_field, direction in VIEWS:
        group = [VIEW_GROUPS[name]] if name in VIEW_GROUPS else []
        if have := views.get(name):
            same = (
                have["layout"] == f"{layout.upper()}_LAYOUT"
                and (have["filter"] or "") == filter_
                and {f["name"] for f in have["fields"]["nodes"]} == {f for f in visible if f in fields}
                and [f["name"] for f in have["groupByFields"]["nodes"]] == group
                and [(s["field"]["name"], s["direction"]) for s in have["sortByFields"]["nodes"]]
                == [(sort_field, direction.upper())]
            )
            if same:
                continue
            graphql("mutation($v: ID!) { deleteProjectV2View(input: {viewId: $v}) { clientMutationId } }", v=have["id"])
            print(f"view {name} differs from the spec; recreating it")
        view: dict[str, object] = {
            "name": name,
            "layout": layout,
            "filter": filter_,
            "visible_fields": [fields[f]["databaseId"] for f in visible if f in fields],
            "sort_by": [[fields[sort_field]["databaseId"], direction]],
        }
        if group:
            view["group_by"] = [fields[f]["databaseId"] for f in group]
        if layout == "board":
            view["vertical_group_by"] = [fields["Status"]["databaseId"]]
        gh(
            "api",
            "-X",
            "POST",
            base,
            "-H",
            f"X-GitHub-Api-Version: {REST_VERSION}",
            "--input",
            "-",
            stdin=json.dumps(view),
        )
        print(f"created view {name}")

    if not project["readme"].strip():
        graphql(
            "mutation($p: ID!, $r: String!) {"
            " updateProjectV2(input: {projectId: $p, readme: $r}) { clientMutationId } }",
            p=project["id"],
            r=README_TEMPLATE.replace("OWNER", args.owner),
        )
        print("wrote README config template; edit repos and teams")
    if args.team:
        team_id = json.loads(gh("api", f"orgs/{args.owner}/teams/{args.team}"))["node_id"]
        graphql(
            """mutation($p: ID!, $t: ID!) { updateProjectV2Collaborators(input: {projectId: $p,
                   collaborators: [{teamId: $t, role: WRITER}]}) { clientMutationId } }""",
            p=project["id"],
            t=team_id,
        )
        print(f"granted {args.team} write access")
    if args.prune:
        return prune_options(project)

    enabled = {w["name"] for w in node["workflows"]["nodes"] if w["enabled"]}
    todo = [f"Workflows > {name}: enable it and {what}." for name, what in WORKFLOWS.items() if name not in enabled]
    repos = parse_config(project["readme"])["repos"] if "```toml" in project["readme"] else []
    auto_add = sum(name.startswith("Auto-add") and "sub-issues" not in name for name in enabled)
    if auto_add < len(repos):
        todo.append(
            "Workflows > Auto-add to project: one per repo, filter `is:pr is:open`"
            f" ({auto_add} enabled for {len(repos)} repos)."
        )
    print(project["url"])
    if todo:
        print(
            "Left to do in the project UI (the API can't create workflows):\n" + "\n".join(f"- {line}" for line in todo)
        )
    print(UNVERIFIABLE)
    return 0


def prune_options(project: Project) -> int:
    """Drop select options absent from the spec, unless a card that isn't archived still sits on an old Status."""
    items: list[tuple[str, bool, dict[str, str]]] = []
    cursor = None
    while True:
        query = (
            "query($p: ID!, $after: String) { node(id: $p) { ... on ProjectV2 { items(first: 100, after: $after) {"
            " pageInfo { hasNextPage endCursor } nodes { content { ... on PullRequest { url } ... on Issue { url } } "
            + ITEM_FIELDS
            + " } } } } }"
        )
        page = cast("dict[str, dict[str, ItemPage]]", graphql(query, p=project["id"], after=cursor)["data"])["node"][
            "items"
        ]
        items += [
            (
                (node.get("content") or {}).get("url", node["id"]),
                node["isArchived"],
                field_values(node["fieldValues"]["nodes"]),
            )
            for node in page["nodes"]
        ]
        if not page["pageInfo"]["hasNextPage"]:
            break
        cursor = page["pageInfo"]["endCursor"]

    stale = set(project["fields"]["Status"]["options"]) - set(STATUSES)
    stuck = sorted(url for url, archived, values in items if not archived and values.get("Status") in stale)
    if stuck:
        print("These cards are still on old Status options; move them first:")
        print("\n".join(f"  {url}" for url in stuck))
        return 1
    for name, (data_type, spec) in FIELDS.items():
        field = project["fields"][name]
        if spec is None or set(field["options"]) <= set(spec):
            continue
        key = "multiSelectOptions" if data_type == "MULTI_SELECT" else "singleSelectOptions"
        update = {"fieldId": field["id"], key: option_inputs(spec, field["options"])}
        graphql(
            "mutation($i: UpdateProjectV2FieldInput!) { updateProjectV2Field(input: $i) { clientMutationId } }",
            i=update,
        )
        print(f"pruned {name}: {', '.join(sorted(set(field['options']) - set(spec)))}")
    return 0


def team_members(org: str, slug: str) -> set[str]:
    out = gh("api", "--paginate", f"orgs/{org}/teams/{slug}/members", "--jq", ".[].login")
    return set(out.split())


def is_bot(author: Author | None, config: Config) -> bool:
    if author is None:
        return True
    login = author["login"]
    return author["__typename"] == "Bot" or login.endswith("[bot]") or login in config["exclude_authors"]


def size_of(additions: int, deletions: int, files: int) -> str:
    by_lines = sum(additions + deletions > limit for limit in SIZE_LINES)
    by_files = sum(files > limit for limit in SIZE_FILES)
    return SIZES[max(by_lines, by_files)]


def field_values(nodes: list[FieldValue]) -> dict[str, str]:
    """Flatten item field values to strings; multi-select values join their sorted option names with commas."""
    values = {}
    for node in nodes:
        if "options" in node:
            value: str | None = ",".join(sorted(option["name"] for option in node["options"]))
        else:
            value = node.get("name", node.get("text", node.get("date")))
        if "field" in node and value is not None:
            values[node["field"]["name"]] = value
    return values


def item_state(pr: PullRequest, project_id: str) -> ItemState | None:
    for node in pr["projectItems"]["nodes"]:
        if node["project"]["id"] == project_id:
            return ItemState(
                id=node["id"], archived=node["isArchived"], values=field_values(node["fieldValues"]["nodes"])
            )
    return None


def parse_stamp(stamp: str | None) -> Stamp:
    """Parse `state.notehash+notehash.verdict+verdict`; several values only appear in a pending stamp."""
    parts = [*(stamp or "").split("."), "", "", ""]
    return Stamp(
        state=parts[0], notes={h for h in parts[1].split("+") if h}, verdicts={v for v in parts[2].split("+") if v}
    )


def format_stamp(stamp: Stamp) -> str:
    return f"{stamp['state']}.{'+'.join(sorted(stamp['notes']))}.{'+'.join(sorted(stamp['verdicts']))}"


def should_skip(item: ItemState | None, state_hash: str, *, force: bool) -> bool:
    if force or item is None:
        return False
    stamp = parse_stamp(item["values"].get("Triage stamp"))
    return (
        item["values"].get("Status") not in (None, "Untriaged")
        and stamp["state"] != "pending"
        and stamp["state"] == state_hash
    )


def tag(author: Author | None, pr_author: str, core: set[str], trusted: set[str], config: Config) -> str:
    if author is None or is_bot(author, config):
        return "bot"
    login = author["login"]
    if login in core:
        return "core"
    if login == pr_author:
        return "author"
    return "trusted" if login in trusted else "other"


def iso(moment: dt.datetime) -> str:
    return moment.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(stamp: str) -> dt.datetime:
    return dt.datetime.fromisoformat(stamp)


def login_of(author: Author | Login | None) -> str | None:
    return author["login"] if author else None


def author_research(
    login: str, created: str, *, org: str, core: set[str], cache: dict[str, tuple[Profile, str]], out: pathlib.Path
) -> tuple[Profile, str]:
    """Profile the author over the 90 days before the PR and in the org up to it; the sample goes to a file."""
    end = parse_time(created)
    day = end.date().isoformat()
    if (key := f"{login}.{day}") in cache:
        return cache[key]

    start = (end - dt.timedelta(days=90)).date().isoformat()
    query = f"""query($l: String!, $org: String!, $ext: String!, $iss: String!, $dis: String!) {{
      user(login: $l) {{ createdAt }}
      org: search(type: ISSUE, query: $org, first: 50) {{ issueCount nodes {{ {AUTHOR_PR} }} }}
      ext: search(type: ISSUE, query: $ext, first: 30) {{ issueCount nodes {{ {EXTERNAL_PR} }} }}
      iss: search(type: ISSUE, query: $iss, first: 1) {{ issueCount }}
      dis: search(type: DISCUSSION, query: $dis, first: 1) {{ discussionCount }} }}"""
    response = graphql(
        query,
        partial=True,
        l=login,
        org=f"is:pr author:{login} org:{org} created:<={day} sort:created-desc",
        ext=f"is:pr author:{login} -org:{org} -user:{login} created:{start}..{day} sort:created-desc",
        iss=f"is:issue author:{login} org:{org} created:<={day}",
        dis=f"author:{login} org:{org} created:<={day}",
    )
    data = cast("dict[str, Search[SearchPr] | None]", response["data"] or {})
    user = cast("dict[str, dict[str, str] | None]", response["data"] or {}).get("user")
    org_search, ext_search = data.get("org") or Search(), data.get("ext") or Search()
    org_prs = [n for n in org_search.get("nodes", []) if n is not None]
    ext = [n for n in ext_search.get("nodes", []) if n is not None]

    def closer(pr: SearchPr) -> str | None:
        nodes = pr.get("timelineItems", Nodes(nodes=[]))["nodes"]
        return login_of(nodes[-1]["actor"]) if nodes else None

    year_ago, month_ago = iso(end - dt.timedelta(days=365)), iso(end - dt.timedelta(days=30))
    org_done = [n for n in org_prs if (n.get("closedAt") or "~") <= created]
    rejected = [
        n
        for n in org_done
        if not n.get("merged", False) and closer(n) in core and (n.get("closedAt") or "") >= year_ago
    ]
    recent = [n for n in ext if n.get("createdAt", "") >= month_ago]
    ext_done = [n for n in ext if (n.get("closedAt") or "~") <= created]
    hours = [
        (parse_time(str(n.get("closedAt"))) - parse_time(n.get("createdAt", ""))).total_seconds() / 3600
        for n in ext_done
        if not n.get("merged", False)
    ]
    titles = [" ".join(re.findall(r"[a-z]+", n.get("title", "").lower())[:4]) for n in ext]
    repeats = collections.Counter(titles)

    profile = Profile(
        known=user is not None,
        window_end=day,
        account_age_days=(end - parse_time(user["createdAt"])).days if user is not None else None,
        org_prs=org_search.get("issueCount", 0),
        org_merged=sum(bool(n.get("merged")) for n in org_done),
        org_closed_by_core_last_year=len(rejected),
        org_first_pr=min((n.get("createdAt", "") for n in org_prs), default=None)
        if len(org_prs) == org_search.get("issueCount")
        else None,
        org_issues=(data.get("iss") or Search()).get("issueCount", 0),
        org_discussions=(data.get("dis") or Search()).get("discussionCount", 0),
        ext_prs_90d=ext_search.get("issueCount", 0),
        ext_sampled=len(ext),
        ext_prs_30d=len(recent),
        ext_repos_30d=len({str(n.get("repository", {}).get("nameWithOwner")) for n in recent}),
        ext_closed_sampled=len(ext_done),
        ext_merge_ratio=round(sum(bool(n.get("merged")) for n in ext_done) / len(ext_done), 2) if ext_done else None,
        ext_median_hours_to_unmerged_close=round(statistics.median(hours), 1) if hours else None,
        ext_repeated_title_share=round(sum(c for c in repeats.values() if c > 1) / len(titles), 2) if titles else None,
    )

    def ref(pr: SearchPr) -> str:
        return f"{pr.get('repository', {}).get('nameWithOwner')}#{pr.get('number')}"

    path = out / f"{key}.json"
    path.write_text(
        json.dumps(
            {
                "login": login,
                "facts": profile,
                "untrusted": {
                    "org_rejected": [
                        {
                            "ref": ref(n),
                            "title": n.get("title"),
                            "closed": n.get("closedAt"),
                            "core_comments": [
                                make_entry("core", c["author"], c["createdAt"], c["body"])
                                for c in n.get("comments", Nodes(nodes=[]))["nodes"]
                                if login_of(c["author"]) in core
                            ][-3:],
                        }
                        for n in rejected
                    ],
                    "org_prs": [
                        {"ref": ref(n), "title": n.get("title"), "state": n.get("state"), "created": n.get("createdAt")}
                        for n in org_prs[:20]
                    ],
                    "external_sample": [
                        {
                            "repo": n.get("repository", {}).get("nameWithOwner"),
                            "stars": n.get("repository", {}).get("stargazerCount"),
                            "title": n.get("title"),
                            "state": n.get("state"),
                            "created": n.get("createdAt"),
                            "closed": n.get("closedAt"),
                            "lines": n.get("additions", 0) + n.get("deletions", 0),
                        }
                        for n in ext
                    ],
                },
            },
            indent=1,
        )
    )
    cache[key] = (profile, str(path))
    return cache[key]


def source_size(pr: PullRequest) -> tuple[str, int, int]:
    """Size by source files; tests, docs, release notes, snapshots and lockfiles don't count."""
    nodes = pr["files"]["nodes"]
    if len(nodes) < pr["changedFiles"]:
        # shortcut: the files list stops at 100, so bigger PRs are sized by totals; page the files if that misleads
        lines = pr["additions"] + pr["deletions"]
        return size_of(lines, 0, pr["changedFiles"]), lines, pr["changedFiles"]
    source = [f for f in nodes if not SUPPORT_PATH.search(f["path"])]
    lines = sum(f["additions"] + f["deletions"] for f in source)
    return size_of(lines, 0, len(source)), lines, len(source)


def core_reviews(pr: PullRequest, core: set[str]) -> dict[str, str]:
    latest: dict[str, str] = {}
    for review in pr["reviews"]["nodes"]:
        login = login_of(review["author"])
        if login in core and review["state"] in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            latest[str(login)] = review["state"]
    return latest


def core_commit(pr: PullRequest, core: set[str]) -> bool:
    """Whether a maintainer wrote a commit on the branch; merging the base branch in doesn't count."""
    for node in pr["commits"]["nodes"]:
        commit = node["commit"]
        signature = commit["signature"]
        if commit["parents"]["totalCount"] > 1 or commit["messageHeadline"].startswith(
            ("Merge branch", "Merge remote-tracking")
        ):
            continue
        if not signature or not signature["isValid"] or not signature["signer"]:
            continue
        signer = signature["signer"]["login"]
        author = login_of(commit["author"]["user"]) if commit["author"] else None
        # GitHub signs web UI commits as web-flow, with the signed-in user as the author.
        if signer in core or (signer == "web-flow" and author in core):
            return True
    return False


def activity(
    pr: PullRequest, login: str, core: set[str], config: Config
) -> tuple[str, str | None, str | None, str | None]:
    """Return when the author last acted, a maintainer acted, asked the author something, and committed.

    Asking means a comment, thread reply or non-approving review; approvals and commits act without asking.
    Merging the base branch in is not a commit to the change.
    """
    events = [(c["author"], c["createdAt"], True) for c in pr["comments"]["nodes"]]
    events += [(r["author"], r["submittedAt"], r["state"] != "APPROVED") for r in pr["reviews"]["nodes"]]
    events += [
        (c["author"], c["createdAt"], True) for t in pr["reviewThreads"]["nodes"] for c in t["comments"]["nodes"]
    ]
    author_times = [pr["createdAt"]]
    core_times: list[str] = []
    asked_times: list[str] = []
    committed_times: list[str] = []
    for who, at, asks in events:
        if who is None or is_bot(who, config):
            continue
        if who["login"] == login:
            author_times.append(at)
        elif who["login"] in core:
            core_times.append(at)
            if asks:
                asked_times.append(at)

    for node in pr["commits"]["nodes"]:
        commit = node["commit"]
        committer = login_of(commit["author"]["user"]) if commit["author"] else None
        if committer == login:
            author_times.append(commit["committedDate"])
        elif committer in core:
            core_times.append(commit["committedDate"])
            if commit["parents"]["totalCount"] == 1 and not commit["messageHeadline"].startswith(
                ("Merge branch", "Merge remote-tracking")
            ):
                committed_times.append(commit["committedDate"])
    return (
        max(author_times),
        max(core_times, default=None),
        max(asked_times, default=None),
        max(committed_times, default=None),
    )


FAILED_CHECKS = {"FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE"}


class PrFacts(TypedDict):
    size: str
    source_lines: int
    source_files: int
    failing_checks: list[str]
    core_reviews: dict[str, str]
    core_commit: bool
    author_active: str
    maintainer_active: str | None
    follow_up: str
    signals: set[str]


def pr_facts(
    pr: PullRequest,
    *,
    repo: str,
    login: str,
    core: set[str],
    config: Config,
    contexts: list[Context],
    competing: list[str],
    now: dt.datetime,
) -> PrFacts:
    """Mechanical facts and signals about the PR itself; account signals come from the author research."""
    paths = [f["path"] for f in pr["files"]["nodes"]]
    size, lines, files = source_size(pr)
    failing = [c for c in contexts if (c.get("conclusion") or c.get("state")) in FAILED_CHECKS]
    if any(c.get("isRequired") for c in contexts):
        ci_failing = any(c.get("isRequired") for c in failing)
    else:
        ci_failing = bool(failing) or (
            not contexts and (pr["statusCheckRollup"] or {"state": ""})["state"] in ("FAILURE", "ERROR")
        )
    reviews = core_reviews(pr, core)
    maintainer_commit = core_commit(pr, core)
    author_active, maintainer_active, maintainer_asked, maintainer_committed = activity(pr, login, core, config)

    signals = set()
    if config["release_file"] is not None and config["release_file"] not in paths:
        signals.add("no-release-file")
    if not pr["closingIssuesReferences"]["nodes"] and not re.search(r"#\d+|/issues/\d+", pr["body"] or ""):
        signals.add("no-issue")
    if ci_failing:
        signals.add("ci-failing")
    if files and not any(TEST_PATH.search(p) for p in paths):
        signals.add("no-tests")
    if pr["isDraft"]:
        signals.add("draft")
    if pr["mergeable"] == "CONFLICTING":
        signals.add("conflicts")
    fork = (pr["headRepositoryOwner"] or {"login": ""})["login"] != repo.split("/", maxsplit=1)[0]
    if fork and pr["headRefName"] in ("main", "master", pr["baseRefName"]):
        signals.add("from-default-branch")
    if fork and not pr["maintainerCanModify"]:
        signals.add("no-maintainer-edits")
    if competing:
        signals.add("competing-pr")
    if "APPROVED" in reviews.values():
        signals.add("maintainer-approved")
    if maintainer_commit:
        signals.add("maintainer-commit")
    if "CHANGES_REQUESTED" in reviews.values():
        signals.add("changes-requested")
    if maintainer_active is not None:
        signals.add("maintainer-engaged")
    idle = (now - parse_time(author_active)).days >= ABANDONED_DAYS
    asked_last = maintainer_asked is not None and maintainer_asked > author_active
    # Conflicts alone don't count: a PR we left waiting goes stale against main through no fault of the author.
    carried = maintainer_committed is not None and maintainer_committed > author_active
    if idle and not carried and (signals & {"draft", "ci-failing", "changes-requested"} or asked_last):
        signals.add("abandoned")
    if maintainer_active is None:
        follow_up = "Untouched"
    elif maintainer_asked is not None:
        follow_up = "Author answered" if author_active > maintainer_asked else "Awaiting author"
    else:
        follow_up = "Maintainer engaged"

    return PrFacts(
        size=size,
        source_lines=lines,
        source_files=files,
        failing_checks=sorted({c.get("name") or c.get("context") or "?" for c in failing}),
        core_reviews=reviews,
        core_commit=maintainer_commit,
        author_active=author_active,
        maintainer_active=maintainer_active,
        follow_up=follow_up,
        signals=signals,
    )


def fetch_extras(repo: str, number: int, refs: list[int]) -> tuple[list[Context], list[tuple[str, Issue]]]:
    """Fetch check runs with their required flag, and the issues, PRs and discussions the body points at."""
    owner, name = repo.split("/")
    parts = [
        (
            f"pr: pullRequest(number: {number}) {{ statusCheckRollup {{ contexts(first: 100) {{ nodes {{"
            f" ... on CheckRun {{ name conclusion isRequired(pullRequestNumber: {number}) }}"
            f" ... on StatusContext {{ context state isRequired(pullRequestNumber: {number}) }} }} }} }} }}"
        )
    ]
    for n in refs:
        parts.append(
            f"i{n}: issueOrPullRequest(number: {n}) {{ __typename ... on Issue {{ {ISSUE_FIELDS} }}"
            f" ... on PullRequest {{ {LINKED_PR_FIELDS} }} }}"
        )
        parts.append(f"d{n}: discussion(number: {n}) {{ {DISCUSSION_FIELDS} }}")
    query = "query($o: String!, $n: String!) { repository(owner: $o, name: $n) { " + " ".join(parts) + " } }"
    data = cast(
        "dict[str, dict[str, dict[str, object] | None] | None]",
        graphql(query, partial=True, o=owner, n=name)["data"] or {},
    )
    found = data.get("repository") or {}

    rollup = (
        cast("dict[str, dict[str, Nodes[Context | None]] | None]", found.get("pr") or {}).get("statusCheckRollup") or {}
    )
    contexts = [c for c in rollup.get("contexts", Nodes(nodes=[]))["nodes"] if c is not None]
    items: list[tuple[str, Issue]] = []
    for n in refs:
        if (node := found.get(f"i{n}")) is not None:
            items.append(("pr" if node.get("__typename") == "PullRequest" else "issue", cast("Issue", node)))
        elif (node := found.get(f"d{n}")) is not None:
            items.append(("discussion", cast("Issue", node)))
    return contexts, items


type People = tuple[str, set[str], set[str], Config]


def to_item(kind: str, node: Issue, *, repo: str, people: People, cutoff: str | None, full: bool) -> Item:
    """Shape a linked (full) or related (summary) issue, PR or discussion, keeping maintainer comments."""
    core = people[1]
    comments = [c for c in node["comments"]["nodes"] if cutoff is None or c["createdAt"] <= cutoff]
    core_comments = [c for c in comments if login_of(c["author"]) in core]
    if full:
        chosen = {id(c): c for c in core_comments[-10:] + comments[-5:]}.values()
        comments = sorted(chosen, key=lambda c: c["createdAt"])
    else:
        comments = core_comments[-3:]
    state = (
        "MERGED"
        if node.get("merged", False)
        else node.get("state") or ("CLOSED" if node.get("closed", False) else "OPEN")
    )

    item = Item(
        ref=f"{node.get('repository', {}).get('nameWithOwner', repo)}#{node['number']}",
        kind=kind,
        title=node["title"],
        state=state,
        state_reason=node.get("stateReason"),
        labels=[label["name"] for label in node["labels"]["nodes"]],
        comments=[make_entry(tag(c["author"], *people), c["author"], c["createdAt"], c["body"]) for c in comments],
    )
    if full:
        item["opened_by"] = tag(node.get("author"), *people)
        item["body"] = text_lines(node.get("body"), 3000)
    else:
        item["created"] = node.get("createdAt", "")
    return item


def related_history(
    org: str, repo: str, *, title: str, diff: str, skip: set[str], people: People, cutoff: str | None
) -> list[Item]:
    """Search the org's closed PRs, issues and discussions for earlier decisions on the same topic."""
    words = [
        w
        for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", re.sub(r"^\s*\w+(\([^)]*\))?!?:", "", title))
        if w.lower() not in STOPWORDS
    ][:3]
    source = "".join(chunk for path, chunk in diff_chunks(diff) if not SUPPORT_PATH.search(path))
    idents = list(dict.fromkeys(re.findall(r"(?m)^\+\s*(?:async\s+)?(?:def|class)\s+([A-Za-z]\w*)", source)))[:2]
    searches: dict[str, tuple[str, str]] = {}
    if words:
        terms = " ".join(words)
        searches |= {
            "p": ("ISSUE", f"org:{org} is:pr is:closed {terms}"),
            "i": ("ISSUE", f"org:{org} is:issue {terms}"),
            "d": ("DISCUSSION", f"org:{org} {terms}"),
        }
    searches |= {f"s{k}": ("ISSUE", f"org:{org} {ident}") for k, ident in enumerate(idents)}
    if not searches:
        return []

    # Terms are word characters and the org login, so a JSON string is a valid GraphQL string literal.
    body = " ".join(
        f"{alias}: search(type: {kind}, query: {json.dumps(q)}, first: 5) {{ nodes {{ {RELATED_FIELDS} }} }}"
        for alias, (kind, q) in searches.items()
    )
    data = cast("dict[str, Search[Issue] | None]", graphql(f"query {{ {body} }}", partial=True)["data"] or {})
    found: dict[str, Item] = {}
    for alias in searches:
        for node in (data.get(alias) or Search()).get("nodes", []):
            if not node or "number" not in node or (cutoff is not None and node.get("createdAt", "") > cutoff):
                continue
            kind = "discussion" if "closed" in node else "pr" if "merged" in node else "issue"
            item = to_item(kind, node, repo=repo, people=people, cutoff=cutoff, full=False)
            if item["ref"] not in skip:
                found.setdefault(item["ref"], item)
    return list(found.values())[:15]


def truncate(pr: PullRequest, cutoff: str) -> None:
    """Drop PR activity after `cutoff`, so a calibration verdict sees what a fresh triage would."""
    pr["comments"]["nodes"] = [c for c in pr["comments"]["nodes"] if c["createdAt"] <= cutoff]
    pr["reviews"]["nodes"] = [r for r in pr["reviews"]["nodes"] if r["submittedAt"] <= cutoff]
    for thread in pr["reviewThreads"]["nodes"]:
        thread["comments"]["nodes"] = [c for c in thread["comments"]["nodes"] if c["createdAt"] <= cutoff]
    pr["reviewThreads"]["nodes"] = [t for t in pr["reviewThreads"]["nodes"] if t["comments"]["nodes"]]
    pr["commits"]["nodes"] = [c for c in pr["commits"]["nodes"] if c["commit"]["committedDate"] <= cutoff]


def cap(text: str | None, limit: int) -> str:
    text = text or ""
    return text if len(text) <= limit else text[:limit] + f"\n[... {len(text) - limit} chars cut]"


def text_lines(text: str | None, limit: int) -> list[str]:
    return [line[:LINE_CAP] for line in cap(text, limit).splitlines()]


def diff_chunks(diff: str) -> list[tuple[str, str]]:
    chunks = [chunk for chunk in re.split(r"(?m)^(?=diff --git )", diff) if chunk.strip()]
    return [(match[1] if (match := re.match(r"diff --git a/(.*?) b/", chunk)) else "", chunk) for chunk in chunks]


def diff_excerpt(diff: str, budget: int = 20000, per_file: int = 8000) -> str:
    """Source files first, then tests and docs; lockfiles and snapshots shrink to a one-line stub."""
    chunks = diff_chunks(diff)
    out = [
        f"[{path} skipped: lockfile or snapshot, {chunk.count(chr(10))} lines]\n"
        for path, chunk in chunks
        if SKIPPED_DIFF.search(path)
    ]
    kept = sorted(
        ((path, chunk) for path, chunk in chunks if not SKIPPED_DIFF.search(path)),
        key=lambda pc: (bool(SUPPORT_PATH.search(pc[0])), -len(pc[1])),
    )
    used = 0
    for n, (_, chunk) in enumerate(kept):
        piece = cap(chunk, per_file)
        if used + len(piece) > budget:
            out.append(f"[{len(kept) - n} more files cut]")
            break
        out.append(piece)
        used += len(piece)
    return "".join(out) if chunks else diff


def repo_guidelines(repo: str) -> dict[str, str]:
    owner, name = repo.split("/")
    paths = {
        "contributing": ("CONTRIBUTING.md", ".github/CONTRIBUTING.md", "docs/CONTRIBUTING.md"),
        "pr_template": (".github/PULL_REQUEST_TEMPLATE.md", "PULL_REQUEST_TEMPLATE.md"),
    }
    blobs = " ".join(
        f'{key}{i}: object(expression: "HEAD:{path}") {{ ... on Blob {{ text }} }}'
        for key, candidates in paths.items()
        for i, path in enumerate(candidates)
    )
    query = (
        "query($o: String!, $n: String!) { repo: repository(owner: $o, name: $n) { "
        + blobs
        + ' } org: repository(owner: $o, name: ".github") { '
        + blobs
        + " } }"
    )
    data = cast("dict[str, dict[str, Blob | None] | None]", graphql(query, partial=True, o=owner, n=name)["data"])

    found = {}
    for key, candidates in paths.items():
        for source in ("repo", "org"):
            blobs_found = data.get(source) or {}
            hits = [(blobs_found.get(f"{key}{i}") or {}).get("text") for i in range(len(candidates))]
            if (text := next((t for t in hits if bool(t)), None)) is not None:
                found[key] = cap(text, 20000)
                break
    return found


def state_hash(pr: PullRequest, issue_core_times: list[str], *, abandoned: bool, config: Config) -> str:
    activity = [c["createdAt"] for c in pr["comments"]["nodes"] if not is_bot(c["author"], config)]
    activity += [r["submittedAt"] for r in pr["reviews"]["nodes"] if not is_bot(r["author"], config)]
    activity += [
        c["createdAt"]
        for t in pr["reviewThreads"]["nodes"]
        for c in t["comments"]["nodes"]
        if not is_bot(c["author"], config)
    ]
    parts = (
        pr["headRefOid"],
        max(activity, default=""),
        pr["lastEditedAt"] or "",
        (pr["statusCheckRollup"] or {"state": ""})["state"],
        max(issue_core_times, default=""),
        str(abandoned),
        short_hash(RUBRIC.read_text()),
    )
    return short_hash("|".join(parts))


def make_entry(who: str, author: Author | None, at: str, body: str, state: str | None = None) -> Entry:
    record = Entry(who=who, login=author["login"] if author else None, at=at, body=cap(body, 800))
    if state is not None:
        record["state"] = state
    return record


def batches(groups: list[list[tuple[str, int]]]) -> list[list[str]]:
    """Pack dossiers into classifier batches; related PRs share one unless their group alone overflows it."""
    out: list[list[str]] = []
    used = BATCH_BYTES
    for group in groups:
        if not out or len(out[-1]) + len(group) > BATCH_FILES or used + sum(size for _, size in group) > BATCH_BYTES:
            out.append([])
            used = 0
        for path, size in group:
            if out[-1] and (len(out[-1]) >= BATCH_FILES or used + size > BATCH_BYTES):
                out.append([])
                used = 0
            out[-1].append(path)
            used += size
    return out


def cmd_collect(args: argparse.Namespace) -> int:
    kind, owner, number = parse_project_url(args.project)
    project = load_project(kind, owner, number)
    check_project(project)
    config = parse_config(project["readme"])
    org = config["repos"][0].split("/")[0]
    core = team_members(org, config["maintainer_team"])
    if not core:
        msg = f"team {org}/{config['maintainer_team']} has no visible members"
        raise SystemExit(msg)
    trusted = set[str]().union(*(team_members(org, team) for team in config["trusted_teams"]))
    out = pathlib.Path(args.out)
    (out / "authors").mkdir(parents=True, exist_ok=True)
    repos: list[str] = [args.repo] if args.repo else config["repos"]

    prs: list[tuple[str, PullRequest]] = []
    for repo in repos:
        repo_owner, name = repo.split("/")
        if args.pr:
            query = (
                "query($o: String!, $n: String!, $num: Int!) {"
                " repository(owner: $o, name: $n) { pullRequest(number: $num) { " + PR_FIELDS + " } } }"
            )
            for num in args.pr:
                data = cast("dict[str, dict[str, PullRequest]]", graphql(query, o=repo_owner, n=name, num=num)["data"])
                prs.append((repo, data["repository"]["pullRequest"]))
            continue
        cursor = None
        while True:
            query = (
                """query($o: String!, $n: String!, $after: String) { repository(owner: $o, name: $n) {
              pullRequests(states: OPEN, first: 10, after: $after, orderBy: {field: CREATED_AT, direction: DESC}) {
                pageInfo { hasNextPage endCursor } nodes { """
                + PR_FIELDS
                + " } } } }"
            )
            data = cast("dict[str, dict[str, PrPage]]", graphql(query, o=repo_owner, n=name, after=cursor)["data"])
            page = data["repository"]["pullRequests"]
            prs += [(repo, pr) for pr in page["nodes"]]
            if not page["pageInfo"]["hasNextPage"]:
                break
            cursor = page["pageInfo"]["endCursor"]

    keys = {f"{repo}#{pr['number']}" for repo, pr in prs}
    refs: dict[str, list[int]] = {}
    by_ref: dict[str, set[str]] = {}
    open_by_author: dict[str, int] = {}
    siblings: dict[str, Sibling] = {}
    for repo, pr in prs:
        key = f"{repo}#{pr['number']}"
        body = pr["body"] or ""
        found = [i["number"] for i in pr["closingIssuesReferences"]["nodes"]]
        found += [int(n) for n in re.findall(BODY_REF, body)]
        found += [int(n) for n in re.findall(rf"github\.com/{re.escape(repo)}/(?:issues|pull|discussions)/(\d+)", body)]
        refs[key] = [n for n in dict.fromkeys(found) if n != pr["number"]]
        if pr["author"]:
            open_by_author[pr["author"]["login"]] = open_by_author.get(pr["author"]["login"], 0) + 1
        siblings[key] = Sibling(
            pr=key,
            title=pr["title"],
            author=login_of(pr["author"]) or "ghost",
            size=source_size(pr)[0],
            checks=(pr["statusCheckRollup"] or {"state": None})["state"],
            created=pr["createdAt"],
            core_reviews=core_reviews(pr, core),
        )

    # Two PRs that mention the same issue compete; two that mention the same closed PR don't.
    for repo in dict.fromkeys(repo for repo, _ in prs):
        open_here = {int(k.split("#")[1]) for k in keys if k.startswith(f"{repo}#")}
        wanted = sorted({n for key, numbers in refs.items() if key.startswith(f"{repo}#") for n in numbers} - open_here)
        prs_here = set(open_here)
        for start in range(0, len(wanted), 50):
            aliases = " ".join(
                f"r{n}: issueOrPullRequest(number: {n}) {{ __typename }}" for n in wanted[start : start + 50]
            )
            data = graphql(
                "query($o: String!, $n: String!) { repository(owner: $o, name: $n) { " + aliases + " } }",
                partial=True,
                o=repo.split("/")[0],
                n=repo.split("/")[1],
            )["data"]
            found_kinds = cast("dict[str, dict[str, dict[str, str] | None]]", data or {}).get("repository") or {}
            prs_here |= {
                int(alias[1:])
                for alias, kind in found_kinds.items()
                if kind is not None and kind["__typename"] == "PullRequest"
            }
        for key, numbers in refs.items():
            if key.startswith(f"{repo}#"):
                for n in numbers:
                    if n not in prs_here:
                        by_ref.setdefault(f"{repo}#{n}", set()).add(key)

    plan = Plan(
        url=project["url"],
        as_of=args.as_of_age is not None,
        classify=[],
        batches=[],
        skipped=[],
        archive=[],
        refresh=[],
    )
    profiles: dict[str, tuple[Profile, str]] = {}
    guidelines: dict[str, dict[str, str]] = {}
    entries: list[tuple[str, str, str, list[str], int]] = []
    for repo, pr in prs:
        key = f"{repo}#{pr['number']}"
        item = item_state(pr, project["id"])
        author = pr["author"]
        if author is None or is_bot(author, config) or author["login"] in core:
            if item and not item["archived"]:
                plan["archive"].append(Archive(pr=key, item=item["id"]))
            continue
        if item and item["archived"]:
            plan["skipped"].append(Skipped(pr=key, reason="archived by a human"))
            continue
        login = author["login"]
        people: People = (login, core, trusted, config)
        now, cutoff = dt.datetime.now(dt.UTC), None
        if args.as_of_age is not None:
            now = parse_time(pr["createdAt"]) + dt.timedelta(days=args.as_of_age)
            cutoff = iso(now)
            truncate(pr, cutoff)

        closing = {i["number"] for i in pr["closingIssuesReferences"]["nodes"]}
        contexts, extra = fetch_extras(repo, pr["number"], [n for n in refs[key] if n not in closing][:5])
        linked = [
            to_item("issue", i, repo=repo, people=people, cutoff=cutoff, full=True)
            for i in pr["closingIssuesReferences"]["nodes"]
        ]
        linked += [to_item(kind, node, repo=repo, people=people, cutoff=cutoff, full=True) for kind, node in extra]
        linked_core = [c["at"] for i in linked for c in i["comments"] if c["who"] == "core"]
        competing = by_ref.get(key, set()).union(*(by_ref.get(f"{repo}#{n}", set()) for n in refs[key]))
        competing = sorted(
            k
            for k in (competing | {f"{repo}#{n}" for n in refs[key]} & keys) - {key}
            if cutoff is None or siblings[k]["created"] <= cutoff
        )
        facts = pr_facts(
            pr,
            repo=repo,
            login=login,
            core=core,
            config=config,
            contexts=contexts,
            competing=competing,
            now=now,
        )
        current = state_hash(pr, linked_core, abandoned="abandoned" in facts["signals"], config=config)
        if should_skip(item, current, force=args.force) and item:
            plan["skipped"].append(Skipped(pr=key, reason="unchanged"))
            board = item["values"]
            kept = set(board.get("Signals", "").split(",")) & set(ACCOUNT_SIGNALS + JUDGMENT_SIGNALS)
            fresh: FieldValues = {
                "Size": facts["size"],
                "Signals": sorted(facts["signals"] | kept),
                "Author active": facts["author_active"][:10],
                "Maintainer active": (facts["maintainer_active"] or "")[:10],
                "Follow-up": facts["follow_up"],
            }
            lane = {status: category for category, status in CATEGORY_STATUS.items()}.get(board.get("Status", ""))
            if lane is not None and board.get("Status") == board.get("Bot verdict"):
                fresh["Waiting on"] = waiting_for(
                    lane, facts["signals"] | kept, facts["author_active"], now, board.get("Waiting on") or "Maintainer"
                )
            changed = {
                name: value
                for name, value in fresh.items()
                if (",".join(value) if isinstance(value, list) else value) != board.get(name, "")
            }
            if changed:
                plan["refresh"].append(Refresh(pr=key, item=item["id"], values=changed))
            continue

        guidelines_file = out / f"{repo.replace('/', '__')}.guidelines.md"
        if repo not in guidelines:
            guidelines[repo] = repo_guidelines(repo)
            guidelines_file.write_text(
                "\n\n".join(f"## {k}\n\n{v}" for k, v in guidelines[repo].items()) or "(no guidelines found)"
            )
        profile, author_file = author_research(
            login, pr["createdAt"], org=org, core=core, cache=profiles, out=out / "authors"
        )
        signals = set(facts["signals"])
        if profile["account_age_days"] is not None and profile["account_age_days"] < NEW_ACCOUNT_DAYS:
            signals.add("new-account")
        if profile["ext_prs_30d"] >= BURST_PRS_30D and profile["ext_repos_30d"] >= BURST_REPOS_30D:
            signals.add("pr-burst")
        if (
            profile["ext_closed_sampled"] >= MERGE_RATIO_MIN_SAMPLE
            and profile["ext_merge_ratio"] is not None
            and profile["ext_merge_ratio"] < LOW_MERGE_RATIO
        ):
            signals.add("low-merge-ratio")
        if profile["org_closed_by_core_last_year"] >= REJECTED_HERE_CLOSES:
            signals.add("rejected-here")
        if profile["org_merged"]:
            signals.add("returning-contributor")

        try:
            diff = gh("pr", "diff", str(pr["number"]), "-R", repo)
        except GhError as exc:
            diff = f"[diff unavailable: {exc}]"
        related = related_history(
            org,
            repo,
            title=pr["title"],
            diff=diff,
            skip={key, *competing, *(i["ref"] for i in linked)},
            people=people,
            cutoff=cutoff,
        )
        closer = login_of(pr["timelineItems"]["nodes"][-1]["actor"]) if pr["timelineItems"]["nodes"] else None
        outcome = (
            ""
            if pr["state"] == "OPEN"
            else "merged"
            if pr["merged"]
            else ("closed-by-core" if closer in core else "closed-by-author" if closer == login else "closed-by-other")
        )
        items = linked + related
        dossier = Dossier(
            pr=key,
            facts=Facts(
                url=pr["url"],
                draft=pr["isDraft"],
                created=pr["createdAt"],
                size=facts["size"],
                source_lines=facts["source_lines"],
                source_files=facts["source_files"],
                additions=pr["additions"],
                deletions=pr["deletions"],
                changed_files=pr["changedFiles"],
                author_association=pr["authorAssociation"],
                author_is_trusted=login in trusted,
                author=profile,
                author_file=author_file,
                author_open_prs_in_run=open_by_author.get(login, 0),
                checks=pr["statusCheckRollup"]["state"] if pr["statusCheckRollup"] else None,
                failing_checks=facts["failing_checks"],
                mergeable=pr["mergeable"],
                head_branch=pr["headRefName"],
                commits=pr["commits"]["totalCount"],
                competing_prs=competing,
                core_reviews=facts["core_reviews"],
                core_approved="maintainer-approved" in signals,
                core_commit=facts["core_commit"],
                author_active=facts["author_active"],
                maintainer_active=facts["maintainer_active"],
                follow_up=facts["follow_up"],
                signals=sorted(signals),
                guidelines_file=str(guidelines_file),
            ),
            untrusted=Untrusted(
                title=pr["title"],
                body=text_lines(pr["body"], 6000),
                files=[f"{f['path']} +{f['additions']}/-{f['deletions']}" for f in pr["files"]["nodes"]],
                commit_headlines=[c["commit"]["messageHeadline"] for c in pr["commits"]["nodes"]],
                reviews=[
                    make_entry(tag(r["author"], *people), r["author"], r["submittedAt"], r["body"], r["state"])
                    for r in pr["reviews"]["nodes"]
                ],
                threads=[
                    ThreadEntry(
                        path=t["path"],
                        resolved=t["isResolved"],
                        comments=[
                            make_entry(tag(c["author"], *people), c["author"], c["createdAt"], c["body"])
                            for c in t["comments"]["nodes"]
                        ],
                    )
                    for t in pr["reviewThreads"]["nodes"]
                ],
                comments=[
                    make_entry(tag(c["author"], *people), c["author"], c["createdAt"], c["body"])
                    for c in pr["comments"]["nodes"]
                ],
                linked=linked,
                related=related,
                competing=[siblings[k] for k in competing if k in siblings],
                diff=text_lines(diff_excerpt(diff), 20000),
            ),
            meta=Meta(
                pr_id=pr["id"],
                repo=repo,
                item=item,
                state_hash=current,
                trusted=login in trusted,
                open=pr["state"] == "OPEN" and cutoff is None,
                refs=sorted({*competing, *(i["ref"] for i in items)}),
                pr_refs=sorted(
                    {*competing, *(i["ref"] for i in items if i["kind"] == "pr" and i["state"] == "MERGED")}
                ),
                core_refs=sorted(i["ref"] for i in items if any(c["who"] == "core" for c in i["comments"])),
            ),
        )
        path = out / f"{key.replace('/', '__').replace('#', '_')}.json"
        path.write_text(json.dumps(dossier, indent=1))
        # The outcome stays out of the dossier so a calibration verdict can't read the answer.
        plan["classify"].append(PlanEntry(pr=key, dossier=str(path), outcome=outcome))
        entries.append((key, str(path), login, competing, path.stat().st_size))

    # Competing PRs and PRs by the same author go to one classifier, so it can compare them.
    parent = {key: key for key, *_ in entries}

    def root(key: str) -> str:
        while parent[key] != key:
            key = parent[key]
        return key

    first_by_author: dict[str, str] = {}
    for key, _, login, competing, _ in entries:
        for other in [o for o in competing if o in parent] + [first_by_author.setdefault(login, key)]:
            parent[root(other)] = root(key)
    groups: dict[str, list[tuple[str, int]]] = {}
    for key, path, _, _, size in entries:
        groups.setdefault(root(key), []).append((path, size))
    plan["batches"] = batches(list(groups.values()))
    (out / "plan.json").write_text(json.dumps(plan, indent=1))
    print(
        json.dumps(
            {
                "classify": len(plan["classify"]),
                "batches": len(plan["batches"]),
                "skipped": len(plan["skipped"]),
                "refresh": len(plan["refresh"]),
                "archive": len(plan["archive"]),
                "plan": str(out / "plan.json"),
            }
        )
    )
    return 0


def waiting_for(category: str, signals: set[str], author_active: str, now: dt.datetime, judged: str) -> str:
    """Who moves next: the lane and the mechanical blockers override the classifier's call."""
    if category in ("decide", "salvage", "close"):
        return "Maintainer"
    if signals & AUTHOR_BLOCKERS:
        # An author silent this long won't rebase or fix CI; pinging or adopting it is our move.
        return "Author" if (now - parse_time(author_active)).days < ABANDONED_DAYS else "Maintainer"
    return judged


def normalize(verdict: dict[str, object], dossier: Dossier) -> tuple[Verdict, list[str]]:
    """Validate one classifier verdict against the rubric's hard rules; return (verdict, problems)."""
    for key, allowed in (("category", tuple(CATEGORY_STATUS)), ("confidence", CONFIDENCES), ("waiting_on", WAITING)):
        if verdict.get(key) not in allowed:
            msg = f"{dossier['pr']}: bad {key} {verdict.get(key)!r}"
            raise ValueError(msg)
    category, confidence, waiting = str(verdict["category"]), str(verdict["confidence"]), str(verdict["waiting_on"])
    facts, meta = dossier["facts"], dossier["meta"]

    problems = []
    raw_signals = verdict.get("signals")
    judged = {s for s in raw_signals if isinstance(s, str)} if isinstance(raw_signals, list) else set()
    if unknown := judged - set(JUDGMENT_SIGNALS):
        problems.append(f"dropped unknown signals {sorted(unknown)}")
    signals = set(facts["signals"]) | (judged & set(JUDGMENT_SIGNALS))
    raw_cites = verdict.get("cites")
    cites = {
        f"{meta['repo']}{c}" if c.startswith("#") else c
        for c in (raw_cites if isinstance(raw_cites, list) else [])
        if isinstance(c, str)
    }

    reason = str(verdict.get("close_reason")) if category == "close" else None
    if reason is not None:
        failed = None
        if reason not in CLOSE_REASONS:
            failed = f"unknown close reason {reason!r}"
        elif reason == "slop" and meta["trusted"]:
            failed = "trusted author"
        elif reason == "slop" and not (signals & A_ACCOUNT_SIGNALS and signals & A_CONTENT_SIGNALS):
            failed = "slop needs account and content evidence"
        elif reason == "superseded" and not ("duplicate" in signals and cites & set(meta["pr_refs"])):
            failed = "superseded needs `duplicate` and a cited PR from the dossier"
        elif reason == "abandoned" and "abandoned" not in signals:
            failed = "the activity dates don't show it abandoned"
        elif reason == "declined" and not ("conflicts-with-decision" in signals and cites & set(meta["core_refs"])):
            failed = "declined needs `conflicts-with-decision` and a cited item with a maintainer comment"
        if failed is not None:
            category, reason = ("salvage" if reason == "slop" else "decide"), None
            problems.append(f"close → {category}: {failed}")
        elif reason == "abandoned" and signals & ADOPT_SIGNALS:
            category = "salvage"
            problems.append(
                f"close → salvage: abandoned but worth adopting ({', '.join(sorted(signals & ADOPT_SIGNALS))})"
            )
    if category in ("quick", "review") and "needs-discussion" in signals:
        problems.append(f"{category} → decide: needs-discussion")
        category = "decide"
    if category == "quick" and facts["size"] not in QUICK_SIZES:
        category = "review"
        problems.append(f"quick → review: source size {facts['size']}")
    waiting = waiting_for(category, signals, facts["author_active"], dt.datetime.now(dt.UTC), waiting)
    alt = verdict.get("alt_lane")
    alt_lane = CATEGORY_STATUS[alt] if isinstance(alt, str) and alt in CATEGORY_STATUS and alt != category else ""

    parts = []
    for key, label, limit in NOTE_PARTS:
        text = re.sub(r"[\x00-\x1f\x7f]+", " ", str(verdict.get(key) or "")).strip()
        if key == "why" and reason is not None:
            text = f"{reason}: {text}"
        if text:
            parts.append(f"{label}: {text if len(text) <= limit else text[: limit - 1] + '…'}")
    return Verdict(
        category=category,
        status=CATEGORY_STATUS[category],
        alt_lane=alt_lane,
        close_reason=reason,
        confidence=confidence,
        waiting_on=waiting,
        signals=sorted(signals),
        notes=" · ".join(parts),
        size=facts["size"],
        author_active=facts["author_active"][:10],
        maintainer_active=(facts["maintainer_active"] or "")[:10],
        follow_up=facts["follow_up"],
    ), problems


def plan_writes(current: dict[str, str], verdict: Verdict, state: str) -> tuple[list[FieldValues], bool]:
    """Decide the three ordered write requests for one item; returns (requests, status_kept).

    The first request stores a pending stamp naming both the old and new bot values, so a run that dies
    before the final stamp leaves Status and Notes recognisable as the bot's and the PR is retried.
    """
    stamp = parse_stamp(current.get("Triage stamp"))
    status = current.get("Status")
    owned = CATEGORY_STATUS | LEGACY_STATUS
    bot_statuses = {current.get("Bot verdict")} | {owned[v] for v in stamp["verdicts"] if v in owned}
    status_writable = status in (None, "Untriaged") or status in bot_statuses
    old_notes = current.get("Notes") or ""
    notes_writable = not old_notes or short_hash(old_notes) in stamp["notes"]
    new_notes = {short_hash(verdict["notes"])} if verdict["notes"] else set()

    pending = Stamp(
        state="pending",
        notes=stamp["notes"] | new_notes if notes_writable else stamp["notes"],
        verdicts=stamp["verdicts"] | {verdict["category"]},
    )
    final = Stamp(state=state, notes=new_notes if notes_writable else stamp["notes"], verdicts={verdict["category"]})
    first: FieldValues = {"Bot verdict": verdict["status"], "Triage stamp": format_stamp(pending)}
    second: FieldValues = {
        "Confidence": verdict["confidence"],
        "Alt lane": verdict["alt_lane"],
        "Waiting on": verdict["waiting_on"],
        "Size": verdict["size"],
        "Signals": verdict["signals"],
        "Author active": verdict["author_active"],
        "Maintainer active": verdict["maintainer_active"],
        "Follow-up": verdict["follow_up"],
    }
    if status_writable:
        second["Status"] = verdict["status"]
    if notes_writable:
        second["Notes"] = verdict["notes"]
    third: FieldValues = {
        "Triage stamp": format_stamp(final),
        "Triaged on": dt.datetime.now().astimezone().date().isoformat(),
    }
    return [first, second, third], not status_writable


def mutation_for(
    project_id: str, jobs: list[tuple[str, FieldValues]], fields: dict[str, Field]
) -> tuple[str, dict[str, object], dict[str, int]]:
    """Build one aliased mutation writing several items; also map each alias to its job index."""
    parts: list[str] = []
    declarations = ["$p: ID!"]
    variables: dict[str, object] = {"p": project_id}
    owners: dict[str, int] = {}
    for k, (item_id, values) in enumerate(jobs):
        variables[f"i{k}"] = item_id
        declarations.append(f"$i{k}: ID!")
        for n, (name, value) in enumerate(values.items()):
            field, slot = fields[name], f"{k}_{n}"
            owners[f"m{slot}"] = k
            variables[f"f{slot}"] = field["id"]
            declarations.append(f"$f{slot}: ID!")
            target = f"projectId: $p, itemId: $i{k}, fieldId: $f{slot}"
            if not value:
                parts.append(f"m{slot}: clearProjectV2ItemFieldValue(input: {{{target}}}) {{ clientMutationId }}")
                continue
            if isinstance(value, list):
                variables[f"v{slot}"] = {"multiSelectOptionIds": [field["options"][v] for v in value]}
            elif field["type"] == "SINGLE_SELECT":
                variables[f"v{slot}"] = {"singleSelectOptionId": field["options"][value]}
            elif field["type"] == "DATE":
                variables[f"v{slot}"] = {"date": value}
            else:
                variables[f"v{slot}"] = {"text": value}
            declarations.append(f"$v{slot}: ProjectV2FieldValue!")
            parts.append(
                f"m{slot}: updateProjectV2ItemFieldValue(input: {{{target}, value: $v{slot}}}) {{ clientMutationId }}"
            )
    return f"mutation({', '.join(declarations)}) {{ {' '.join(parts)} }}", variables, owners


def run_writes(project: Project, jobs: list[tuple[str, str, list[FieldValues]]]) -> dict[str, str]:
    """Write each job's requests in order, several items per request; return the PRs that failed and why.

    An item whose request fails skips its later requests, so its pending stamp stays and the next run retries it.
    """
    failed: dict[str, str] = {}
    for start in range(0, len(jobs), ITEMS_PER_WRITE):
        chunk = jobs[start : start + ITEMS_PER_WRITE]
        for phase in range(max(len(writes) for _, _, writes in chunk)):
            live = [
                (pr, item_id, writes[phase])
                for pr, item_id, writes in chunk
                if pr not in failed and phase < len(writes)
            ]
            if not live:
                continue
            query, variables, owners = mutation_for(
                project["id"], [(item_id, values) for _, item_id, values in live], project["fields"]
            )
            try:
                errors = graphql(query, partial=True, **variables).get("errors") or []
            except GhError as exc:
                errors = [GqlError(message=str(exc))]
            for error in errors:
                path = error.get("path") or [""]
                owner = owners.get(str(path[0]))
                for k in [owner] if owner is not None else range(len(live)):
                    failed.setdefault(live[k][0], error["message"][:300])
            time.sleep(POINTS_GAP * len(owners))
    return failed


def parse_verdicts(text: str, wanted: set[str]) -> tuple[dict[str, dict[str, object]], list[str]]:
    """Read JSON-lines verdicts; keep exactly one per planned PR and report everything else."""
    found: dict[str, list[dict[str, object]]] = {}
    problems = []
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError:
            problems.append(f"verdicts line {n}: not JSON")
            continue
        if not isinstance(raw, dict) or not isinstance(raw.get("pr"), str):
            problems.append(f"verdicts line {n}: no pr key")
            continue
        found.setdefault(str(raw["pr"]), []).append(cast("dict[str, object]", raw))

    for pr, verdicts in found.items():
        if pr not in wanted:
            problems.append(f"{pr}: verdict for a PR not in the plan")
        elif len(verdicts) > 1:
            problems.append(f"{pr}: {len(verdicts)} verdicts; keep one")
    return {pr: v[0] for pr, v in found.items() if pr in wanted and len(v) == 1}, problems


def cmd_apply(args: argparse.Namespace) -> int:
    plan = cast("Plan", json.loads(pathlib.Path(args.plan).read_text()))
    if args.apply and plan["as_of"]:
        msg = "this plan was collected with --as-of-age for calibration; it is never written"
        raise SystemExit(msg)
    project = load_project(*parse_project_url(plan["url"]))
    check_project(project)
    verdicts, failures = parse_verdicts(pathlib.Path(args.verdicts).read_text(), {e["pr"] for e in plan["classify"]})
    reported = {failure.split(":")[0] for failure in failures}

    rows: list[Row] = []
    pending: list[tuple[str, Dossier, Verdict, list[str]]] = []
    for entry in plan["classify"]:
        pr = entry["pr"]
        if pr not in verdicts:
            if pr not in reported:
                failures.append(f"{pr}: no verdict")
            continue
        dossier = cast("Dossier", json.loads(pathlib.Path(entry["dossier"]).read_text()))
        try:
            verdict, problems = normalize(verdicts[pr], dossier)
        except ValueError as exc:
            failures.append(str(exc))
            continue
        if dossier["meta"]["open"]:
            pending.append((pr, dossier, verdict, problems))
        else:
            rows.append((pr, "-", verdict, False, [*problems, "not open; not written"], entry["outcome"]))

    item_ids = {pr: dossier["meta"]["item"]["id"] for pr, dossier, _, _ in pending if dossier["meta"]["item"]}
    current = {pr: (dossier["meta"]["item"] or {"values": {}})["values"] for pr, dossier, _, _ in pending}
    if args.apply:
        new = [(pr, dossier["meta"]["pr_id"]) for pr, dossier, _, _ in pending if pr not in item_ids]
        for start in range(0, len(new), ITEMS_PER_WRITE):
            chunk = new[start : start + ITEMS_PER_WRITE]
            adds = " ".join(
                f"a{k}: addProjectV2ItemById(input: {{projectId: $p, contentId: $c{k}}}) {{ item {{ id }} }}"
                for k in range(len(chunk))
            )
            declarations = ", ".join(["$p: ID!", *(f"$c{k}: ID!" for k in range(len(chunk)))])
            try:
                body = graphql(
                    f"mutation({declarations}) {{ {adds} }}",
                    partial=True,
                    p=project["id"],
                    **{f"c{k}": content for k, (_, content) in enumerate(chunk)},
                )
                added = cast("dict[str, dict[str, Id] | None]", body["data"] or {})
            except GhError as exc:
                added = {}
                failures += [f"{pr}: add failed: {exc}" for pr, _ in chunk]
            for k, (pr, _) in enumerate(chunk):
                if (result := added.get(f"a{k}")) is not None:
                    item_ids[pr] = result["item"]["id"]

        # Writes decide ownership from live values, so an item that can't be read is never written.
        known = list(item_ids.items())
        for start in range(0, len(known), 50):
            chunk = known[start : start + 50]
            try:
                live = graphql(
                    "query($ids: [ID!]!) { nodes(ids: $ids) { ... on ProjectV2Item { " + ITEM_FIELDS + " } } }",
                    partial=True,
                    ids=[item_id for _, item_id in chunk],
                )
                nodes = cast("dict[str, list[ProjectItemNode | None]]", live["data"])["nodes"]
            except GhError as exc:
                nodes, reason = [None] * len(chunk), str(exc)
            else:
                reason = "project item disappeared"
            for (pr, _), node in zip(chunk, nodes, strict=True):
                if node:
                    current[pr] = field_values(node["fieldValues"]["nodes"])
                else:
                    failures.append(f"{pr}: {reason}")
                    del item_ids[pr]

    jobs: list[tuple[str, str, list[FieldValues]]] = []
    held: list[str] = []
    for pr, dossier, verdict, problems in pending:
        writes, kept = plan_writes(current[pr], verdict, dossier["meta"]["state_hash"])
        rows.append((pr, current[pr].get("Status") or "-", verdict, kept, problems, ""))
        if args.only_new and (current[pr].get("Status") or "Untriaged") != "Untriaged":
            held.append(pr)
            continue
        if pr in item_ids:
            jobs.append((pr, item_ids[pr], writes))
        elif args.apply and not any(f.startswith(f"{pr}:") for f in failures):
            failures.append(f"{pr}: project item not added")

    if args.apply:
        refresh = [(f"{r['pr']} (refresh)", r["item"], [r["values"]]) for r in plan["refresh"]]
        failures += [f"{pr}: {error}" for pr, error in run_writes(project, jobs + refresh).items()]
        for row in plan["archive"]:
            try:
                graphql(
                    "mutation($p: ID!, $i: ID!) {"
                    " archiveProjectV2Item(input: {projectId: $p, itemId: $i}) { clientMutationId } }",
                    p=project["id"],
                    i=row["item"],
                )
            except GhError as exc:
                failures.append(f"{row['pr']}: archive failed: {exc}")

    print("| PR | Now | → | Conf | Waiting | Outcome | Notes |\n|---|---|---|---|---|---|---|")
    for pr, now, verdict, kept, problems, outcome in rows:
        arrow = f"{verdict['status']} (human override kept)" if kept else verdict["status"]
        extra = f" ⚠ {'; '.join(problems)}" if problems else ""
        print(
            f"| {pr} | {now} | {arrow} | {verdict['confidence']} | {verdict['waiting_on']} | {outcome}"
            f" | {verdict['notes']}{extra} |"
        )
    if outcomes := collections.Counter(
        (verdict["status"], outcome) for _, _, verdict, _, _, outcome in rows if outcome
    ):
        columns = sorted({outcome for _, outcome in outcomes})
        print(f"\n| Lane | {' | '.join(columns)} |\n|---|{'---|' * len(columns)}")
        for status in STATUSES:
            if any(s == status for s, _ in outcomes):
                print(f"| {status} | {' | '.join(str(outcomes[status, c]) for c in columns)} |")
    if plan["refresh"]:
        print(f"\nrefresh (mechanical fields only): {', '.join(r['pr'] for r in plan['refresh'])}")
    if plan["archive"]:
        print(f"\narchive (bot or maintainer PRs): {', '.join(r['pr'] for r in plan['archive'])}")
    if held:
        print(f"\nheld for a reviewed run (already triaged): {', '.join(held)}")
    print(f"\n{'applied' if args.apply else 'dry run'}: {len(rows)} verdicts, {len(plan['skipped'])} unchanged/skipped")
    for failure in failures:
        print(f"FAILED {failure}")
    return 1 if failures else 0


def cmd_ingest(args: argparse.Namespace) -> int:
    out = pathlib.Path(args.dir)
    plan = cast("Plan", json.loads((out / "plan.json").read_text()))
    pr_of = {entry["dossier"]: entry["pr"] for entry in plan["classify"]}
    batch_prs = [frozenset(pr_of[path] for path in batch) for batch in plan["batches"]]
    path = out / "verdicts.jsonl"
    lines = (
        {json.loads(line)["pr"]: line for line in path.read_text().splitlines() if line.strip()}
        if path.exists()
        else {}
    )

    problems = []
    for transcript in args.transcripts:
        texts: list[str] = []
        for line in pathlib.Path(transcript).read_text().splitlines():
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            message = record.get("message") if isinstance(record, dict) else None
            if (
                isinstance(message, dict)
                and record.get("type") == "assistant"
                and isinstance(message.get("content"), list)
            ):
                for block in message["content"]:
                    if not isinstance(block, dict):
                        continue
                    if block.get("type") == "text":
                        texts.append(block["text"])
                    elif block.get("type") == "tool_use" and block.get("name") == "SubagentHandback":
                        handed = (block.get("input") or {}).get("message")
                        if isinstance(handed, str):
                            texts.append(handed)

        verdicts: list[object] | None = None
        for text in reversed(texts):
            match = re.search(r"\[\s*\{.*\}\s*\]", text, re.DOTALL)
            try:
                found = json.loads(match[0]) if match else None
            except json.JSONDecodeError:
                found = None
            if isinstance(found, list):
                verdicts = cast("list[object]", found)
                break
        if verdicts is None:
            problems.append(f"{transcript}: no JSON array in the agent's messages; re-run its batch")
            continue
        prs = [str(v.get("pr")) if isinstance(v, dict) else "" for v in verdicts]
        if len(set(prs)) != len(prs) or frozenset(prs) not in batch_prs:
            problems.append(f"{transcript}: verdicts for {sorted(prs)} don't match one batch; re-run it")
            continue
        lines |= {pr: json.dumps(v) for pr, v in zip(prs, verdicts, strict=True)}

    path.write_text("".join(f"{line}\n" for line in lines.values()))
    missing = [n for n, prs in enumerate(batch_prs) if not prs <= lines.keys()]
    print(json.dumps({"verdicts": len(lines), "batches_missing": missing}))
    for problem in problems:
        print(f"FAILED {problem}")
    return 1 if problems else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Triage open pull requests into a private GitHub Project.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    setup = sub.add_parser("setup")
    setup.add_argument("owner")
    setup.add_argument("--org", action="store_true", help="owner is an organization")
    setup.add_argument("--number", type=int, help="existing project number; omit to create one")
    setup.add_argument("--team", help="org team slug to grant Write")
    setup.add_argument("--prune", action="store_true", help="remove options absent from the spec")
    collect = sub.add_parser("collect")
    collect.add_argument("project", help="project URL")
    collect.add_argument("--out", required=True)
    collect.add_argument("--repo")
    collect.add_argument("--pr", type=int, action="append", help="only these PR numbers (needs --repo)")
    collect.add_argument("--force", action="store_true")
    collect.add_argument(
        "--as-of-age",
        type=int,
        metavar="DAYS",
        help="calibration: judge each PR as it was DAYS after it opened (needs --pr)",
    )
    ingest = sub.add_parser("ingest")
    ingest.add_argument("dir", help="the collect --out directory")
    ingest.add_argument("transcripts", nargs="+", help="classifier output files")
    apply_ = sub.add_parser("apply")
    apply_.add_argument("plan")
    apply_.add_argument("verdicts", help="JSON lines, one verdict per PR")
    apply_.add_argument("--apply", action="store_true", help="write; default is a dry run")
    apply_.add_argument(
        "--only-new", action="store_true", help="write only untriaged cards and refreshes; hold the rest"
    )
    args = parser.parse_args()
    if args.cmd == "collect" and args.pr and not args.repo:
        parser.error("--pr needs --repo")
    if args.cmd == "collect" and args.as_of_age is not None and not args.pr:
        parser.error("--as-of-age needs --pr")
    return {"setup": cmd_setup, "collect": cmd_collect, "ingest": cmd_ingest, "apply": cmd_apply}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
