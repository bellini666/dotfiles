"""Self-check for prose_lint.py: run with `python3 -I test_prose_lint.py`."""

import sys
from pathlib import Path

sys.dont_write_bytecode = True  # a __pycache__ inside the skill gets synced to agents and fails skillshare audit
sys.path.insert(0, str(Path(__file__).resolve().parent))
from prose_lint import lint  # noqa: E402


def ids(text: str, mode: str) -> list[str]:
    return [f.rule for f in lint(text, mode)]


CASES = [
    ("# now uses the new client\nx = 1\n", "comment", ["old-behavior"]),
    ("x = 1  # previously 2\n", "comment", ["old-behavior"]),
    ('def f():\n    """Parse the date.\n\n    Previously raised on None.\n    """\n', "comment", ["old-behavior"]),
    ("#!/usr/bin/env node\nconst previously = 1;\n", "comment", []),
    ("# this value is used to fetch the token\n", "comment", []),
    ("# insertion order is preserved by dict\n", "comment", []),
    (
        "This quietly fixes the bug — no behavior changes.\n",
        "prose",
        ["em-dash", "what-was-not-done", "fancy-register"],
    ),
    ("It's not just a fix, it's a redesign. Great question!\n", "prose", ["not-x-but-y", "chatbot"]),
    ("Previously this crashed on None input.\n", "commit", []),
    ("Leverage the robust API.\n", "commit", ["fancy-register", "fancy-register"]),
    ("Bumped dependencies.\n\n- celery 5.5.1 -> 5.5.2\n", "prose", []),
    ("GitLab support is out of scope; see #88.\n", "prose", []),
    ("- Retry logic is untouched\n", "prose", ["what-was-not-done"]),
    ("This does not mean X. It means Y.\n", "prose", ["not-x-but-y"]),
    ("Keyed by `(model, pk)` rather than by instance.\n", "prose", []),
    ("That doesn't mean it failed. It means it retried.\n", "prose", ["not-x-but-y"]),
    ("This does not mean the same thing in Postgres as it means in MySQL.\n", "prose", []),
    ("Retries hide outages. Let that sink in.\n", "commit", ["closer"]),
    ("That distinction matters!\u00a0Next.\n", "prose", ["closer"]),
    *(
        (f"{closer}\n", "prose", ["closer"])
        for closer in [
            "That distinction matters.",
            "That's the real win.",
            "That is the real win.",
            "Let that sink in.",
            "Read that again.",
        ]
    ),
    *(
        (f"{text}\n", "prose", [])
        for text in [
            "The worker must read that again from disk.",
            "That distinction matters for pg_dump.",
            "Let that sink in the background.",
        ]
    ),
    ("Do you want me to take this over, or will you push the fix?\n", "prose", []),
    ("The bot replied 'Would you like me to retry?' instead of retrying.\n", "prose", []),
    ("The hard part is invalidation.\n", "prose", ["staged-part"]),
    ("The part that matters is the lockfile.\n", "commit", ["staged-part"]),
    ("The new part is uploaded before the manifest.\n", "prose", []),
    ("The hard part of the disk failed.\n", "prose", []),
    ("Anything unconfirmed is flagged rather than guessed.\n", "prose", ["about-the-document"]),
    ("This section is organized by owner.\n", "prose", ["about-the-document"]),
    ("The queue is organized by priority.\n", "prose", []),
    *(
        (f"{text}\n", mode, [])
        for mode in ("prose", "doc")
        for text in [
            "Values are preserved across restarts.",
            "The response shape is the same for v1 and v2 clients.",
            "`foo` no longer raises on None.",
            "The config is unchanged.",
        ]
    ),
    ("# no longer raises on None\n", "comment", []),
    ("Previously this crashed. The config is untouched.\n", "doc", []),
    ("Previously this crashed. The config is untouched.\n", "prose", ["old-behavior", "what-was-not-done"]),
    (
        "Use it — “now”. Great question! Leverage it.\n",
        "doc",
        ["em-dash", "curly-quotes", "curly-quotes", "fancy-register", "chatbot"],
    ),
]

failures = [(text, mode, expected, ids(text, mode)) for text, mode, expected in CASES if ids(text, mode) != expected]
for text, mode, expected, actual in failures:
    sys.stderr.write(f"{mode} {text!r}: expected {expected}, got {actual}\n")
sys.stdout.write(f"{len(CASES) - len(failures)}/{len(CASES)} prose_lint cases passed\n")
sys.exit(1 if failures else 0)
