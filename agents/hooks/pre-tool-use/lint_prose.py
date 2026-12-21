"""Deny edits whose comments, and git/gh/glab messages whose bodies, contain AI-writing tells.

PreToolUse hook for Edit, Write, MultiEdit, Bash and apply_patch. Rules live in lib/prose_lint.py.
Set PROSE_LINT=off to skip for a session.
"""

import os
import re
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from hooks import HookInput, log, run
from prose_lint import Finding, format_findings, lint
from shell import commands, git

PROSE_FILES = re.compile(r"\.(md|mdx|rst|txt|adoc)$", re.IGNORECASE)
# These files list the banned words on purpose.
# Plans, scratchpads and memory are working notes, never posted.
SKIP_PATHS = re.compile(
    r"/(AGENTS|CLAUDE)\.md$|/humanizer/|(?:lint_prose|prose_lint)\.py$|/\.claude/(?:plans|memory)/|/claude-\d+/.*/scratchpad/"
    r"|/\.claude/projects/[^/]+/memory/"
)
# core:create-mr posts through the API because core's safety hook denies `glab mr create`.
MR_API_WRITE = re.compile(
    r"glab\s+api\b(?=[^\n]*\b(?:POST|PUT)\b|[^\n]*\s(?:-f|-F|--field|--raw-field)[\s=])(?=[^\n]*merge_requests)",
    re.IGNORECASE,
)
MR_API_BODY = re.compile(r"merge_requests(?:/\d+)?[\"']?(?:\s|$)")
MR_API_CREATE = re.compile(r"merge_requests[\"']?(?:\s|$)")
MR_API_PUT = re.compile(r"\bPUT\b", re.IGNORECASE)
MR_API_FIELD = re.compile(r"(?:title|description)=")
# Only text posted to others (PR/MR bodies, changelogs) gets the old-behavior and what-was-not-done rules.
CHANGELOG = re.compile(r"(?:^|/)CHANGELOG[^/]*$", re.IGNORECASE)
PR_TEMPLATE_FILES = ("pull_request_template.md", "PULL_REQUEST_TEMPLATE.md")
HEADING = re.compile(r"^#{1,6}\s+\S")
TEST_EVIDENCE = re.compile(
    r"\b(test plan|tests? pass(?:ed|es|ing)? locally|ruff (?:is )?clean|mypy (?:is )?clean)\b",
    re.IGNORECASE | re.ASCII,
)
COMMIT_SEGMENT = re.compile(r"\bgit\s+commit\b(?:[^&;|\"']|\"(?:[^\"\\]|\\.)*\"|'[^']*')*")
OPT_OUT = re.compile(r"(?:^|[;&|\n]\s*)PROSE_LINT=off\s+(?:git\s+commit|gh\s|glab\s)")
FOOTER = re.compile(
    r"Co-Authored-By: 🤖 [^\n]+ \[(?:Claude Code|Codex)\]\(https://(?:claude\.com/claude-code|openai\.com/codex/?)\),"
    r" reviewed by the author"
)
FOOTER_TEMPLATE = (
    "Co-Authored-By: 🤖 <model name> [Claude Code](https://claude.com/claude-code), reviewed by the author"
    " (in Codex: [Codex](https://openai.com/codex/))"
)
LINE_CONTINUATION = re.compile(r"\\\r?\n\s*")
HOME_PREFIX = re.compile(r"^~(?=/|$)")
QUOTE_EDGES = re.compile(r"^[\"']|[\"']$")

HEREDOC_BODY = re.compile(r"<<-?\s*['\"]?(\w+)['\"]?\n([\s\S]*?)\n\s*\1\b")
MESSAGE_FLAG = re.compile(
    r"(?:^|\s)(?:-m|--message|-b|--body|-t|--title|-d|--description)(?:=|\s+)(?:\"((?:[^\"\\]|\\.)*)\"|'([^']*)')"
)
FILE_FLAG = re.compile(r"(?:^|\s)(?:-F|--body-file|--description-file|--file)(?:=|\s+)(\S+)")
API_FIELD = re.compile(
    r"(?:-f|--field|--raw-field)[\s=]+(?:\"(?:title|description)=((?!\$\()(?:[^\"\\]|\\.)*)\"|'(?:title|description)=([^']*)')"
)
BODY_FROM_FILE = re.compile(r"(?:title|description|body)(?:=@|(?:=|\s+)[\"']?\$\(cat\s+[\"']?)([^\"')\s]+)")
VARIABLE = re.compile(r"^\$\{?(\w+)\}?$")
PRINTF_TO_FILE = re.compile(r"printf\s+'%s'\s+\"((?:[^\"\\]|\\.)*)\"\s*>")
PATCH_HEADER = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$")
PATCH_MOVE = "*** Move to: "
PR_CREATE = {("gh", "pr", "create"), ("glab", "mr", "create")}
PR_EDIT = {("gh", "pr", "edit"), ("glab", "mr", "update")}
NOTE = {("gh", kind, verb) for kind in ("pr", "issue") for verb in ("create", "edit", "comment", "review")} | {
    ("glab", kind, verb) for kind in ("mr", "issue") for verb in ("create", "update", "note", "comment")
}


def resolve(base: str, path: str) -> str:
    return os.path.normpath(Path(base).absolute() / path)


def read(path: str | Path) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        return None


def message_text(cmd: str, cwd: str) -> str:
    parts = [m[2] for m in HEREDOC_BODY.finditer(cmd)]
    parts += [m[1] if m[1] is not None else m[2] for m in MESSAGE_FLAG.finditer(cmd)]
    parts += [read(resolve(cwd, QUOTE_EDGES.sub("", m[1]))) for m in FILE_FLAG.finditer(cmd)]
    parts += [m[1] if m[1] is not None else m[2] for m in API_FIELD.finditer(cmd)]
    for m in BODY_FROM_FILE.finditer(cmd):
        variable = VARIABLE.match(m[1])
        if variable is None:
            parts.append(read(resolve(cwd, m[1])))
            continue
        assigned = re.search(rf"(?:^|[\s;&]){variable[1]}=[\"']?([^\"'\s;&$]+)", cmd)
        if assigned:
            parts.append(read(resolve(cwd, assigned[1])))
    parts += [m[1] for m in PRINTF_TO_FILE.finditer(cmd)]
    return "\n".join(p for p in parts if p is not None)


def heading_text(line: str) -> str:
    return line.lstrip("#").strip().lower()


def markdown_in(directory: Path) -> list[Path]:
    try:
        return [f for f in directory.iterdir() if f.name.endswith(".md")]
    except OSError:
        return []


def test_evidence(body: str, cwd: str) -> str | None:
    """Return the first test-evidence phrase, allowing a Test plan heading that the repo's PR template asks for."""
    headings = None
    for line in body.split("\n"):
        for m in TEST_EVIDENCE.finditer(line):
            if m[0].lower() == "test plan" and HEADING.match(line):
                if headings is None:
                    try:
                        top = Path(
                            subprocess.run(
                                ["git", "rev-parse", "--show-toplevel"],
                                cwd=cwd,
                                capture_output=True,
                                text=True,
                                check=True,
                            ).stdout.strip()
                        )
                    except (OSError, subprocess.CalledProcessError):
                        return m[0]

                    files = []
                    for directory in (top / ".github", top / "docs", top):
                        files += [directory / name for name in PR_TEMPLATE_FILES]
                        files += markdown_in(directory / "PULL_REQUEST_TEMPLATE")
                    files += markdown_in(top / ".gitlab" / "merge_request_templates")
                    rows = "\n".join(read(file) or "" for file in files).split("\n")
                    headings = {heading_text(row) for row in rows if HEADING.match(row)}
                if heading_text(line) in headings:
                    continue
            return m[0]
    return None


def check_bash(command: str, cwd: str) -> list[Finding]:
    cmd = LINE_CONTINUATION.sub(" ", command)
    cmds = commands(cmd)

    heads = {tuple(c.words[:3]) for c in cmds}
    commit = any(c.words[0] == "git" and git(c.words)[0] == "commit" for c in cmds)
    pr_create = bool(heads & PR_CREATE)
    pr_body = pr_create or bool(heads & PR_EDIT)
    note = bool(heads & NOTE)
    api_calls = (" ".join(c.words) for c in cmds if c.words[:2] == ["glab", "api"])
    api = next((c for c in api_calls if MR_API_WRITE.search(c)), "")
    if OPT_OUT.search(cmd) or not (commit or pr_body or note or api):
        return []

    directory = cwd
    for c in cmds:
        match c.words:
            case ["cd", target, *_] if target:
                directory = resolve(directory, HOME_PREFIX.sub(os.environ.get("HOME", ""), target))
            case _:
                pass
    message = message_text(cmd, directory)
    pr_text = message_text(COMMIT_SEGMENT.sub("", cmd), directory)
    posted = pr_body or bool(api and MR_API_BODY.search(api))

    findings = lint(message, "commit")
    if posted:
        findings += lint(pr_text, "prose")
    api_create = bool(api and MR_API_CREATE.search(api) and not MR_API_PUT.search(api))
    if (pr_create or api_create) and pr_text and not FOOTER.search(pr_text):
        findings.append(Finding(0, "pr-footer", f"body must end with a blank line, then: {FOOTER_TEMPLATE}"))
    evidence = test_evidence(pr_text, directory) if posted else None
    if evidence is not None:
        findings.append(Finding(0, "test-evidence", evidence))
    if api and not message and MR_API_FIELD.search(api):
        findings.append(
            Finding(0, "unreadable-body", "write the body in a heredoc in this command so it can be checked")
        )

    unique: dict[tuple[str, str], Finding] = {}
    for f in findings:
        unique.setdefault((f.rule, f.match), f)
    return list(unique.values())


def check(data: HookInput) -> list[Finding]:
    tool_name = data.get("tool_name", "")
    arguments = data.get("tool_input", {})
    cwd = data.get("cwd") or "."
    if tool_name == "Bash":
        return check_bash(arguments.get("command", ""), cwd)

    edits: list[tuple[str, list[str]]] = []
    if tool_name == "apply_patch":
        for line in arguments.get("command", "").split("\n"):
            header = PATCH_HEADER.match(line)
            if header:
                edits.append((header[1].strip(), []))
            elif line.startswith(PATCH_MOVE) and edits:
                edits[-1] = (line.removeprefix(PATCH_MOVE).strip(), edits[-1][1])
            elif line.startswith("+") and edits:
                edits[-1][1].append(line[1:])
    else:
        nested = [e.get("new_string", "") for e in arguments.get("edits", [])]
        texts = [arguments.get("new_string", ""), arguments.get("content", ""), *nested]
        edits.append((arguments.get("file_path", ""), [t for t in texts if t]))

    findings: list[Finding] = []
    for file, texts in edits:
        if SKIP_PATHS.search(resolve(cwd, file)):
            continue
        mode = ("prose" if CHANGELOG.search(file) else "doc") if PROSE_FILES.search(file) else "comment"
        findings += lint("\n".join(texts), mode)
    return findings


def handle(data: HookInput) -> str | None:
    if os.environ.get("PROSE_LINT") == "off":
        return None
    findings = check(data)
    if not findings:
        return None

    log(
        level="BLOCKED",
        id="prose-lint",
        tool=data.get("tool_name"),
        file=data.get("tool_input", {}).get("file_path"),
        findings=[asdict(f) for f in findings],
        session_id=data.get("session_id"),
        cwd=data.get("cwd"),
    )
    return (
        "prose lint rejected this text. Rewrite the flagged parts (describe current state, plain words, no em dashes)"
        " and retry. Only if the user asked to skip this check, prefix the command with PROSE_LINT=off.\n"
        + format_findings(findings[:8])
    )


if __name__ == "__main__":
    run(handle, id="prose-lint")
