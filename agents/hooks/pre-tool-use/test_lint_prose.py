"""Self-check for lint_prose.py: run with `python3 -I test_lint_prose.py`."""

import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
from testing import Case, run_cases

FOOTER = "Co-Authored-By: 🤖 Claude [Claude Code](https://claude.com/claude-code), reviewed by the author"
CODEX_FOOTER = "Co-Authored-By: 🤖 GPT-6 Astra [Codex](https://openai.com/codex/), reviewed by the author"
TMP = tempfile.gettempdir()


def post_mr(body: str, method: str = "POST", endpoint: str = "merge_requests") -> str:
    return (
        f"T=$(mktemp)\ncat > \"$T\" << 'ENDDESC'\n{body}\nENDDESC\n"
        f'glab api --method {method} "projects/:fullpath/{endpoint}" -f "description=$(cat "$T")"'
    )


def gh_body(body: str) -> str:
    return f"gh pr create --title 'Fix' --body '{body}\n\n{FOOTER}'"


def repo_with(files: dict[str, str]) -> str:
    directory = Path(tempfile.mkdtemp(prefix="lint-prose-repo-"))
    subprocess.run(["git", "init", "-q", directory], check=True)
    for name, body in files.items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    return str(directory)


draft = Path(tempfile.mkdtemp(prefix="lint-prose-")) / "draft.md"
draft.write_text("Leverage the API.", encoding="utf-8")
ready = draft.with_name("ready.md")
ready.write_text(f"Handle empty input.\n\n{FOOTER}", encoding="utf-8")

gh_template_repo = repo_with({".github/pull_request_template.md": "## Summary\n\n## Test plan\n"})
dir_template_repo = repo_with({".github/PULL_REQUEST_TEMPLATE/feature.md": "### Test plan\n"})
glab_template_repo = repo_with({".gitlab/merge_request_templates/Default.md": "## Test plan\n"})
no_template_heading_repo = repo_with({".github/pull_request_template.md": "## Summary\n"})
bare_repo = repo_with({})

COMMANDS = [
    *(
        (command, False)
        for footer in (FOOTER, CODEX_FOOTER)
        for command in (
            f"gh pr create --title 'Fix parsing' --body 'Handle empty input.\n\n{footer}'",
            f"gh pr create --body 'Handle empty input.\n\n{footer}' --title 'Fix parsing'",
        )
    ),
    ("gh pr create --title 'Fix parsing' --body 'Handle empty input.'", True),
    ('glab api \\\n  --method POST "projects/:fullpath/merge_requests" -f "description=Leverage the API."', True),
    ('glab api "projects/:fullpath/merge_requests" -f "description=Leverage the API."', True),
    ('glab api -X post "projects/:fullpath/merge_requests" -f "description=Leverage the API."', True),
    (f'glab api "projects/:fullpath/merge_requests" -f "description=Handle empty input.\n\n{FOOTER}"', False),
    (f'D={draft}; glab api --method POST "projects/:fullpath/merge_requests" -f "description=$(cat "$D")"', True),
    (f'glab api --method POST "projects/:fullpath/merge_requests" -F description=@{draft}', True),
    (f'glab mr create --title "Fix" --description "$(cat {ready})" --yes', False),
    (f'gh pr create --title "Fix" --body="$(cat {ready})"', False),
    (f'glab mr update 1 --description "$(cat {draft})"', True),
    (f'gh pr edit 1 --body "$(cat {draft})"', True),
    (
        (
            "gh pr create --title 'ci: run all tests on merge'"
            f" --body 'Retry until tests pass on flaky runners.\n\n{FOOTER}'"
        ),
        False,
    ),
    ("PROSE_LINT=off true; gh pr create --title 'Fix' --body 'Handle empty input.'", True),
    ('glab api --method POST "projects/:fullpath/merge_requests" -f "description=$(cat "$D")"', True),
    ('glab api --method PUT "projects/:fullpath/merge_requests/5" -f "state_event=close"', False),
    ('printf \'%s\' "Leverage the API" > "$TT"\n' + post_mr(f"Handle empty input.\n\n{FOOTER}"), True),
    (f"git commit -m \"Fix parsing.\n\n{FOOTER}\" && gh pr create --title 'Fix' --body 'Handle empty input.'", True),
    (f"git commit -m \"Fix parsing.\" && gh pr create --title 'Fix' --body 'Handle empty input.\n\n{FOOTER}'", False),
    (post_mr(f"Leverage the API.\n\n{FOOTER}"), True),
    (post_mr("Handle empty input."), True),
    (post_mr(f"Handle empty input.\n\n{FOOTER}"), False),
    (post_mr("Leverage the API.", "PUT", "merge_requests/5"), True),
    (post_mr("Handle empty input.", "PUT", "merge_requests/5"), False),
    (post_mr(f"Test plan: run it.\n\n{FOOTER}"), True),
    ('glab api "projects/:fullpath/merge_requests?state=opened"', False),
    (f"gh pr create --title 'Fix' --body 'Handle empty input.\n\nTests pass locally.\n\n{FOOTER}'", True),
    ("gh pr comment 1 --body 'Tests pass locally.'", False),
    ("PROSE_LINT=off gh pr create --title 'Fix' --body 'Handle empty input.'", False),
    ("cat <<'EOF'\ngh pr create --title 'Fix' --body 'Handle empty input.'\nEOF", False),
    ("cat <<'EOF' > notes.txt\ngit commit -m 'Leverage the API'\nEOF", False),
    ("echo \"gh pr create --title 'Fix' --body 'Handle empty input.'\"", False),
    ("rg \"gh pr create --body 'Leverage it'\" docs/ && ls", False),
    ("gh pr comment 1 --body 'it no longer returns None'", False),
    ("gh pr comment 1 --body 'Previously it returned None.'", False),
    ("gh issue create --title 'Bug' --body 'This used to return None.'", False),
    ("glab mr note 1 --message 'Previously it returned None.'", False),
    ("gh pr comment 1 --body 'Leverage the API.'", True),
    (f"gh pr create --title 'Fix' --body 'Previously it returned None.\n\n{FOOTER}'", True),
    (f"gh pr edit 1 --body 'Previously it returned None.\n\n{FOOTER}'", True),
    (f"gh pr create --title 'Fix' --body 'It no longer returns None.\n\n{FOOTER}'", False),
    ("cd repo && gh pr create --title 'Fix' --body 'Handle empty input.'", True),
    ("git -C repo commit -m 'Leverage the API'", True),
    ("git commit -m 'Previously it returned None.'", False),
    ("git commit -m 'Retries hide outages. Let that sink in.'", True),
    ("git commit -m 'The part that matters is the lockfile.'", True),
]

TEMPLATE_COMMANDS = [
    (gh_body("## Summary\nFix it.\n\n## Test plan\n- run the suite"), False, gh_template_repo),
    (gh_body("## Test plan\n- run the suite"), False, str(Path(gh_template_repo) / ".github")),
    (gh_body("### Test plan\n- run the suite"), False, dir_template_repo),
    (
        f"glab mr create --title 'Fix' --description '## Test plan\n- run the suite\n\n{FOOTER}'",
        False,
        glab_template_repo,
    ),
    (gh_body("## Test plan\n- run the suite"), True, no_template_heading_repo),
    (gh_body("## Test plan\n- run the suite"), True, bare_repo),
    (gh_body("## Test plan\n- run the suite"), True, TMP),
    (f"cd {gh_template_repo} && " + gh_body("## Test plan\n- run the suite"), False, TMP),
    (gh_body("## Summary\nSee the test plan below."), True, gh_template_repo),
    (gh_body("## Test plan\nTests pass locally."), True, gh_template_repo),
]

WRITES = [
    ("README.md", "Leverage the robust API.", True),
    ("README.md", "Run the tests.", False),
    ("README.md", "Values are preserved across restarts.", False),
    ("docs/api.md", "The response shape is the same for v1 and v2 clients.", False),
    ("docs/api.md", "`foo` no longer raises on None.", False),
    ("docs/api.md", "Previously this crashed on None.", False),
    ("docs/api.md", "The config is untouched and we did not change it.", False),
    ("docs/api.md", "Leverage the API.", True),
    ("docs/api.md", "Use the API — it works.", True),
    ("docs/api.md", "Great question, use the API.", True),
    ("docs/api.md", "Use “the” API.", True),
    ("CHANGELOG.md", "Previously this crashed on None.", True),
    ("CHANGELOG.md", "No behavior changes.", True),
    ("CHANGELOG.md", "Fix crash on None.", False),
    ("app.py", "# no longer raises on None", False),
    ("app.py", "x = 1  # previously 2\n", True),
    ("app.py", 'def f():\n    """Parse the date.\n\n    Previously raised on None.\n    """\n', True),
    ("app.js", "#!/usr/bin/env node\nconst previously = 1;\n", False),
    ("app.py", "# this value is used to fetch the token\n", False),
    ("app.py", "# insertion order is preserved by dict\n", False),
    ("README.md", "The config is unchanged.", False),
    *(
        ("CHANGELOG.md", text, True)
        for text in [
            "This fixes the bug — for good.",
            "This quietly fixes the bug.",
            "Great question!",
            "- Retry logic is untouched",
            "It's not just a fix, it's a redesign.",
            "This does not mean X. It means Y.",
            "That doesn't mean it failed. It means it retried.",
            "That distinction matters!\u00a0Next.",
            "That distinction matters.",
            "That's the real win.",
            "That is the real win.",
            "Let that sink in.",
            "Read that again.",
            "The hard part is invalidation.",
            "Anything unconfirmed is flagged rather than guessed.",
            "This section is organized by owner.",
        ]
    ),
    *(
        ("CHANGELOG.md", text, False)
        for text in [
            "Bumped dependencies.\n\n- celery 5.5.1 -> 5.5.2",
            "GitLab support is out of scope; see #88.",
            "Keyed by `(model, pk)` rather than by instance.",
            "This does not mean the same thing in Postgres as it means in MySQL.",
            "The worker must read that again from disk.",
            "That distinction matters for pg_dump.",
            "Let that sink in the background.",
            "Do you want me to take this over, or will you push the fix?",
            "The bot replied 'Would you like me to retry?' instead of retrying.",
            "The new part is uploaded before the manifest.",
            "The hard part of the disk failed.",
            "The queue is organized by priority.",
            "Values are preserved across restarts.",
            "The response shape is the same for v1 and v2 clients.",
            "`foo` no longer raises on None.",
            "The config is unchanged.",
        ]
    ),
    *(
        (path, "Leverage the robust API.", blocked)
        for path, blocked in [
            ("/Users/me/.claude/plans/a.md", False),
            ("/Users/me/dev/sc/.claude/plans/a.md", False),
            ("/private/tmp/claude-501/project/session/scratchpad/a.md", False),
            ("/Users/me/.claude/projects/project/memory/a.md", False),
            ("/Users/me/dev/sc/.claude/memory/a.md", False),
            ("/repo/docs/plans/a.md", True),
            ("/repo/README.md", True),
        ]
    ),
]

PATCHES = [
    *(
        (f"*** Begin Patch\n*** Add File: {file}\n+{content}\n*** End Patch", blocked)
        for file, content, blocked in [
            ("README.md", "Leverage the robust API.", True),
            ("app.py", "# now uses the API.", True),
            ("app.py", 'message = "Leverage the robust API."', False),
            ("README.md", "Run the tests.", False),
            ("/project/AGENTS.md", "Leverage the robust API.", False),
            ("/project/skills/humanizer/SKILL.md", "Leverage the robust API.", False),
            ("/project/hooks/lib/prose_lint.py", "# Previously this crashed.", False),
        ]
    ),
    (
        "*** Begin Patch\n*** Update File: README.md\n@@\n-Leverage the robust API.\n+Call the API.\n*** End Patch",
        False,
    ),
    (
        (
            "*** Begin Patch\n*** Add File: app.py\n+value = 1\n"
            "*** Add File: README.md\n+Leverage the robust API.\n*** End Patch"
        ),
        True,
    ),
    (
        (
            "*** Begin Patch\n*** Update File: notes.txt\n*** Move to: README.md\n"
            "@@\n+Leverage the robust API.\n*** End Patch"
        ),
        True,
    ),
]

run_cases(
    "lint_prose",
    [
        Case("Edit", {"file_path": "app.py", "new_string": "# now uses the API."}, blocked=True),
        Case(
            "MultiEdit", {"file_path": "README.md", "edits": [{"new_string": "Leverage the robust API."}]}, blocked=True
        ),
        *(Case("Bash", {"command": command}, blocked) for command, blocked in COMMANDS),
        *(Case("Bash", {"command": command}, blocked, cwd) for command, blocked, cwd in TEMPLATE_COMMANDS),
        *(Case("Write", {"file_path": path, "content": content}, blocked) for path, content, blocked in WRITES),
        *(Case("apply_patch", {"command": patch}, blocked) for patch, blocked in PATCHES),
    ],
)
