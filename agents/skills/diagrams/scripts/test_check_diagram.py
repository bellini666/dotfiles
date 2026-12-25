"""Self-check for check_diagram.py: run with `python3 -I test_check_diagram.py`."""

import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).parent
CHECKER = HERE / "check_diagram.py"


def check(text: str | None = None, path: pathlib.Path | None = None) -> tuple[int, str]:
    args = [sys.executable, "-I", str(CHECKER)] + ([str(path)] if path else [])
    result = subprocess.run(args, input=text, capture_output=True, text=True, check=False)
    return result.returncode, result.stdout


for doc in (HERE.parent / "references" / "unicode.md", HERE.parent / "references" / "patterns.md"):
    assert check(path=doc)[0] == 0, doc

# name: (diagram, expected report kind)
BROKEN = {
    "line stops short of box": ("┌───┐     ┌───┐\n│ a │──   │ b │\n└───┘     └───┘", "DANGLING"),
    "right arrow stops short of box": ("┌───┐      ┌───┐\n│ a │──▶   │ b │\n└───┘      └───┘", "DANGLING"),
    "left arrow stops short of box": ("┌───┐      ┌───┐\n│ a │   ◀──│ b │\n└───┘      └───┘", "DANGLING"),
    "arrow starts away from box": ("┌───┐       ┌───┐\n│ a │   ───▶│ b │\n└───┘       └───┘", "DANGLING"),
    "down arrow stops short of box": ("┌───┐\n│ a │\n└─┬─┘\n  ▼\n\n┌───┐\n│ b │\n└───┘", "DANGLING"),
    "gap in border": ("┌── ──┐\n│  a  │\n└─────┘", "DANGLING"),
    "border crossed without junction": ("╔═══╗\n║ x ║\n╚═│═╝", "ERROR"),
    "shadow one column too far": ("╔═══╗\n║ a ║ ░\n╚═══╝░\n ░░░░░", "SHADOW"),
    "shadow row not shifted": ("╔═══╗\n║ a ║░\n╚═══╝░\n░░░░░", "SHADOW"),
    "shadow row too long": ("╔═══╗\n║ a ║░\n╚═══╝░\n ░░░░░░", "SHADOW"),
    "shadow beside top border": ("╔═══╗░\n║ a ║░\n╚═══╝░\n ░░░░░", "SHADOW"),
    "shadow row missing": ("╔═══╗\n║ a ║░\n╚═══╝░", "SHADOW"),
    "101 columns": ("┌" + "─" * 99 + "┐\n└" + "─" * 99 + "┘", "WIDTH"),
    "emoji with variation selector": ("┌─────┐\n│ ⚠\ufe0f  │\n└─────┘", "WIDTH"),
    "empty input": ("", "ERROR"),
    "ascii diagram": ("+---+\n| a  |\n+---+", "ERROR"),
}

VALID = {
    "arrow leaving the diagram": "┌───┐\n│ a │──▶\n└───┘",
    "100 columns": "┌" + "─" * 98 + "┐\n└" + "─" * 98 + "┘",
    "labelled right arrow": "┌───┐        ┌───┐\n│ a │──API──▶│ b │\n└───┘        └───┘",
    "left arrow": "┌───┐    ┌───┐\n│ a │◀───│ b │\n└───┘    └───┘",
    "arrow to text": "┌───┐\n│ a │──▶ stdout\n└───┘",
    "arrow down to text with a space above": "┌───┐\n│ a │\n└─┬─┘\n  ▼\nto me",
    "text label in border": "╔═ a b ═╗\n║       ║\n╚═══════╝",
    "arrow leaving through the shadow": ("╔═══╗    ┌───┐\n║ a ║───▶│ b │\n║   ║░   └───┘\n╚═╤═╝░\n ░│░░░\n  ▼\nstdout"),
    "arrowheads in legend": "┌───┐\n│ a │\n└───┘\n▶ sync   ▷ async",
}

for name, (diagram, kind) in BROKEN.items():
    code, out = check(diagram + "\n")
    assert code == 1, (name, out)
    assert any(line.startswith(kind) for line in out.splitlines()), (name, out)

for name, diagram in VALID.items():
    code, out = check(diagram + "\n")
    assert code == 0, (name, out)

assert check("┏━━━━━┓\n┃ abc ┃\n┗━━┯━━┛\n   │\n   ▼\n")[0] == 0

code, out = check("text\n```\n┌──┐\n│\n")
assert code == 1, out
assert "never closed" in out, out

print("ok")
