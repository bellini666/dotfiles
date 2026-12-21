"""Check a Unicode box-drawing diagram for alignment problems.

Copied from the `text-diagrams` skill (original author unknown).

Usage:
    python check_diagram.py diagram.txt
    cat diagram.txt | python check_diagram.py

If the input contains ``` fences, each fenced block is checked separately.

What it reports:
  ERROR    a line char points into a neighbour that doesn't connect back
           (e.g. a ┐ with a ─ directly below it, or "─┃" side by side)
  DANGLING a line, corner or arrowhead opens onto a space or text. This is how
           a border shifted by one column, a gap in a border, or an arrow that
           stops short of its box shows up. Labels set into a horizontal line
           are fine, and so is an arrow pointing at a text label. A vertical
           leader line running into a label is reported but may be deliberate.
  SHADOW   the ░ shadow of a double-bordered box is misplaced or incomplete.
  WIDTH    a character that isn't one column wide (CJK, most emoji, combining
           marks, tabs), or a diagram line over 100 columns.

Input without any box-drawing character is an ERROR: nothing was checked.

Exit code is 0 when nothing is found, 1 otherwise.
"""

import pathlib
import sys
import unicodedata

Issue = tuple[str, int, int, str]

U, D, L, R = 1, 2, 4, 8

ARMS: dict[str, int] = {}


def _add(chars: str, arms: int) -> None:
    for ch in chars:
        ARMS[ch] = arms


# light, heavy, double, rounded (weight is ignored when matching)
_add("─━═", L | R)
_add("│┃║", U | D)
_add("┌┏╔╭╒╓", R | D)
_add("┐┓╗╮╕╖", L | D)
_add("└┗╚╰╘╙", U | R)
_add("┘┛╝╯╛╜", U | L)
_add("├┣╠╞╟┝┠", U | D | R)
_add("┤┫╣╡╢┥┨", U | D | L)
_add("┬┳╦╤╥┯┰", L | R | D)
_add("┴┻╩╧╨┷┸", L | R | U)
_add("┼╋╬╪╫┿╂", U | D | L | R)
_add("╴╸", L)
_add("╶╺", R)
_add("╵╹", U)
_add("╷╻", D)
# arrowheads: they receive a line from one side and end it
_add("▼▽↓", U)
_add("▲△↑", D)
_add("▶▷►→", L)
_add("◀◁◄←", R)

# Dashed / dotted lines (┄┅┈┉╌╍ ┆┇┊┋╎╏) are decorative separators that may
# start, end and cross solid lines anywhere, so they are treated like text
# and never checked.

OPPOSITE = {U: D, D: U, L: R, R: L}
STEP = {U: (-1, 0), D: (1, 0), L: (0, -1), R: (0, 1)}
NAME = {U: "up", D: "down", L: "left", R: "right"}

HORIZONTAL = "─━═"
VERTICAL = "│┃║"
ARROWHEADS = "▼▽↓▲△↑▶▷►→◀◁◄←"
MAX_WIDTH = 100


def char_at(grid: list[str], r: int, c: int) -> str:
    if 0 <= r < len(grid) and 0 <= c < len(grid[r]):
        return grid[r][c]
    return " "


def is_label(ch: str) -> bool:
    return ch != " " and ch not in ARMS


def check_connections(grid: list[str], r: int, c: int) -> list[Issue]:
    ch = grid[r][c]
    issues: list[Issue] = []

    # An axis or separator that is alone on its row has no box to reach.
    alone = all(other in HORIZONTAL or ARMS.get(other) in (L, R) for other in grid[r].strip())

    for arm in (U, D, L, R):
        if not ARMS[ch] & arm:
            continue

        dr, dc = STEP[arm]
        nb = char_at(grid, r + dr, c + dc)
        beyond = char_at(grid, r + 2 * dr, c + 2 * dc)
        if ARMS.get(nb, 0) & OPPOSITE[arm]:
            continue

        # "║───▶" and "◀───║" touch a plain border; "═│═" runs through one.
        if arm in (L, R) and nb in VERTICAL and not ARMS.get(beyond, 0) & OPPOSITE[arm]:
            continue

        # "────▶┤" ends an arrow on the trunk of a fan-out.
        if arm in (L, R) and nb in ARROWHEADS and ARMS[nb] == arm:
            continue

        if nb in ARMS:
            issues.append(("ERROR", r, c, f"{ch!r} connects {NAME[arm]} but neighbour {nb!r} doesn't connect back"))
            continue

        if arm in (L, R):
            if is_label(nb) or (nb == " " and is_label(beyond)) or alone:
                continue
            # Legends show bare arrowheads, and an arrow may come in from outside the diagram.
            if ch in ARROWHEADS or (arm == L and ch in HORIZONTAL and not grid[r][:c].strip()):
                continue

        issues.append(("DANGLING", r, c, f"{ch!r} opens {NAME[arm]} onto {nb!r}"))

    if ch in ARROWHEADS and not alone:
        arm = OPPOSITE[ARMS[ch]]
        dr, dc = STEP[arm]
        target = char_at(grid, r + dr, c + dc)
        if arm in (L, R):
            points_at_label = is_label(char_at(grid, r, c + 2 * dc))
        else:
            # The column may fall on a space between two words of the label.
            points_at_label = all(is_label(char_at(grid, r + dr, c + side)) for side in (-1, 1))
        # Nothing further that way in the whole diagram: the arrow leaves it on purpose.
        leaves_diagram = {
            U: not any(line.strip() for line in grid[:r]),
            D: not any(line.strip() for line in grid[r + 1 :]),
            L: not any(line[:c].strip() for line in grid),
            R: not any(line[c + 1 :].strip() for line in grid),
        }[arm]
        if target == " " and not points_at_label and not leaves_diagram:
            issues.append(("DANGLING", r, c, f"{ch!r} points {NAME[arm]} at nothing"))

    return issues


def check_shadow(grid: list[str], top: int, left: int) -> list[Issue]:
    """Check the shadow of the double-bordered box whose top-left corner is given."""
    right = grid[top].find("╗", left)
    bottom = next((r for r in range(top + 1, len(grid)) if char_at(grid, r, left) == "╚"), None)
    if right < 0 or bottom is None or char_at(grid, bottom, right) != "╝":
        return []

    under = "".join(char_at(grid, bottom + 1, c) for c in range(left, right + 3))
    beside = [char_at(grid, r, c) for r in range(top, bottom + 1) for c in (right + 1, right + 2)]
    if "░" not in beside and "░░" not in under:
        return []

    issues: list[Issue] = []
    # An arrow or its label may replace a shadow cell, so only blanks are missing cells.
    cells = [(r, right + 1) for r in range(top + 1, bottom + 1)]
    cells += [(bottom + 1, c) for c in range(left + 1, right + 2)]
    issues += [("SHADOW", r, c, "missing ░") for r, c in cells if char_at(grid, r, c) == " "]

    outside = [(top, right + 1), (bottom + 1, left), (bottom + 1, right + 2)]
    issues += [("SHADOW", r, c, "░ outside the shadow") for r, c in outside if char_at(grid, r, c) == "░"]
    return issues


def check_block(lines: list[str], offset: int = 0) -> list[Issue]:
    issues: list[Issue] = []
    grid = [line.rstrip() for line in lines]
    is_diagram = any(ch in ARMS for line in grid for ch in line)

    for r, line in enumerate(grid):
        if is_diagram and len(line) > MAX_WIDTH:
            issues.append(("WIDTH", r, MAX_WIDTH, f"line is {len(line)} columns; the limit is {MAX_WIDTH}"))

        for c, ch in enumerate(line):
            if ch == "\t":
                issues.append(("WIDTH", r, c, "tab character; use spaces"))
            elif unicodedata.east_asian_width(ch) in ("W", "F"):
                issues.append(("WIDTH", r, c, f"double-width character {ch!r}"))
            elif unicodedata.category(ch) in ("Mn", "Me", "Cf"):
                issues.append(("WIDTH", r, c, f"zero-width character {ch!r}"))

            if ch in ARMS:
                issues += check_connections(grid, r, c)
            if ch == "╔":
                issues += check_shadow(grid, r, c)

    return [(kind, r + offset, c, msg) for kind, r, c, msg in issues]


def split_blocks(text: str) -> list[tuple[int, list[str]]]:
    lines = text.splitlines()
    if not any(line.strip().startswith("```") for line in lines):
        return [(0, lines)]
    blocks: list[tuple[int, list[str]]] = []
    current: list[str] = []
    start, inside = 0, False
    for i, line in enumerate(lines):
        if line.strip().startswith("```"):
            if inside:
                blocks.append((start, current))
                current = []
            else:
                start = i + 1
            inside = not inside
        elif inside:
            current.append(line)
    if inside:
        blocks.append((start, current))
    return blocks


def main() -> int:
    text = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8") if len(sys.argv) > 1 else sys.stdin.read()
    all_issues: list[Issue] = []
    fences = [i for i, line in enumerate(text.splitlines()) if line.strip().startswith("```")]
    if len(fences) % 2:
        all_issues.append(("ERROR", fences[-1], 0, "code fence opened here is never closed"))

    if not any(ch in ARMS for ch in text):
        all_issues.append(("ERROR", 0, 0, "no box-drawing characters found; nothing was checked"))

    for start, block in split_blocks(text):
        all_issues += check_block(block, start)
    if not all_issues:
        print("OK: no alignment issues found")
        return 0
    for kind, r, c, msg in sorted(all_issues, key=lambda x: (x[1], x[2])):
        print(f"{kind:8} line {r + 1}, col {c + 1}: {msg}")
    print(f"\n{len(all_issues)} issue(s). Lines and columns are 1-based.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
