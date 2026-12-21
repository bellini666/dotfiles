"""Prose lint shared by the lint_prose PreToolUse hook and the selfreview skill.

Usage: python3 -I prose_lint.py [--mode comment|prose|commit|doc] [file]   (reads stdin without a file)

Modes: comment = only comment lines and docstrings; prose = every line; commit = prose minus old-behavior rules;
doc = high-precision rules only, for docs that are not posted to others.
"""

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

MODES = ("comment", "prose", "commit", "doc")


@dataclass(frozen=True, slots=True)
class Rule:
    id: str
    modes: tuple[str, ...]
    regex: re.Pattern[str]


@dataclass(frozen=True, slots=True)
class Finding:
    line: int
    rule: str
    match: str


RULES = [
    Rule("em-dash", ("comment", "prose", "commit", "doc"), re.compile("\N{EM DASH}|\\s\N{EN DASH}\\s")),
    Rule(
        "curly-quotes",
        ("prose", "commit", "doc"),
        re.compile(
            "[\N{LEFT DOUBLE QUOTATION MARK}\N{RIGHT DOUBLE QUOTATION MARK}"
            "\N{LEFT SINGLE QUOTATION MARK}\N{RIGHT SINGLE QUOTATION MARK}]"
        ),
    ),
    Rule(
        "old-behavior",
        ("comment", "prose"),
        re.compile(
            r"\b(previously|used to (?:be|have|do|use|call|return|rely)"
            r"|now (?:uses|calls|returns|does|handles|supports|relies)"
            r"|renamed from|moved from|instead of the (?:old|previous)|before this (?:change|pr|mr|commit)"
            r"|this (?:change|pr|mr|commit)|the old (?:behaviou?r|implementation|approach|way))\b",
            re.IGNORECASE | re.ASCII,
        ),
    ),
    Rule(
        "what-was-not-done",
        ("prose",),
        re.compile(
            r"\b(untouched|retained|we did(?:n't| not)|left as[- ]is|does not (?:change|touch|affect)"
            r"|no (?:behaviou?r(?:al)?|functional) changes?|(?:remains?|stays?) the same)\b",
            re.IGNORECASE | re.ASCII,
        ),
    ),
    Rule(
        "fancy-register",
        ("prose", "commit", "doc"),
        re.compile(
            r"\b(quietly|load-bearing|delve|leverages?|leveraging|seamless(?:ly)?|robust(?:ly|ness)?|comprehensive(?:ly)?"
            r"|it(?:'s| is) worth noting|notably|importantly|crucial(?:ly)?|pivotal|streamlines?|streamlining)\b",
            re.IGNORECASE | re.ASCII,
        ),
    ),
    Rule(
        "not-x-but-y",
        ("prose", "commit", "doc"),
        re.compile(
            r"\bnot (?:just|only|merely) \w+[^.\n]{0,60}\bbut\b|\bit'?s not \w+[^.\n]{0,40}, it'?s\b"
            r"|\b(?:this|that|it) (?:does not|doesn't) mean\b[^.\n]{0,80}[.;]\s+(?:it|this|that) means\b",
            re.IGNORECASE | re.ASCII,
        ),
    ),
    Rule(
        "closer",
        ("prose", "commit", "doc"),
        # Whole sentences only: "must read that again from disk" is ordinary technical text.
        re.compile(
            r"(?:^\s*|[.!?]\s+)"
            r"(?P<hit>that distinction matters|that(?:'s| is) the real win|let that sink in|read that again)"
            r"(?=[.!]?\s*$|[.!]\s)",
            re.IGNORECASE,
        ),
    ),
    Rule(
        "chatbot",
        ("prose", "commit", "doc"),
        re.compile(
            r"\b(great question|great catch|i hope this helps|let me know if|you'?re absolutely right|happy to help)\b",
            re.IGNORECASE | re.ASCII,
        ),
    ),
    Rule(
        "staged-part",
        ("prose", "commit", "doc"),
        # "new" is left out: "the new part is uploaded" is literal in multipart code.
        re.compile(
            r"\bthe (?:hard|tricky|interesting|key|important|real) part (?:is|was|here is)\b"
            r"|\bthe part (?:that matters|worth \w+)\b",
            re.IGNORECASE | re.ASCII,
        ),
    ),
    Rule(
        "about-the-document",
        ("prose", "doc"),
        re.compile(
            r"\b(?:flagged|marked) (?:rather than|instead of) guessed\b"
            r"|\bthis (?:section|document|doc|page) is (?:organized|structured|ordered) by\b",
            re.IGNORECASE | re.ASCII,
        ),
    ),
]

COMMENT_PREFIX = re.compile(r"^\s*(#(?!!)|//|/\*+|\*|--|<!--|;)\s?(.*)$")
TRAILING_COMMENT = re.compile(r"\s(?:#(?!!)|//)\s(.*)$")
TRIPLE_QUOTE = re.compile("\"\"\"|'''")


def lint(text: str, mode: str = "prose") -> list[Finding]:
    rules = [r for r in RULES if mode in r.modes]
    findings = []
    in_docstring = False

    for number, line in enumerate(text.split("\n"), start=1):
        subject: str | None = line
        if mode == "comment":
            full = COMMENT_PREFIX.match(line)
            trailing = TRAILING_COMMENT.search(line)
            if in_docstring:
                subject = line
            elif full:
                subject = full.groups("")[1]
            else:
                subject = trailing.groups("")[0] if trailing else None
            if len(TRIPLE_QUOTE.findall(line)) % 2 == 1:
                in_docstring = not in_docstring
            if subject is None:
                continue
        for rule in rules:
            for m in rule.regex.finditer(subject):
                hit = m["hit"] if "hit" in rule.regex.groupindex else m[0]
                findings.append(Finding(number, rule.id, hit.strip()))

    return findings


def format_findings(findings: list[Finding]) -> str:
    return "\n".join(f'line {f.line} [{f.rule}]: "{f.match}"' for f in findings)


def main() -> None:
    parser = argparse.ArgumentParser(description="Flag AI-writing tells in prose, commit messages or code comments.")
    parser.add_argument("--mode", choices=MODES, default="prose")
    parser.add_argument("file", nargs="?", type=Path)
    args = parser.parse_args()

    text = args.file.read_text(encoding="utf-8") if args.file else sys.stdin.read()
    findings = lint(text, args.mode)
    if findings:
        sys.stdout.write(format_findings(findings) + "\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
