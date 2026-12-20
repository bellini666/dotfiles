"""Self-check for triage.py: run with `python3 -I test_triage.py`."""

import argparse
import datetime as dt
import json
import pathlib
import re
import sys
import tempfile
import types
from collections.abc import Callable
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.dont_write_bytecode = True  # a __pycache__ inside the skill gets synced to agents and fails skillshare audit
sys.path.insert(0, str(HERE))  # -I drops the script dir from sys.path
import triage  # noqa: E402

FIELDS: dict[str, triage.Field] = {
    name: triage.Field(id=f"F_{name}", databaseId=n, type=data_type, options={opt: f"O_{opt}" for opt in (spec or {})})
    for n, (name, (data_type, spec)) in enumerate(triage.FIELDS.items())
}
PROJECT_URL = "https://github.com/orgs/o/projects/1"
CLOSED_PRS = {20}
CORE = {"core1"}
CONFIG = triage.Config(
    repos=["o/r"], maintainer_team="core", trusted_teams=[], exclude_authors=[], release_file="RELEASE.md"
)
NOW = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)
README = '```toml\nrepos = ["o/r"]\nmaintainer_team = "core"\nrelease_file = "RELEASE.md"\n```\n'
PROFILE = triage.Profile(
    known=True,
    window_end="2026-01-01",
    account_age_days=1000,
    org_prs=0,
    org_merged=0,
    org_closed_by_core_last_year=0,
    org_first_pr=None,
    org_issues=0,
    org_discussions=0,
    ext_prs_90d=0,
    ext_sampled=0,
    ext_prs_30d=0,
    ext_repos_30d=0,
    ext_closed_sampled=0,
    ext_merge_ratio=None,
    ext_median_hours_to_unmerged_close=None,
    ext_repeated_title_share=None,
)


def make_dossier(
    signals: tuple[str, ...] = (),
    *,
    trusted: bool = False,
    size: str = "S",
    item: triage.ItemState | None = None,
    is_open: bool = True,
    pr_refs: tuple[str, ...] = (),
    core_refs: tuple[str, ...] = (),
) -> triage.Dossier:
    facts = triage.Facts(
        url="u",
        draft="draft" in signals,
        created="2026-01-01T00:00:00Z",
        size=size,
        source_lines=1,
        source_files=1,
        additions=1,
        deletions=0,
        changed_files=1,
        author_association="NONE",
        author_is_trusted=trusted,
        author=PROFILE,
        author_file="a",
        author_open_prs_in_run=1,
        checks=None,
        failing_checks=[],
        mergeable="MERGEABLE",
        head_branch="fix",
        commits=1,
        competing_prs=[],
        core_reviews={},
        core_approved=False,
        core_commit=False,
        author_active="2026-01-02T00:00:00Z",
        maintainer_active=None,
        follow_up="Untouched",
        signals=list(signals),
        guidelines_file="g",
    )
    untrusted = triage.Untrusted(
        title="t",
        body=[],
        files=[],
        commit_headlines=[],
        reviews=[],
        threads=[],
        comments=[],
        linked=[],
        related=[],
        competing=[],
        diff=[],
    )
    meta = triage.Meta(
        pr_id="PR1",
        repo="o/r",
        item=item,
        state_hash="s1",
        trusted=trusted,
        open=is_open,
        refs=[*pr_refs, *core_refs],
        pr_refs=list(pr_refs),
        core_refs=list(core_refs),
    )
    return triage.Dossier(pr="o/r#1", facts=facts, untrusted=untrusted, meta=meta)


def verdict(
    category: str, confidence: str = "High", signals: tuple[str, ...] = (), why: str = "x", **extra: object
) -> dict[str, object]:
    return {
        "pr": "o/r#1",
        "category": category,
        "confidence": confidence,
        "waiting_on": "Maintainer",
        "signals": list(signals),
        "why": why,
        **extra,
    }


def normalized(category: str, why: str = "x") -> triage.Verdict:
    return triage.normalize(verdict(category, why=why), make_dossier())[0]


def value_nodes(values: dict[str, str], fields: dict[str, triage.Field]) -> list[dict[str, object]]:
    nodes: list[dict[str, object]] = []
    for name, value in values.items():
        kind = fields[name]["type"]
        if kind == "MULTI_SELECT":
            nodes.append({"options": [{"name": v} for v in value.split(",") if v], "field": {"name": name}})
        else:
            key = {"SINGLE_SELECT": "name", "DATE": "date"}.get(kind, "text")
            nodes.append({key: value, "field": {"name": name}})
    return nodes


class FakeGitHub:
    """In-memory project that answers the queries and mutations setup and apply send."""

    def __init__(
        self,
        items: dict[str, dict[str, str]],
        *,
        public: bool = False,
        fields: dict[str, triage.Field] | None = None,
        readme: str = "",
    ) -> None:
        self.items = items
        self.public = public
        self.fields = fields or FIELDS
        self.readme = readme
        self.mutations = 0
        self.fail_alias: dict[int, str] = {}
        self.fail_items: dict[int, str] = {}
        self.missing_on_live: set[str] = set()
        self.board_items: list[tuple[str, bool, dict[str, str]]] = []
        self.views: list[dict[str, object]] = []
        self.workflows: list[dict[str, object]] = []
        self.deleted_views: list[object] = []

    def graphql(self, query: str, *, partial: bool = False, **variables: object) -> triage.Response:
        if "projectV2(number" in query:
            nodes = [
                {
                    "id": f["id"],
                    "databaseId": f["databaseId"],
                    "name": name,
                    "dataType": f["type"],
                    "options": [{"id": oid, "name": opt} for opt, oid in f["options"].items()],
                }
                for name, f in self.fields.items()
            ]
            project = {
                "id": "P",
                "url": PROJECT_URL,
                "readme": self.readme,
                "public": self.public,
                "fields": {"nodes": nodes},
                "views": {"nodes": []},
            }
            return triage.Response(data={"organization": {"id": "O", "projectV2": project}})
        if "(login: $o) { id }" in query:
            return triage.Response(data={"organization": {"id": "O"}})
        if "workflows(first" in query:
            return triage.Response(
                data={"node": {"views": {"nodes": self.views}, "workflows": {"nodes": self.workflows}}}
            )
        if "deleteProjectV2View" in query:
            self.deleted_views.append(variables["v"])
            return triage.Response(data={})
        if "addProjectV2ItemById" in query:
            added = {}
            for k in range(len(re.findall(r"addProjectV2ItemById", query))):
                item_id = "NEW" if k == 0 else f"NEW{k}"
                self.items.setdefault(item_id, {})
                added[f"a{k}"] = {"item": {"id": item_id}}
            return triage.Response(data=added)
        if "items(first: 100" in query:
            nodes = [
                {
                    "id": url,
                    "isArchived": archived,
                    "project": {"id": "P"},
                    "content": {"url": url},
                    "fieldValues": {"nodes": value_nodes(values, self.fields)},
                }
                for url, archived, values in self.board_items
            ]
            return triage.Response(
                data={"node": {"items": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes}}}
            )
        if query.startswith("query"):
            ids = cast_ids(variables["ids"])
            nodes = [
                None
                if item_id in self.missing_on_live
                else {"id": item_id, "fieldValues": {"nodes": value_nodes(self.items[item_id], self.fields)}}
                for item_id in ids
            ]
            missing = [
                triage.GqlError(message="Could not resolve to a node", path=["nodes", k])
                for k, node in enumerate(nodes)
                if node is None
            ]
            if missing and not partial:
                raise triage.GhError(json.dumps(missing))
            return (
                triage.Response(data={"nodes": nodes}, errors=missing)
                if missing
                else triage.Response(data={"nodes": nodes})
            )

        self.mutations += 1
        failing = self.fail_alias.get(self.mutations)
        if failing == "*":
            return triage.Response(data={}, errors=[triage.GqlError(message="boom")])
        names = {f["id"]: name for name, f in self.fields.items()}
        errors = []
        for key in variables:
            if not (match := re.fullmatch(r"f(\d+)_(\d+)", key)):
                continue
            slot = f"{match[1]}_{match[2]}"
            item_id, name = str(variables[f"i{match[1]}"]), names[str(variables[key])]
            if name == failing or item_id == self.fail_items.get(self.mutations):
                errors.append(triage.GqlError(message="alias failed", path=[f"m{slot}"]))
                continue
            store = self.items.setdefault(item_id, {})
            payload = variables.get(f"v{slot}")
            if not isinstance(payload, dict):
                store.pop(name, None)
            elif "singleSelectOptionId" in payload:
                store[name] = str(payload["singleSelectOptionId"]).removeprefix("O_")
            elif "multiSelectOptionIds" in payload:
                store[name] = ",".join(sorted(str(v).removeprefix("O_") for v in payload["multiSelectOptionIds"]))
            else:
                store[name] = str(payload.get("text", payload.get("date")))
        return triage.Response(data={}, errors=errors) if errors else triage.Response(data={})


def cast_ids(value: object) -> list[str]:
    assert isinstance(value, list)
    return [str(v) for v in value]


def run_apply(
    fake: FakeGitHub,
    dossiers: list[triage.Dossier],
    verdict_lines: list[str],
    *,
    apply: bool = True,
    as_of: bool = False,
    only_new: bool = False,
) -> tuple[int, str]:
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        entries = []
        for n, doss in enumerate(dossiers):
            path = root / f"d{n}.json"
            path.write_text(json.dumps(doss))
            entries.append(
                triage.PlanEntry(pr=doss["pr"], dossier=str(path), outcome="" if doss["meta"]["open"] else "merged")
            )
        plan = triage.Plan(
            url=PROJECT_URL, as_of=as_of, classify=entries, batches=[], skipped=[], archive=[], refresh=[]
        )
        (root / "plan.json").write_text(json.dumps(plan))
        (root / "v.jsonl").write_text("\n".join(verdict_lines) + "\n")
        args = argparse.Namespace(
            plan=str(root / "plan.json"), verdicts=str(root / "v.jsonl"), apply=apply, only_new=only_new
        )
        out = []
        with (
            mock.patch.object(triage, "graphql", fake.graphql),
            mock.patch.object(triage.time, "sleep"),
            mock.patch("builtins.print", lambda *a: out.append(" ".join(map(str, a)))),
        ):
            try:
                code = triage.cmd_apply(args)
            except SystemExit as exc:
                code, out = 2, [*out, str(exc)]
        return code, "\n".join(out)


def item(values: dict[str, str], item_id: str = "I1") -> triage.ItemState:
    return triage.ItemState(id=item_id, archived=False, values=values)


def person(login: str) -> triage.Author:
    return triage.Author(__typename="User", login=login)


def comment(login: str, at: str, body: str = "hi") -> triage.Comment:
    return triage.Comment(author=person(login), body=body, createdAt=at)


def make_commit(headline: str, signer: str, author: str, parents: int = 1) -> triage.CommitNode:
    return triage.CommitNode(
        commit=triage.Commit(
            messageHeadline=headline,
            authoredDate="2026-01-01T00:00:00Z",
            committedDate="2026-01-01T00:00:00Z",
            parents=triage.Counted(totalCount=parents, nodes=[]),
            author=triage.CommitAuthor(user=triage.Login(login=author)),
            signature=triage.Signature(isValid=True, signer=triage.Login(login=signer)),
        )
    )


def make_pr(
    number: int = 1,
    *,
    body: str = "",
    closing: tuple[int, ...] = (),
    author: str = "alice",
    created: str = "2025-12-30T00:00:00Z",
    files: tuple[tuple[str, int], ...] = (("RELEASE.md", 5), ("src/x.py", 3)),
    draft: bool = False,
    mergeable: str = "MERGEABLE",
    reviews: tuple[tuple[str, str], ...] = (),
    comments: tuple[triage.Comment, ...] = (),
    commits: tuple[triage.CommitNode, ...] = (),
) -> triage.PullRequest:
    issue = {
        "number": 0,
        "url": "u",
        "title": "bug",
        "body": "",
        "author": person("eve"),
        "labels": {"nodes": []},
        "comments": {"totalCount": 0, "nodes": []},
        "state": "OPEN",
        "stateReason": None,
    }
    return cast_pr(
        {
            "id": f"PR{number}",
            "number": number,
            "title": f"Fix thing {number}",
            "body": body,
            "url": f"https://github.com/o/r/pull/{number}",
            "state": "OPEN",
            "merged": False,
            "isDraft": draft,
            "createdAt": created,
            "lastEditedAt": None,
            "headRefName": "fix",
            "headRefOid": f"sha{number}",
            "mergeable": mergeable,
            "maintainerCanModify": True,
            "additions": sum(n for _, n in files),
            "deletions": 0,
            "changedFiles": len(files),
            "authorAssociation": "NONE",
            "author": person(author),
            "headRepositoryOwner": {"login": author},
            "baseRefName": "main",
            "statusCheckRollup": {"state": "SUCCESS"},
            "files": {"nodes": [{"path": p, "additions": n, "deletions": 0} for p, n in files]},
            "commits": {"totalCount": len(commits), "nodes": list(commits)},
            "closingIssuesReferences": {"nodes": [{**issue, "number": n} for n in closing]},
            "reviews": {
                "nodes": [
                    {"author": person(who), "state": state, "body": "", "submittedAt": "2025-12-31T00:00:00Z"}
                    for who, state in reviews
                ]
            },
            "reviewThreads": {"nodes": []},
            "comments": {"totalCount": len(comments), "nodes": list(comments)},
            "timelineItems": {"nodes": []},
            "projectItems": {"nodes": []},
        }
    )


def cast_pr(raw: dict[str, object]) -> triage.PullRequest:
    return triage.cast(triage.PullRequest, raw)


def facts_of(pr: triage.PullRequest, contexts: list[triage.Context] | None = None) -> triage.PrFacts:
    return triage.pr_facts(
        pr, repo="o/r", login="alice", core=CORE, config=CONFIG, contexts=contexts or [], competing=[], now=NOW
    )


def test_close_needs_its_evidence() -> None:
    def lane(
        dossier: triage.Dossier, signals: tuple[str, ...] = (), close_reason: str = "", cites: tuple[str, ...] = ()
    ) -> str:
        raw = verdict("close", signals=signals, close_reason=close_reason, cites=list(cites))
        return triage.normalize(raw, dossier)[0]["category"]

    assert lane(make_dossier(("pr-burst",)), ("cosmetic-churn",), close_reason="slop") == "close"
    assert lane(make_dossier(("new-account",)), ("cosmetic-churn",), close_reason="slop") == "salvage"
    assert lane(make_dossier(("low-merge-ratio",), trusted=True), ("duplicate",), close_reason="slop") == "salvage"
    assert lane(make_dossier(), ("templated-cross-repo", "duplicate"), close_reason="slop") == "close"
    assert lane(make_dossier(pr_refs=("o/r#2",)), ("duplicate",), close_reason="superseded", cites=("#2",)) == "close"
    assert lane(make_dossier(pr_refs=("o/r#3",)), ("duplicate",), close_reason="superseded", cites=("#2",)) == "decide"
    assert lane(make_dossier(pr_refs=("o/r#2",)), close_reason="superseded", cites=("o/r#2",)) == "decide"
    assert lane(make_dossier(("abandoned",)), close_reason="abandoned") == "close"
    assert lane(make_dossier(), close_reason="abandoned") == "decide"
    assert (
        lane(make_dossier(core_refs=("o/r#7",)), ("conflicts-with-decision",), close_reason="declined", cites=("#7",))
        == "close"
    )
    assert (
        lane(make_dossier(pr_refs=("o/r#7",)), ("conflicts-with-decision",), close_reason="declined", cites=("#7",))
        == "decide"
    )
    assert lane(make_dossier(), close_reason="because") == "decide"


def test_quick_win_caps_at_size_s() -> None:
    assert triage.normalize(verdict("quick"), make_dossier(size="S"))[0]["category"] == "quick"
    v, problems = triage.normalize(verdict("quick"), make_dossier(size="M"))
    assert v["category"] == "review"
    assert problems


def test_classifier_signals_are_limited() -> None:
    v, problems = triage.normalize(
        verdict("quick", signals=("maintainer-approved", "made-up", "clear-scope")), make_dossier()
    )
    assert v["signals"] == ["clear-scope"]
    assert problems


def test_waiting_on_follows_lane_blockers_and_author_activity() -> None:
    def waiting(category: str, signals: tuple[str, ...], days_idle: int, close_reason: str = "") -> str:
        dossier = make_dossier(signals)
        dossier["facts"]["author_active"] = triage.iso(dt.datetime.now(dt.UTC) - dt.timedelta(days=days_idle))
        return triage.normalize(verdict(category, close_reason=close_reason), dossier)[0]["waiting_on"]

    for signal in ("draft", "conflicts", "no-release-file", "ci-failing"):
        assert waiting("review", (signal,), 3) == "Author", signal
        assert waiting("review", (signal,), 400) == "Maintainer", "a long-silent author won't rebase; it's our move"
    assert waiting("quick", ("no-tests",), 3) == "Maintainer"
    assert waiting("decide", ("conflicts",), 3) == "Maintainer", "no rebase before the yes/no"
    assert waiting("close", ("abandoned", "draft"), 400, close_reason="abandoned") == "Maintainer"


def test_lane_guards() -> None:
    v, problems = triage.normalize(
        verdict("close", close_reason="abandoned", signals=("real-bug",)), make_dossier(("abandoned",))
    )
    assert v["category"] == "salvage"
    assert v["notes"].startswith("Why: abandoned: ")
    assert problems
    assert (
        triage.normalize(verdict("close", close_reason="abandoned"), make_dossier(("abandoned",)))[0]["category"]
        == "close"
    )
    assert triage.normalize(verdict("review", signals=("needs-discussion",)), make_dossier())[0]["category"] == "decide"
    assert triage.normalize(verdict("quick", alt_lane="decide"), make_dossier())[0]["alt_lane"] == "Decide"
    assert triage.normalize(verdict("quick", alt_lane="review"), make_dossier(size="M"))[0]["alt_lane"] == "", (
        "alt equal to the lane is dropped"
    )
    assert triage.normalize(verdict("quick", alt_lane="later"), make_dossier())[0]["alt_lane"] == ""


def test_notes_are_assembled_and_capped() -> None:
    v, _ = triage.normalize(
        verdict("close", why="a\nb" + "x" * 400, risk="", next="close", close_reason="abandoned"),
        make_dossier(("abandoned",)),
    )
    why, nxt = v["notes"].split(" · ")
    assert why.startswith("Why: abandoned: a b")
    assert len(why) == len("Why: ") + 180
    assert nxt == "Next: close"


def test_bad_values_raise() -> None:
    for bad in ({"category": "Z"}, {"category": "C"}, {"confidence": "Sure"}, {"waiting_on": "CI"}, {"category": None}):
        try:
            triage.normalize({**verdict("quick"), **bad}, make_dossier())
            raise AssertionError(bad)
        except ValueError:
            pass


def test_size_uses_larger_of_lines_and_files() -> None:
    assert [
        triage.size_of(3, 2, 1),
        triage.size_of(30, 0, 1),
        triage.size_of(5, 0, 12),
        triage.size_of(5000, 0, 2),
    ] == ["XS", "S", "L", "XL"]


def test_source_size_ignores_support_files() -> None:
    files = (
        ("RELEASE.md", 10),
        ("strawberry/x.py", 1),
        ("tests/test_x.py", 57),
        ("docs/x.md", 30),
        ("uv.lock", 900),
        ("tests/__snapshots__/a.ambr", 40),
    )
    assert triage.source_size(make_pr(files=files)) == ("XS", 1, 1)


def test_core_commit_ignores_merges() -> None:
    assert not triage.core_commit(make_pr(commits=(make_commit("Merge branch 'main' into x", "core1", "core1"),)), CORE)
    assert not triage.core_commit(make_pr(commits=(make_commit("sync", "core1", "core1", parents=2),)), CORE)
    assert triage.core_commit(make_pr(commits=(make_commit("fix typing", "web-flow", "core1"),)), CORE)
    assert not triage.core_commit(make_pr(commits=(make_commit("fix typing", "web-flow", "alice"),)), CORE)


def test_latest_core_review_wins() -> None:
    signals = facts_of(
        make_pr(reviews=(("core1", "APPROVED"), ("core1", "CHANGES_REQUESTED"), ("core1", "COMMENTED")))
    )["signals"]
    assert "changes-requested" in signals
    assert "maintainer-approved" not in signals


def test_conflicts_and_abandoned() -> None:
    old = "2025-06-01T00:00:00Z"
    assert "conflicts" in facts_of(make_pr(mergeable="CONFLICTING"))["signals"]
    assert "abandoned" in facts_of(make_pr(created=old, draft=True))["signals"]
    assert "abandoned" not in facts_of(make_pr(created=old))["signals"], "waiting on us is not abandoned"
    assert (
        "abandoned" in facts_of(make_pr(created=old, comments=(comment("core1", "2025-07-01T00:00:00Z"),)))["signals"]
    )
    approved = make_pr(
        created=old,
        reviews=(("core1", "APPROVED"),),
        commits=(make_commit("Merge branch 'main' into fix", "core1", "core1"),),
    )
    assert "abandoned" not in facts_of(approved)["signals"], (
        "an approval or an update-branch merge asks nothing of the author"
    )
    carried = make_pr(created=old, draft=True, commits=(make_commit("finish the fix", "core1", "core1"),))
    assert "abandoned" not in facts_of(carried)["signals"], (
        "a maintainer committing after the author is carrying the PR"
    )
    assert "abandoned" not in facts_of(make_pr(draft=True))["signals"]
    pr = make_pr()
    assert triage.state_hash(pr, [], abandoned=True, config=CONFIG) != triage.state_hash(
        pr, [], abandoned=False, config=CONFIG
    )


def test_follow_up_tracks_who_moved_last() -> None:
    asked = comment("core1", "2025-12-31T00:00:00Z")
    answered = comment("alice", "2026-01-01T00:00:00Z")
    asked_again = comment("core1", "2026-01-02T00:00:00Z")
    pushed = make_commit("address review", "alice", "alice")
    cases = [
        (make_pr(), "Untouched"),
        (make_pr(comments=(asked,)), "Awaiting author"),
        (make_pr(comments=(asked, answered)), "Author answered"),
        (make_pr(comments=(asked,), commits=(pushed,)), "Author answered"),
        (make_pr(comments=(asked, answered, asked_again)), "Awaiting author"),
        (make_pr(reviews=(("core1", "APPROVED"),)), "Maintainer engaged"),
        (make_pr(commits=(make_commit("finish the fix", "core1", "core1"),)), "Maintainer engaged"),
        (make_pr(commits=(make_commit("Merge branch 'main' into fix", "core1", "core1"),)), "Maintainer engaged"),
    ]
    for n, (pr, expected) in enumerate(cases):
        assert facts_of(pr)["follow_up"] == expected, (n, facts_of(pr)["follow_up"], expected)
    assert normalized("quick")["follow_up"] == "Untouched"


def test_required_checks_decide_ci_failing() -> None:
    optional = triage.Context(name="e2e", conclusion="FAILURE", isRequired=False)
    required = triage.Context(name="unit", conclusion="SUCCESS", isRequired=True)
    facts = facts_of(make_pr(), [optional, required])
    assert "ci-failing" not in facts["signals"]
    assert facts["failing_checks"] == ["e2e"]
    assert "ci-failing" in facts_of(make_pr(), [triage.Context(name="e2e", conclusion="FAILURE")])["signals"]


def test_diff_excerpt_puts_source_first() -> None:
    def chunk(path: str, lines: int) -> str:
        return f"diff --git a/{path} b/{path}\n" + "".join(f"+line {n}\n" for n in range(lines))

    out = triage.diff_excerpt(chunk("tests/test_x.py", 500) + chunk("uv.lock", 1000) + chunk("strawberry/x.py", 3))
    assert out.index("strawberry/x.py") < out.index("tests/test_x.py")
    assert "[uv.lock skipped" in out
    assert "+line 999" not in out


def test_author_research_uses_the_window_before_the_pr() -> None:
    def pr(number: int, state: str, closed: str, closer: str = "", title: str = "a") -> dict[str, object]:
        return {
            "number": number,
            "url": "u",
            "title": title,
            "state": state,
            "merged": state == "MERGED",
            "createdAt": "2026-03-01T00:00:00Z",
            "closedAt": closed,
            "repository": {"nameWithOwner": "o/r"},
            "timelineItems": {"nodes": [{"actor": {"login": closer}}] if closer else []},
            "comments": {"nodes": [{"author": person("core1"), "body": "no thanks", "createdAt": closed}]},
        }

    def ext(repo: str, state: str, created: str, closed: str, title: str) -> dict[str, object]:
        return {
            "title": title,
            "state": state,
            "merged": state == "MERGED",
            "createdAt": created,
            "closedAt": closed,
            "additions": 1,
            "deletions": 1,
            "repository": {"nameWithOwner": repo, "stargazerCount": 5},
        }

    data = {
        "user": {"createdAt": "2026-06-01T00:00:00Z"},
        "org": {
            "issueCount": 3,
            "nodes": [
                pr(1, "CLOSED", "2026-03-02T00:00:00Z", "core1"),
                pr(2, "MERGED", "2026-07-15T00:00:00Z"),
                pr(3, "MERGED", "2026-05-01T00:00:00Z"),
            ],
        },
        "ext": {
            "issueCount": 3,
            "nodes": [
                ext("x/a", "CLOSED", "2026-06-20T00:00:00Z", "2026-06-20T02:00:00Z", "Fix typo in README"),
                ext("x/b", "CLOSED", "2026-06-21T00:00:00Z", "2026-06-21T04:00:00Z", "Fix typo in README"),
                ext("x/c", "MERGED", "2026-04-01T00:00:00Z", "2026-04-02T00:00:00Z", "Add feature"),
            ],
        },
        "iss": {"issueCount": 2},
        "dis": {"discussionCount": 1},
    }
    seen: dict[str, object] = {}

    def fake(query: str, *, partial: bool = False, **variables: object) -> triage.Response:
        seen.update(variables)
        return triage.Response(data=data)

    cache: dict[str, tuple[triage.Profile, str]] = {}
    with tempfile.TemporaryDirectory() as tmp, mock.patch.object(triage, "graphql", fake):
        profile, path = triage.author_research(
            "alice", "2026-06-30T12:00:00Z", org="o", core=CORE, cache=cache, out=pathlib.Path(tmp)
        )
        saved = json.loads(pathlib.Path(path).read_text())
        assert (
            triage.author_research(
                "alice", "2026-06-30T12:00:00Z", org="o", core=CORE, cache=cache, out=pathlib.Path(tmp)
            )[0]
            is profile
        )
    assert "created:<=2026-06-30" in str(seen["org"])
    assert "-org:o" in str(seen["ext"])
    assert "created:2026-04-01..2026-06-30" in str(seen["ext"])
    assert profile["account_age_days"] == 29
    assert profile["org_merged"] == 1
    assert profile["org_closed_by_core_last_year"] == 1
    assert profile["ext_prs_30d"] == 2
    assert profile["ext_repos_30d"] == 2
    assert profile["ext_merge_ratio"] == 0.33
    assert profile["ext_median_hours_to_unmerged_close"] == 3.0
    assert profile["ext_repeated_title_share"] == 0.67
    assert saved["untrusted"]["org_rejected"][0]["core_comments"][0]["body"] == "no thanks"


def collect_fake(prs: list[triage.PullRequest]) -> Callable[..., triage.Response]:
    project = FakeGitHub({}, readme=README)

    def fake(query: str, *, partial: bool = False, **variables: object) -> triage.Response:
        if "projectV2(number" in query:
            return project.graphql(query)
        if "pullRequests(states: OPEN" in query:
            page = {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": prs}
            return triage.Response(data={"repository": {"pullRequests": page}})
        if "isRequired(pullRequestNumber" in query:
            return triage.Response(data={"repository": {"pr": {"statusCheckRollup": {"contexts": {"nodes": []}}}}})
        if "user(login: $l)" in query:
            return triage.Response(
                data={
                    "user": None,
                    "org": {"issueCount": 0, "nodes": []},
                    "ext": {"issueCount": 0, "nodes": []},
                    "iss": {"issueCount": 0},
                    "dis": {"discussionCount": 0},
                }
            )
        if "search(" in query:
            return triage.Response(data={alias: {"nodes": []} for alias in re.findall(r"(\w+): search\(", query)})
        if "object(expression" in query:
            return triage.Response(data={"repo": None, "org": None})
        if "issueOrPullRequest(" in query:
            kinds = {
                alias: {"__typename": "PullRequest" if int(n) in CLOSED_PRS else "Issue"}
                for alias, n in re.findall(r"(\w+): issueOrPullRequest\(number: (\d+)\)", query)
            }
            return triage.Response(data={"repository": kinds})
        raise AssertionError(query[:80])

    return fake


def fake_gh(*args: str, stdin: str | None = None, graphql_body: bool = False) -> str:
    if args[:2] == ("pr", "diff"):
        return "diff --git a/src/x.py b/src/x.py\n+def helper():\n"
    return "core1\n"


def run_collect(prs: list[triage.PullRequest], tmp: str) -> triage.Plan:
    args = argparse.Namespace(project=PROJECT_URL, out=tmp, repo=None, pr=None, force=False, as_of_age=None)
    with (
        mock.patch.object(triage, "graphql", collect_fake(prs)),
        mock.patch.object(triage, "gh", fake_gh),
        mock.patch.object(triage, "BATCH_FILES", 3),
        mock.patch("builtins.print"),
    ):
        assert triage.cmd_collect(args) == 0
    return triage.cast(triage.Plan, json.loads((pathlib.Path(tmp) / "plan.json").read_text()))


def test_collect_links_competing_prs_and_groups_batches() -> None:
    prs = [
        make_pr(10, closing=(5,)),
        make_pr(13, author="carol"),
        make_pr(11, body="Other approach, refs #5", author="bob"),
        make_pr(12),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        plan = run_collect(prs, tmp)
        dossiers = {
            e["pr"]: triage.cast(triage.Dossier, json.loads(pathlib.Path(e["dossier"]).read_text()))
            for e in plan["classify"]
        }
        pr_of = {e["dossier"]: e["pr"] for e in plan["classify"]}
        assert [[pr_of[p] for p in batch] for batch in plan["batches"]] == [["o/r#10", "o/r#11", "o/r#12"], ["o/r#13"]]
    assert dossiers["o/r#11"]["facts"]["competing_prs"] == ["o/r#10"]
    assert dossiers["o/r#10"]["facts"]["competing_prs"] == ["o/r#11"]
    assert dossiers["o/r#11"]["untrusted"]["competing"][0]["pr"] == "o/r#10"
    assert "competing-pr" in dossiers["o/r#10"]["facts"]["signals"]
    assert dossiers["o/r#13"]["facts"]["competing_prs"] == []
    assert dossiers["o/r#10"]["facts"]["size"] == "XS"
    assert "no-release-file" not in dossiers["o/r#10"]["facts"]["signals"]


def test_a_shared_closed_pr_is_not_competition() -> None:
    prs = [make_pr(10, body="Builds on #20"), make_pr(11, body="Same anchoring as #20", author="bob")]
    with tempfile.TemporaryDirectory() as tmp:
        plan = run_collect(prs, tmp)
        competing = {
            e["pr"]: json.loads(pathlib.Path(e["dossier"]).read_text())["facts"]["competing_prs"]
            for e in plan["classify"]
        }
    assert competing == {"o/r#10": [], "o/r#11": []}, competing


def test_as_of_hides_prs_opened_later() -> None:
    prs = [
        make_pr(10, closing=(5,), created="2026-01-01T00:00:00Z"),
        make_pr(11, closing=(5,), author="bob", created="2026-03-01T00:00:00Z"),
    ]
    args = argparse.Namespace(project=PROJECT_URL, out="", repo="o/r", pr=[10, 11], force=False, as_of_age=7)
    pages = iter(prs)

    def fake(query: str, *, partial: bool = False, **variables: object) -> triage.Response:
        if "pullRequest(number: $num)" in query:
            return triage.Response(data={"repository": {"pullRequest": next(pages)}})
        return collect_fake([])(query, partial=partial, **variables)

    with tempfile.TemporaryDirectory() as tmp:
        args.out = tmp
        with (
            mock.patch.object(triage, "graphql", fake),
            mock.patch.object(triage, "gh", fake_gh),
            mock.patch("builtins.print"),
        ):
            assert triage.cmd_collect(args) == 0
        plan = triage.cast(triage.Plan, json.loads((pathlib.Path(tmp) / "plan.json").read_text()))
        competing = {
            e["pr"]: json.loads(pathlib.Path(e["dossier"]).read_text())["facts"]["competing_prs"]
            for e in plan["classify"]
        }
    assert competing == {"o/r#10": [], "o/r#11": ["o/r#10"]}, competing


def test_refresh_recomputes_waiting_on() -> None:
    recent = triage.iso(dt.datetime.now(dt.UTC) - dt.timedelta(days=1))
    pr = make_pr(13, author="carol", created=recent, mergeable="CONFLICTING")
    with tempfile.TemporaryDirectory() as tmp:
        state = json.loads(pathlib.Path(run_collect([pr], tmp)["classify"][0]["dossier"]).read_text())["meta"][
            "state_hash"
        ]
        board = {
            "Status": "Review",
            "Bot verdict": "Review",
            "Triage stamp": f"{state}.n.review",
            "Waiting on": "Maintainer",
        }
        pr["projectItems"]["nodes"] = [
            triage.ProjectItemNode(
                id="I13",
                isArchived=False,
                project=triage.Id(id="P"),
                fieldValues=triage.cast(triage.Nodes[triage.FieldValue], {"nodes": value_nodes(board, FIELDS)}),
            )
        ]
        assert run_collect([pr], tmp)["refresh"][0]["values"].get("Waiting on") == "Author"
        board |= {"Status": "Decide"}
        pr["projectItems"]["nodes"][0]["fieldValues"] = triage.cast(
            triage.Nodes[triage.FieldValue], {"nodes": value_nodes(board, FIELDS)}
        )
        assert "Waiting on" not in run_collect([pr], tmp)["refresh"][0]["values"], (
            "a card a human moved keeps its Waiting on"
        )


def test_refresh_keeps_judgment_signals_of_unchanged_prs() -> None:
    pr = make_pr(13, author="carol")
    with tempfile.TemporaryDirectory() as tmp:
        state = json.loads(pathlib.Path(run_collect([pr], tmp)["classify"][0]["dossier"]).read_text())["meta"][
            "state_hash"
        ]
        board = {"Status": "Review", "Triage stamp": f"{state}.n.review", "Signals": "ci-failing,pr-burst,real-bug"}
        pr["projectItems"]["nodes"] = [
            triage.ProjectItemNode(
                id="I13",
                isArchived=False,
                project=triage.Id(id="P"),
                fieldValues=triage.cast(triage.Nodes[triage.FieldValue], {"nodes": value_nodes(board, FIELDS)}),
            )
        ]
        plan = run_collect([pr], tmp)
    assert plan["classify"] == []
    assert plan["skipped"][0]["reason"] == "unchanged"
    signals = plan["refresh"][0]["values"]["Signals"]
    assert isinstance(signals, list)
    assert "ci-failing" not in signals
    assert {"pr-burst", "real-bug", "no-tests"} <= set(signals)
    assert plan["refresh"][0]["values"]["Follow-up"] == "Untouched"


def test_skip_rule() -> None:
    triaged = item({"Status": "Quick win", "Triage stamp": "abc.n1.quick"})
    assert triage.should_skip(triaged, "abc", force=False)
    assert not triage.should_skip(triaged, "abc", force=True)
    assert not triage.should_skip(triaged, "zzz", force=False)
    assert not triage.should_skip(item({**triaged["values"], "Status": "Untriaged"}), "abc", force=False)
    assert not triage.should_skip(
        item({**triaged["values"], "Triage stamp": "pending.n1.quick"}), "pending", force=False
    )
    assert not triage.should_skip(None, "abc", force=False)


def test_human_overrides_stick() -> None:
    fake = FakeGitHub({"I1": {}})
    assert run_apply(fake, [make_dossier(item=item({}))], [json.dumps(verdict("quick", why="bot note"))])[0] == 0
    assert fake.items["I1"]["Status"] == "Quick win"
    assert fake.items["I1"]["Notes"] == "Why: bot note"

    fake.items["I1"]["Status"] = "Review"
    fake.items["I1"]["Notes"] = "maintainer wrote this"
    code, out = run_apply(fake, [make_dossier(item=item({}))], [json.dumps(verdict("salvage", why="new bot note"))])
    assert code == 0
    assert "human override kept" in out
    assert fake.items["I1"]["Status"] == "Review"
    assert fake.items["I1"]["Notes"] == "maintainer wrote this"
    assert fake.items["I1"]["Bot verdict"] == "Salvage"

    code, _ = run_apply(fake, [make_dossier(item=item({}))], [json.dumps(verdict("quick", why="third"))])
    assert fake.items["I1"]["Notes"] == "maintainer wrote this", "human notes must survive every later run"


def test_legacy_cards_stay_bot_owned() -> None:
    legacy = {"Status": "C · Quick win", "Bot verdict": "C · Quick win", "Triage stamp": "s.n.C"}
    assert not triage.plan_writes(legacy, normalized("review"), "s2")[1]
    assert not triage.plan_writes({**legacy, "Bot verdict": ""}, normalized("review"), "s2")[1]
    assert triage.plan_writes({**legacy, "Status": "D · Heavy review"}, normalized("review"), "s2")[1]


def test_partial_failures_are_retried_and_stay_writable() -> None:
    # Keys number the second run's three write requests; "*" fails a whole request, a name fails one alias.
    for failing in ({1: "*"}, {1: "Triage stamp"}, {2: "Signals"}, {2: "*"}, {3: "*"}, {3: "Triage stamp"}):
        fake = FakeGitHub({"I1": {}})
        run_apply(fake, [make_dossier(item=item({}))], [json.dumps(verdict("quick", why="first"))])
        fake.fail_alias = {k + fake.mutations: v for k, v in failing.items()}
        changed = make_dossier(item=item({}))
        changed["meta"]["state_hash"] = "s2"
        code, _ = run_apply(fake, [changed], [json.dumps(verdict("review", why="second"))])
        assert code == 1, failing
        store = fake.items["I1"]
        assert not triage.should_skip(item(store), "s2", force=False), (failing, store)
        writes, kept = triage.plan_writes(store, normalized("salvage", "third"), "s3")
        assert not kept, (failing, store)
        assert writes[1].get("Notes") == "Why: third", (failing, store)


def test_batched_writes_fail_only_the_broken_item() -> None:
    fake = FakeGitHub({"I1": {}, "I2": {}})
    fake.fail_items = {2: "I1"}
    second = make_dossier(item=item({}, "I2"))
    second["pr"] = "o/r#2"
    code, out = run_apply(
        fake,
        [make_dossier(item=item({})), second],
        [json.dumps(verdict("quick")), json.dumps({**verdict("decide"), "pr": "o/r#2"})],
    )
    assert code == 1
    assert "FAILED o/r#1" in out
    assert "o/r#2:" not in out
    assert fake.mutations == 3
    assert fake.items["I2"]["Status"] == "Decide"
    assert not fake.items["I2"]["Triage stamp"].startswith("pending")
    assert "Status" not in fake.items["I1"]
    assert fake.items["I1"]["Triage stamp"].startswith("pending")


def test_mutation_for_clears_empty_values() -> None:
    query, variables, owners = triage.mutation_for(
        "P", [("I", {"Signals": [], "Status": "Quick win"}), ("J", {"Triaged on": "2026-11-22"})], FIELDS
    )
    assert "clearProjectV2ItemFieldValue" in query
    assert "v0_0" not in variables
    assert variables["v0_1"] == {"singleSelectOptionId": "O_Quick win"}
    assert variables["v1_0"] == {"date": "2026-11-22"}
    assert owners == {"m0_0": 0, "m0_1": 0, "m1_0": 1}


def test_http_error_bodies_raise() -> None:
    http_error = types.SimpleNamespace(returncode=1, stdout='{"message":"Not Found","status":"404"}', stderr="")
    calls: list[Callable[[], object]] = [
        lambda: triage.team_members("o", "typo"),
        lambda: triage.graphql("mutation { x }", partial=True),
    ]
    with mock.patch.object(triage.subprocess, "run", return_value=http_error), mock.patch.object(triage.time, "sleep"):
        for call in calls:
            try:
                call()
                msg = "HTTP error passed as success"
                raise AssertionError(msg)
            except triage.GhError:
                pass


def test_rate_limit_is_retried() -> None:
    limited = types.SimpleNamespace(
        returncode=1, stdout='{"message":"You have exceeded a secondary rate limit"}', stderr=""
    )
    ok = types.SimpleNamespace(returncode=0, stdout='{"data":{"x":1}}', stderr="")
    with (
        mock.patch.object(triage.subprocess, "run", side_effect=[limited, ok]),
        mock.patch.object(triage.time, "sleep") as sleep,
    ):
        assert triage.graphql("query { x }")["data"] == {"x": 1}
        assert sleep.called


def test_gateway_errors_are_retried() -> None:
    gateway = types.SimpleNamespace(returncode=1, stdout="<html>502 Bad Gateway</html>", stderr="")
    ok = types.SimpleNamespace(returncode=0, stdout='{"data":{"x":1}}', stderr="")
    with (
        mock.patch.object(triage.subprocess, "run", side_effect=[gateway, ok]),
        mock.patch.object(triage.time, "sleep"),
    ):
        assert triage.graphql("mutation { x }")["data"] == {"x": 1}


def test_gateway_errors_on_create_are_not_retried() -> None:
    gateway = types.SimpleNamespace(returncode=1, stdout="<html>502 Bad Gateway</html>", stderr="")
    with (
        mock.patch.object(triage.subprocess, "run", return_value=gateway) as run,
        mock.patch.object(triage.time, "sleep"),
    ):
        try:
            triage.graphql('mutation { createProjectV2(input: {title: "x"}) { projectV2 { number } } }')
            msg = "create retried or passed after a gateway error"
            raise AssertionError(msg)
        except triage.GhError:
            pass
        assert run.call_count == 1


def test_apply_refuses_public_project() -> None:
    fake = FakeGitHub({"I1": {}}, public=True)
    code, out = run_apply(fake, [make_dossier(item=item({}))], [json.dumps(verdict("quick"))])
    assert code != 0
    assert fake.mutations == 0
    assert "public" in out


def test_apply_refuses_missing_options() -> None:
    fields = {**FIELDS, "Signals": triage.Field(id="F_Signals", databaseId=99, type="MULTI_SELECT", options={})}
    fake = FakeGitHub({"I1": {}}, fields=fields)
    code, out = run_apply(fake, [make_dossier(item=item({}))], [json.dumps(verdict("quick"))])
    assert code != 0
    assert fake.mutations == 0
    assert "setup" in out


def test_apply_refuses_calibration_plans() -> None:
    fake = FakeGitHub({"I1": {}})
    code, out = run_apply(fake, [make_dossier(item=item({}))], [json.dumps(verdict("quick"))], as_of=True)
    assert code != 0
    assert fake.mutations == 0
    assert "calibration" in out


def test_apply_continues_after_one_pr_fails() -> None:
    fake = FakeGitHub({"I1": {}, "I2": {}})
    fake.missing_on_live = {"I1"}
    second = make_dossier(item=item({}, "I2"))
    second["pr"] = "o/r#2"
    code, out = run_apply(
        fake,
        [make_dossier(item=item({})), second],
        [json.dumps(verdict("quick")), json.dumps({**verdict("review"), "pr": "o/r#2"})],
    )
    assert code == 1
    assert "o/r#1" in out
    assert fake.items["I2"].get("Status") == "Review"
    assert "Status" not in fake.items["I1"]


def test_only_new_holds_triaged_cards() -> None:
    fake = FakeGitHub({"I1": {"Status": "Untriaged"}, "I2": {"Status": "Review", "Bot verdict": "Review"}})
    second = make_dossier(item=item({}, "I2"))
    second["pr"] = "o/r#2"
    code, out = run_apply(
        fake,
        [make_dossier(item=item({})), second],
        [json.dumps(verdict("quick")), json.dumps({**verdict("decide"), "pr": "o/r#2"})],
        only_new=True,
    )
    assert code == 0
    assert fake.items["I1"]["Status"] == "Quick win"
    assert fake.items["I2"]["Status"] == "Review"
    assert "held for a reviewed run (already triaged): o/r#2" in out


def test_apply_reads_live_values_of_new_items() -> None:
    fake = FakeGitHub({"NEW": {"Status": "Review", "Notes": "human"}})
    run_apply(fake, [make_dossier(item=None)], [json.dumps(verdict("quick"))])
    assert fake.items["NEW"]["Status"] == "Review"
    assert fake.items["NEW"]["Notes"] == "human"


def test_apply_never_writes_closed_prs() -> None:
    fake = FakeGitHub({})
    code, out = run_apply(fake, [make_dossier(item=None, is_open=False)], [json.dumps(verdict("quick"))])
    assert code == 0
    assert fake.mutations == 0
    assert "not open" in out
    assert "| Quick win | 1 |" in out


def test_duplicate_and_stray_verdicts_fail() -> None:
    fake = FakeGitHub({"I1": {}})
    lines = [
        json.dumps(verdict("quick")),
        json.dumps(verdict("review")),
        json.dumps({**verdict("quick"), "pr": "x/y#9"}),
        "{}",
        "nope",
    ]
    code, out = run_apply(fake, [make_dossier(item=item({}))], lines)
    assert code == 1
    assert fake.mutations == 0
    assert "2 verdicts" in out
    assert "x/y#9" in out
    assert "line 4" in out
    assert "line 5" in out


def test_ingest_copies_each_batch_once() -> None:
    def transcript(path: pathlib.Path, prs: list[str]) -> str:
        array = json.dumps([{"pr": pr, "category": "quick"} for pr in prs])
        records = [
            {"type": "user", "message": {"content": "go"}},
            {"type": "assistant", "message": {"content": [{"type": "text", "text": f"```json\n{array}\n```"}]}},
        ]
        path.write_text("\n".join(json.dumps(r) for r in records))
        return str(path)

    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        entries = [triage.PlanEntry(pr=f"o/r#{n}", dossier=f"d{n}", outcome="") for n in (1, 2)]
        plan = triage.Plan(
            url=PROJECT_URL, as_of=False, classify=entries, batches=[["d1"], ["d2"]], skipped=[], archive=[], refresh=[]
        )
        (root / "plan.json").write_text(json.dumps(plan))
        good, bad = transcript(root / "t1", ["o/r#1"]), transcript(root / "t2", ["o/r#1", "o/r#2"])
        out: list[str] = []
        with mock.patch("builtins.print", lambda *a: out.append(" ".join(map(str, a)))):
            code = triage.cmd_ingest(argparse.Namespace(dir=tmp, transcripts=[good, bad]))
        lines = (root / "verdicts.jsonl").read_text().splitlines()
    assert code == 1
    assert [json.loads(line)["pr"] for line in lines] == ["o/r#1"]
    assert '"batches_missing": [1]' in out[0]
    assert "t2" in out[1]


def test_ingest_reads_hand_backs() -> None:
    def text(prs: list[str]) -> dict[str, object]:
        return {"type": "text", "text": json.dumps([{"pr": pr, "category": "quick"} for pr in prs])}

    def hand_back(message: str) -> dict[str, object]:
        return {"type": "tool_use", "id": "t", "name": "SubagentHandback", "input": {"message": message}}

    def ingest(*blocks: dict[str, object]) -> tuple[int, list[str], list[str]]:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            entries = [triage.PlanEntry(pr=f"o/r#{n}", dossier=f"d{n}", outcome="") for n in (1, 2)]
            plan = triage.Plan(
                url=PROJECT_URL,
                as_of=False,
                classify=entries,
                batches=[["d1"], ["d2"]],
                skipped=[],
                archive=[],
                refresh=[],
            )
            (root / "plan.json").write_text(json.dumps(plan))
            records = [{"type": "assistant", "message": {"content": [block]}} for block in blocks]
            (root / "t").write_text("\n".join(json.dumps(r) for r in records))
            out: list[str] = []
            with mock.patch("builtins.print", lambda *a: out.append(" ".join(map(str, a)))):
                code = triage.cmd_ingest(argparse.Namespace(dir=tmp, transcripts=[str(root / "t")]))
            prs = [str(json.loads(line)["pr"]) for line in (root / "verdicts.jsonl").read_text().splitlines()]
        return code, prs, out

    one = json.dumps([{"pr": "o/r#1", "category": "quick"}])
    assert ingest(hand_back(one))[:2] == (0, ["o/r#1"])
    assert ingest(text(["o/r#1"]))[:2] == (0, ["o/r#1"])
    assert ingest(text(["o/r#1", "o/r#2"]), hand_back(one))[:2] == (0, ["o/r#1"]), "the last array wins"
    assert ingest(hand_back(json.dumps([{"pr": "o/r#1", "category": "x"}, {"pr": "o/r#2"}])), text(["o/r#1"]))[:2] == (
        0,
        ["o/r#1"],
    ), "the last array wins"
    code, prs, out = ingest(hand_back("done, nothing to report"))
    assert (code, prs) == (1, [])
    assert any(line.startswith("FAILED") and "no JSON array" in line for line in out), out


def test_prune_refuses_while_cards_sit_on_old_options() -> None:
    status = FIELDS["Status"]
    fields = {
        **FIELDS,
        "Status": triage.Field(
            id=status["id"],
            databaseId=status["databaseId"],
            type=status["type"],
            options={**status["options"], "C · Quick win": "O_C · Quick win"},
        ),
    }
    fake = FakeGitHub({}, fields=fields)
    with mock.patch.object(triage, "graphql", fake.graphql), mock.patch("builtins.print"):
        project = triage.load_project("organization", "o", 1)
        fake.board_items = [("https://x/1", False, {"Status": "C · Quick win"})]
        assert triage.prune_options(project) == 1
        assert fake.mutations == 0
        fake.board_items = [("https://x/1", True, {"Status": "C · Quick win"})]
        assert triage.prune_options(project) == 0
        assert fake.mutations == 1


def test_setup_leaves_visibility_alone_when_private() -> None:
    base = FakeGitHub({})

    def fake(query: str, *, partial: bool = False, **variables: object) -> triage.Response:
        if "public: false" in query:
            msg = "Viewer not authorized to change project visibility"
            raise triage.GhError(msg)
        return base.graphql(query, partial=partial, **variables)

    args = argparse.Namespace(owner="o", org=True, number=8, team=None, prune=False)
    with (
        mock.patch.object(triage, "graphql", fake),
        mock.patch.object(triage, "gh", return_value="{}"),
        mock.patch("builtins.print"),
    ):
        assert triage.cmd_setup(args) == 0


def spec_view(name: str, **change: object) -> dict[str, object]:
    _, layout, filter_, visible, sort_field, direction = next(v for v in triage.VIEWS if v[0] == name)
    view = {
        "id": f"V_{name}",
        "name": name,
        "layout": f"{layout.upper()}_LAYOUT",
        "filter": filter_,
        "fields": {"nodes": [{"name": f} for f in visible]},
        "groupByFields": {"nodes": [{"name": triage.VIEW_GROUPS[name]}] if name in triage.VIEW_GROUPS else []},
        "sortByFields": {"nodes": [{"direction": direction.upper(), "field": {"name": sort_field}}]},
    }
    return view | change


def test_setup_recreates_drifted_views_and_lists_missing_workflows() -> None:
    fields = {
        **FIELDS,
        **{
            n: triage.Field(id=f"F_{n}", databaseId=90 + k, type="TEXT", options={})
            for k, n in enumerate(("Title", "Repository"))
        },
    }
    fake = FakeGitHub({}, fields=fields, readme='```toml\nrepos = ["o/r", "o/s"]\nmaintainer_team = "core"\n```\n')
    fake.views = [spec_view(name) for name, *_ in triage.VIEWS if name not in ("Stale", "Decide")]
    fake.views = [v for v in fake.views if v["name"] != "Quick wins"]
    fake.views += [
        spec_view("Quick wins", groupByFields={"nodes": []}),
        spec_view("Decide", filter="is:open"),
        {**spec_view("Board"), "id": "V_default", "name": "View 1"},
    ]
    fake.workflows = [
        {"name": "Item closed", "enabled": True},
        {"name": "Item reopened", "enabled": False},
        {"name": "Auto-add strawberry", "enabled": True},
    ]
    printed: list[str] = []
    bodies: dict[str, dict[str, object]] = {}

    def gh(*args: str, stdin: str | None = None, graphql_body: bool = False) -> str:
        body = json.loads(stdin or "{}")
        bodies[body.get("name", "")] = body
        return "{}"

    args = argparse.Namespace(owner="o", org=True, number=8, team=None, prune=False)
    with (
        mock.patch.object(triage, "graphql", fake.graphql),
        mock.patch.object(triage, "gh", gh),
        mock.patch("builtins.print", lambda *a: printed.append(" ".join(map(str, a)))),
    ):
        assert triage.cmd_setup(args) == 0
    posted = list(bodies)
    assert fake.deleted_views == ["V_default", "V_Quick wins", "V_Decide"], (fake.deleted_views, posted)
    assert posted == ["Quick wins", "Decide", "Stale"], (fake.deleted_views, posted)
    assert bodies["Quick wins"]["group_by"] == [fields["Follow-up"]["databaseId"]]
    assert "group_by" not in bodies["Decide"]
    todo = "\n".join(printed)
    assert "Item reopened: enable" in todo, todo
    assert "Item closed: enable" not in todo, todo
    assert "1 enabled for 2 repos" in todo, todo


def test_batches_keep_groups_together() -> None:
    singles = [[(f"p{n}", 10)] for n in range(10)]
    assert triage.batches(singles) == [[f"p{n}" for n in range(8)], ["p8", "p9"]]
    big = triage.BATCH_BYTES // 2 + 1
    assert triage.batches([[("a", big)], [("b", big)], [("c", 1)]]) == [["a"], ["b", "c"]]
    assert triage.batches([[(f"x{n}", 1)] for n in range(6)] + [[("g1", 1), ("g2", 1), ("g3", 1)]]) == [
        [f"x{n}" for n in range(6)],
        ["g1", "g2", "g3"],
    ]


def test_text_lines_are_short() -> None:
    lines = triage.text_lines("x" * 5000 + "\nshort", 100_000)
    assert lines[1] == "short"
    assert all(len(line) <= triage.LINE_CAP for line in lines)


def test_rubric_and_script_signals_match() -> None:
    rubric = triage.RUBRIC.read_text()
    section = rubric.split("## Signals", 1)[1].split("\n## ", 1)[0]
    listed = set(triage.re.findall(r"`([a-z]+(?:-[a-z]+)*)`", section))
    assert listed == set(triage.MECHANICAL_SIGNALS + triage.JUDGMENT_SIGNALS), listed ^ set(
        triage.MECHANICAL_SIGNALS + triage.JUDGMENT_SIGNALS
    )


failures = []
for name, test in list(globals().items()):
    if name.startswith("test_") and callable(test):
        try:
            test()
        except AssertionError as exc:
            failures.append(f"FAIL {name}: {exc!r}")
print("\n".join(failures) or "ok")
sys.exit(1 if failures else 0)
