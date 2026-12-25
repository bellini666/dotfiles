"""Deny edits whose comments, and git/gh/glab messages whose bodies, contain AI-writing tells.

PreToolUse hook for Edit, Write, MultiEdit, Bash and apply_patch.
Set PROSE_LINT=off to skip for a session.
"""

import json
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from hooks import HookInput, log, run
from shell import MAX_DEPTH, Command, commands, git


@dataclass(frozen=True, slots=True)
class Rule:
    id: str
    modes: tuple[str, ...]
    regex: re.Pattern[str]
    # Distinct "word" groups a text needs before the rule reports anything.
    min_words: int = 1


@dataclass(frozen=True, slots=True)
class Finding:
    line: int
    rule: str
    match: str


# comment = only comment lines and docstrings; prose = every line; changelog = prose, but "now supports" is allowed;
# commit = prose minus old-behavior rules; doc = high-precision rules only, for docs that are not posted to others.
# Every mode except comment skips code fences, inline code and blockquotes.
RULES = [
    Rule("em-dash", ("comment", "prose", "changelog", "commit", "doc"), re.compile("\N{EM DASH}|\\s\N{EN DASH}\\s")),
    Rule(
        "curly-quotes",
        ("prose", "changelog", "commit", "doc"),
        re.compile(
            "[\N{LEFT DOUBLE QUOTATION MARK}\N{RIGHT DOUBLE QUOTATION MARK}"
            "\N{LEFT SINGLE QUOTATION MARK}\N{RIGHT SINGLE QUOTATION MARK}]"
        ),
    ),
    Rule(
        "old-behavior",
        ("comment", "prose", "changelog"),
        re.compile(
            r"\b(previously|used to (?:be|have|do|use|call|return|rely)"
            r"|now (?:uses|calls|returns|does|handles|relies)"
            r"|moved from|instead of the (?:old|previous)|before this (?:change|pr|mr|commit)"
            r"|this (?:change|pr|mr|commit)|the old (?:behaviou?r|implementation|approach|way))\b",
            re.IGNORECASE | re.ASCII,
        ),
    ),
    Rule("old-behavior", ("comment", "prose"), re.compile(r"\bnow supports\b", re.IGNORECASE | re.ASCII)),
    Rule("old-behavior", ("comment",), re.compile(r"\brenamed from\b", re.IGNORECASE | re.ASCII)),
    Rule(
        "what-was-not-done",
        ("prose", "changelog"),
        re.compile(
            r"\b(untouched|retained|we did(?:n't| not)|left as[- ]is"
            r"|no (?:behaviou?r(?:al)?|functional) changes?|(?:remains?|stays?) the same)\b",
            re.IGNORECASE | re.ASCII,
        ),
    ),
    Rule(
        "fancy-register",
        ("prose", "changelog", "commit", "doc"),
        re.compile(
            r"\b(quietly|load-bearing|delve|seamless(?:ly)?"
            r"|it(?:'s| is) worth noting|notably|importantly|pivotal|streamlines?|streamlining)\b",
            re.IGNORECASE | re.ASCII,
        ),
    ),
    # Each of these has a literal use ("a robust estimator"), so one alone is allowed.
    Rule(
        "fancy-register",
        ("prose", "changelog", "commit", "doc"),
        re.compile(
            r"\b(?:(?P<word>robust|comprehensive|crucial|leverag)(?:e|es|ed|ing|ly|ness)?)\b",
            re.IGNORECASE | re.ASCII,
        ),
        min_words=2,
    ),
    Rule(
        "not-x-but-y",
        ("prose", "changelog", "commit", "doc"),
        re.compile(
            r"\bnot (?:just|only|merely) \w+[^.\n]{0,60}\bbut\b|\bit'?s not \w+[^.\n]{0,40}, it'?s\b"
            r"|\b(?:this|that|it) (?:does not|doesn't) mean\b[^.\n]{0,80}[.;]\s+(?:it|this|that) means\b",
            re.IGNORECASE | re.ASCII,
        ),
    ),
    Rule(
        "not-x-but-y",
        ("prose", "changelog", "commit", "doc"),
        # A condition ("if the value is not just whitespace, it is trimmed") is a plain statement.
        re.compile(
            r"(?:^|[.!?;:]\s)(?:(?!\b(?:if|when|unless|while|because|since|once|where)\b|[.!?;:]\s).)*?"
            r"\b(?P<hit>(?:do|does|did|is|are)(?:n't| not) (?:just|only|merely|simply) \w+[^.,;\n]{0,60}[,;]"
            r" (?:it|they))\b",
            re.IGNORECASE | re.ASCII,
        ),
    ),
    Rule(
        "closer",
        ("prose", "changelog", "commit", "doc"),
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
        ("prose", "changelog", "commit", "doc"),
        re.compile(
            r"\b(great question|great catch|i hope this helps|let me know if|you'?re absolutely right|happy to help)\b",
            re.IGNORECASE | re.ASCII,
        ),
    ),
    Rule(
        "staged-part",
        ("prose", "changelog", "commit", "doc"),
        # "new" is left out: "the new part is uploaded" is literal in multipart code.
        re.compile(
            r"\bthe (?:hard|tricky|interesting|key|important|real) part (?:is|was|here is)\b"
            r"|\bthe part (?:that matters|worth \w+)\b",
            re.IGNORECASE | re.ASCII,
        ),
    ),
    Rule(
        "about-the-document",
        ("prose", "changelog", "doc"),
        re.compile(
            r"\b(?:flagged|marked) (?:rather than|instead of) guessed\b"
            r"|\bthis (?:section|document|doc|page) is (?:organized|structured|ordered) by\b",
            re.IGNORECASE | re.ASCII,
        ),
    ),
]

COMMENT_PREFIX = re.compile(r"^\s*(#(?!!)|//|/\*+|\*|--|<!--|;)\s?(.*)$")
TRAILING_COMMENT = re.compile(r"\s(?:#(?!!)|//)\s(.*)$")
FENCE = re.compile(r"^\s*(`{3,}(?=[^`]*$)|~{3,})")
INLINE_CODE = re.compile(r"(?<!`)(`+)(?!`).+?(?<!`)\1(?!`)")
BLOCKQUOTE = re.compile(r"^\s*>")
TRIPLE_QUOTE = re.compile("\"\"\"|'''")


def lint(text: str, mode: str = "prose") -> list[Finding]:
    rules = [r for r in RULES if mode in r.modes]
    lines = text.split("\n")
    hits: list[tuple[Rule, str, Finding]] = []
    in_docstring = False

    fenced: set[int] = set()
    if mode != "comment":
        opened: tuple[int, str] | None = None
        for number, line in enumerate(lines, start=1):
            fence = FENCE.match(line)
            if fence is None:
                continue
            if opened is None:
                opened = (number, fence.groups("")[0])
            elif fence[1].startswith(opened[1]) and line.strip() == fence[1]:
                fenced.update(range(opened[0], number + 1))
                opened = None

    for number, line in enumerate(lines, start=1):
        if number in fenced:
            continue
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
        elif BLOCKQUOTE.match(line):
            continue
        else:
            subject = INLINE_CODE.sub("CODE", line)
        for rule in rules:
            for m in rule.regex.finditer(subject):
                hit = m["hit"] if "hit" in rule.regex.groupindex else m[0]
                word = m["word"].lower() if "word" in rule.regex.groupindex else ""
                hits.append((rule, word, Finding(number, rule.id, hit.strip())))

    words = {rule: {word for r, word, _ in hits if r is rule} for rule in rules}
    return [finding for rule, _, finding in hits if len(words[rule]) >= rule.min_words]


PROSE_FILES = re.compile(r"\.(md|mdx|rst|txt|adoc)$", re.IGNORECASE)
# These files list the banned words on purpose.
# Plans, scratchpads and memory are working notes, never posted.
SKIP_PATHS = re.compile(
    r"/(AGENTS|CLAUDE)\.md$|/humanizer/|lint_prose\.py$|/\.claude/(?:plans|memory)/|/claude-\d+/.*/scratchpad/"
    r"|/\.claude/projects/[^/]+/memory/"
)
# core:create-mr posts through the API because core's safety hook denies `glab mr create`.
MR_API_WRITE = re.compile(
    r"glab\s+api\b(?=[^\n]*\b(?:POST|PUT)\b|[^\n]*\s(?:-f|-F|--field|--raw-field|--input)[\s=])(?=[^\n]*merge_requests)",
    re.IGNORECASE,
)
MR_API_BODY = re.compile(r"merge_requests(?:/\d+)?[\"']?(?:\s|$)")
MR_API_CREATE = re.compile(r"merge_requests[\"']?(?:\s|$)")
MR_API_PUT = re.compile(r"\bPUT\b", re.IGNORECASE)
# Only text posted to others (PR/MR bodies, changelogs) gets the old-behavior and what-was-not-done rules.
CHANGELOG = re.compile(r"(?:^|/)CHANGELOG[^/]*$", re.IGNORECASE)
PR_TEMPLATE_FILES = ("pull_request_template.md", "PULL_REQUEST_TEMPLATE.md")
HEADING = re.compile(r"^#{1,6}\s+\S")
TEST_EVIDENCE = re.compile(
    r"\b(test plan|tests? pass(?:ed|es|ing)? locally|ruff (?:is )?clean|mypy (?:is )?clean)\b",
    re.IGNORECASE | re.ASCII,
)
OPT_OUT = re.compile(r"(?:^|[;&|\n]\s*)PROSE_LINT=off\s+(?:git\s+commit|gh\s|glab\s)")
FOOTER = re.compile(
    r"Co-Authored-By: 🤖 [^\n]+ \[(?:Claude Code|Codex)\]\(https://(?:claude\.com/claude-code|openai\.com/codex/?)\),"
    r" reviewed by the author\s*\Z"
)
FOOTER_TEMPLATE = (
    "Co-Authored-By: 🤖 <model name> [Claude Code](https://claude.com/claude-code), reviewed by the author"
    " (in Codex: [Codex](https://openai.com/codex/))"
)
LINE_CONTINUATION = re.compile(r"\\\r?\n\s*")
HOME_PREFIX = re.compile(r"^~(?=/|$)")

HEREDOC = re.compile(r"<<-?\s*(?P<quote>['\"]?)(?P<end>\w+)['\"]?(?P<rest>[^\n]*)\n(?P<body>[\s\S]*?)\n\s*(?P=end)\b")
HEREDOC_NAME = "__HEREDOC_"
TITLE_FLAGS = {"-t", "--title"}
# The short flags differ per CLI: gh's -d is --draft and glab's -b is --target-branch.
TEXT_FLAGS = {
    "git": {"--message"},
    "gh": TITLE_FLAGS | {"-b", "--body", "-n", "--notes"},
    "glab": TITLE_FLAGS | {"-d", "--description", "-N", "--notes", "--message"},
}
FILE_FLAGS = {
    "git": {"--file"},
    "gh": {"-F", "--body-file", "--notes-file"},
    "glab": {"-F", "--description-file", "--notes-file"},
}
API_FLAGS = {"-f", "-F", "--field", "--raw-field"}
API_KEYS = ("title", "description", "body")
# git accepts the message flag at the end of a cluster (-am) with the value attached or in the next word.
COMMIT_FLAG = re.compile(r"-[aeinopqsvz]*([mF])([\s\S]*)")
QUOTED = re.compile(r"\"((?:\$\([^)]*\)|\\.|\$(?!\()|[^\"\\$])*)\"|'([^']*)'")
# One piece of an assigned value: a quoted string, a substitution, or a plain character.
ASSIGNED = (
    r"\"(?:\$\([^)]*\)|\\.|\$(?!\()|[^\"\\$])*\"|'[^']*'"
    r"|\$\([^)]*\)|\$(?!\()|[^\s;&\"'$]"
)
ANSI_STRING = re.compile(r"\$'((?:[^'\\]|\\.)*)'", re.DOTALL)
ANSI_ESCAPES = {"n": "\n", "t": "\t"}
EXPANSION = re.compile(r"\$\((?P<command>[^()]*)\)|\$\{(?P<braced>\w+)\}|\$(?P<name>[A-Za-z_]\w*)|\$[({]")
REDIRECT = re.compile(r"\d*(>>?|<<<|<)(?!\()(\S*)")
# Stands for a $ that the shell keeps as text.
DOUBLE_QUOTE_ESCAPE = re.compile(r"\\([\"\\`])")
SHELL_SCRIPT_FLAG = re.compile(r"\b(?:ba|z|da)?sh(?:\s+[-+]\S+)*\s+-\w*c\s+\Z")
LITERAL_DOLLAR = "\ue000"
PATCH_HEADER = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$")
PATCH_MOVE = "*** Move to: "
PR_CREATE = {("gh", "pr", "create"), ("glab", "mr", "create")}
PR_EDIT = {("gh", "pr", "edit"), ("glab", "mr", "update")}
RELEASE = {(cli, "release", verb) for cli in ("gh", "glab") for verb in ("create", "edit")}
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


def mark_literals(text: str) -> str:
    """Replace each $ that quoting keeps as text with a marker, and turn $'...' into a plain quoted string."""
    out: list[str] = []
    # Closing characters of the quotes and parentheses open at this point.
    stack: list[str] = []
    # Depth of the quotes around a `bash -c` script, whose $ that shell does expand.
    script_depth = 0
    i = 0
    while i < len(text):
        c = text[i]
        top = stack[-1] if stack else ""
        ansi = ANSI_STRING.match(text, i) if c == "$" and top not in ("'", '"') else None
        size = 1
        script_depth = script_depth if len(stack) >= script_depth else 0
        dollar = "$" if script_depth else LITERAL_DOLLAR
        if top == "'":
            if c == "'":
                stack.pop()
            c = dollar if c == "$" else c
        elif c == "\\":
            size = 2
            c = dollar if text[i + 1 : i + 2] == "$" else text[i : i + 2]
        elif ansi:
            size = len(ansi[0])
            decoded = re.sub(r"\\(.)", lambda m: ANSI_ESCAPES.get(m[1], m[1]), ansi[1], flags=re.DOTALL)
            c = "'" + decoded.replace("$", LITERAL_DOLLAR).replace("'", "'\\''") + "'"
        elif c == top:
            stack.pop()
        elif text.startswith("$(", i):
            size = 2
            c = "$("
            stack.append(")")
        elif c == '"' or (c == "'" and top != '"'):
            stack.append(c)
            if not script_depth and SHELL_SCRIPT_FLAG.search(text, max(0, i - 80), i):
                script_depth = len(stack)
        elif c == "(" and top != '"':
            stack.append(")")
        elif c == "#" and top != '"' and (i == 0 or text[i - 1] in " \t\n;&|("):
            size = len(text[i:].split("\n", 1)[0])
            c = text[i : i + size]
        out.append(c)
        i += size
    return "".join(out)


def operands(command: Command) -> list[str]:
    """Return a command's arguments without its redirects."""
    args: list[str] = []
    words = iter(command.words[1:])
    for word in words:
        redirect = REDIRECT.fullmatch(word)
        if redirect and not redirect[2]:
            next(words, None)
        elif not redirect and not word.startswith(HEREDOC_NAME):
            args.append(word)
    return args


@dataclass(slots=True, kw_only=True)
class Script:
    """What the hook knows about a shell command before it runs.

    `files` maps the paths the command writes to their content, or to None when the content isn't known. `variables`
    holds what `read` stores and where, and `unquoted` names the heredocs whose body the shell expands.
    """

    text: str
    cwd: str
    files: dict[str, str | None] = field(default_factory=dict)
    variables: dict[str, tuple[str, int]] = field(default_factory=dict)
    unquoted: set[str] = field(default_factory=set)
    # Where in the script the text being expanded is used, so B="$B more" sees the earlier B.
    position: int = sys.maxsize

    def variable(self, name: str, before: int) -> tuple[str, int] | None:
        """Return the value a variable has at a position in the script, and where that value was assigned."""
        assignments = re.finditer(rf"(?:(?<=[\s;&(])|^){name}(\+?)=((?:{ASSIGNED})*)", self.text[:before])
        last = next(iter(reversed(list(assignments))), None)
        stored, position = self.variables.get(name, (None, 0))
        if stored is not None and position < before and (last is None or position > last.start()):
            return stored.replace("$", LITERAL_DOLLAR), position
        if last is None:
            inherited = os.environ.get(name)
            return None if inherited is None else (inherited.replace("$", LITERAL_DOLLAR), 0)

        value = QUOTED.sub(lambda m: m[2] if m[1] is None else DOUBLE_QUOTE_ESCAPE.sub(r"\1", m[1]), last[2])
        earlier = self.variable(name, last.start()) if last[1] else None
        return (earlier[0] if earlier else "") + value, last.start()

    def path(self, path: str) -> str:
        """Expand and resolve a path, keeping a variable such as $(mktemp) output as its name."""

        def replace(m: re.Match[str]) -> str:
            text, known = self.expand(m[0])
            name = m["braced"] or m["name"]
            return text if known else f"${{{name}}}" if name else m[0]

        path = EXPANSION.sub(replace, path).replace(LITERAL_DOLLAR, "$")
        if path.startswith(("$", HEREDOC_NAME)):
            return path
        return os.path.realpath(resolve(self.cwd, HOME_PREFIX.sub(os.environ.get("HOME", ""), path)))

    def read(self, path: str) -> str | None:
        if path.startswith("<("):
            return self.substitute(path[2:-1])
        path = self.path(path)
        if path in self.unquoted:
            self.unquoted.remove(path)
            self.files[path] = self.expand((self.files[path] or "").replace("\\$", LITERAL_DOLLAR))[0]
        if path in self.files:
            return self.files[path]
        return None if "$" in path or "`" in path else read(path)

    def stdin(self, command: Command) -> str | None:
        for word, following in zip(command.words, [*command.words[1:], ""], strict=True):
            redirect = REDIRECT.fullmatch(word)
            if word.startswith(HEREDOC_NAME):
                return self.read(word)
            if redirect and redirect[1] == "<":
                return self.read(redirect[2] or following)
            if redirect and redirect[1] == "<<<":
                text, known = self.expand(redirect[2] or following)
                return text if known else None
        return self.output(command.prev) if command.prev else None

    def substitute(self, command: str) -> str | None:
        """Return what $(command) expands to, or None when it isn't known."""
        command = command.strip()
        if command == "pwd":
            return self.cwd
        if command.startswith("<"):
            return self.read(command[1:].strip().strip("\"'"))

        if command == "git rev-parse --show-toplevel":
            folders = [Path(self.cwd), *Path(self.cwd).parents]
            return next((str(folder) for folder in folders if (folder / ".git").exists()), None)

        pipelines: list[Command] = []
        for c in commands(command, MAX_DEPTH):
            if pipelines and c.prev is pipelines[-1]:
                pipelines[-1] = c
            else:
                pipelines.append(c)
        # After `cat file || echo default`, only the first one is expected to print.
        outputs = [self.output(c) for c in (pipelines[:1] if "||" in command else pipelines)]
        known = [output for output in outputs if output is not None]
        return "\n".join(known).rstrip("\n") if known and len(known) == len(outputs) else None

    def output(self, command: Command) -> str | None:
        """Return what cat, tee, echo or a simple printf prints, or None for any other command."""
        args = operands(command)
        parts: list[str | None] = []
        separator = " "
        match command.words[0]:
            case "cat" | "tee" as name:
                separator = "\n"
                files = [arg for arg in args if arg == "-" or not arg.startswith("-")] if name == "cat" else []
                parts = [self.stdin(command) if arg == "-" else self.read(arg) for arg in files or ["-"]]
            case "echo" | "printf" as name:
                while args and args[0] in (("-n", "-e", "-E") if name == "echo" else ("--",)):
                    args.pop(0)
                if name == "printf" and args[:1] in (["%s"], ["%s\\n"]):
                    separator = "\n" if args.pop(0) == "%s\\n" else ""
                elif name == "printf" and (len(args) != 1 or "%" in args[0]):
                    return None
                elif name == "printf":
                    args = [args[0].replace("\\n", "\n")]
                expanded = [self.expand(arg) for arg in args]
                parts = [text if known else None for text, known in expanded]
            case _:
                return None
        known_parts = [part for part in parts if part is not None]
        return separator.join(known_parts) if len(known_parts) == len(parts) else None

    def record(self, command: Command) -> None:
        """Remember the files a command writes and the variable a `read` fills."""
        words = command.words
        names = [arg for arg in operands(command) if not arg.startswith("-")]
        if words[0] == "read" and names:
            content = self.stdin(command)
            reads = list(re.finditer(rf"\bread\b[^\n;|&]*?\b{re.escape(names[-1])}\b", self.text))
            if content is not None:
                self.variables[names[-1]] = (content, reads[-1].start() if reads else 0)
        match [words[0], *names]:
            case ["mv" | "cp", source, target]:
                destination = self.path(target)
                if target.endswith("/") or Path(destination).is_dir():
                    destination = self.path(f"{target}/{Path(source).name}")
                self.files[destination] = self.read(source)
            case _:
                pass

        targets = [("", name) for name in names if words[0] == "tee"]
        for word, following in zip(words, [*words[1:], ""], strict=True):
            redirect = REDIRECT.fullmatch(word)
            if redirect and redirect[1].startswith(">") and not word.startswith("2"):
                targets.append((redirect[1], redirect[2] or following))
        for operator, target in targets:
            content = self.output(command)
            if operator == ">>" and content is not None:
                content = f"{self.read(target) or ''}\n{content}"
            self.files[self.path(target)] = content

    def expand(self, text: str, before: int | None = None) -> tuple[str, bool]:
        """Expand text the way the shell would, and tell whether every part of it is known."""
        known = True
        outer = self.position
        self.position = outer if before is None else before

        def replace(m: re.Match[str]) -> str:
            nonlocal known
            name = m["braced"] or m["name"]
            content = None
            if m["command"] is not None:
                content = self.substitute(m["command"])
            elif name:
                value = self.variable(name, self.position)
                if value is not None:
                    content, complete = self.expand(*value)
                    known = known and complete
            known = known and content is not None
            return m[0] if content is None else content

        expanded = EXPANSION.sub(replace, text).replace(LITERAL_DOLLAR, "$")
        self.position = outer
        return expanded, known


def message_parts(command: Command, script: Script) -> tuple[list[str], bool]:
    """Return the titles and bodies a command sends, and whether every body could be read."""
    words = command.words
    cli = words[0]
    api = words[1:2] == ["api"]
    note = words[2:3] in (["note"], ["comment"])
    parts: list[str] = []
    readable = True

    for word, following in zip(words, [*words[1:], ""], strict=True):
        flag, equals, attached = word.partition("=")
        value = attached if equals else following
        title = flag in TITLE_FLAGS
        source = None
        cluster = COMMIT_FLAG.fullmatch(word) if cli == "git" else None

        if api:
            key, _, content = value.partition("=")
            if flag == "--input":
                source = value
            elif flag in API_FLAGS and key in API_KEYS:
                title = key == "title"
                value = content
                if flag in ("-F", "--field") and content.startswith("@"):
                    source = content[1:]
            else:
                continue
        elif cluster:
            value = cluster[2] or following
            source = value if cluster[1] == "F" else None
        elif flag in FILE_FLAGS[cli]:
            source = value
        elif flag not in TEXT_FLAGS[cli] and not (note and flag == "-m"):
            continue

        if source is None:
            text, known = script.expand(value)
        else:
            content = script.stdin(command) if source in ("-", "/dev/stdin") else script.read(source)
            text, known = content or "", content is not None

        if api and flag == "--input" and known:
            try:
                payload = json.loads(text)
            except ValueError:
                payload = None
            if isinstance(payload, dict):
                parts += [payload[key] for key in API_KEYS if isinstance(payload.get(key), str)]
                continue
        parts.append(text)
        readable = readable and (known or title)
    return parts, readable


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
    if OPT_OUT.search(cmd):
        return []

    heredocs: list[str] = []
    unquoted: set[str] = set()

    def name_heredoc(m: re.Match[str]) -> str:
        heredocs.append(m["body"])
        name = f"{HEREDOC_NAME}{len(heredocs)}"
        if not m["quote"]:
            unquoted.add(name)
        return f" {name} {m['rest']}\n"

    script = Script(text=mark_literals(HEREDOC.sub(name_heredoc, cmd)), cwd=cwd, unquoted=unquoted)
    # Each heredoc acts as a file that the command it feeds reads.
    script.files |= {f"{HEREDOC_NAME}{i}": body for i, body in enumerate(heredocs, start=1)}
    cmds = commands(script.text)
    if not any(c.words[0] in ("gh", "glab") or (c.words[0] == "git" and git(c.words)[0] == "commit") for c in cmds):
        return []

    message = [*heredocs]
    findings: list[Finding] = []
    checked = False
    for c in cmds:
        match c.words:
            case ["cd", target, *_] if target:
                directory = script.path(target)
                script.cwd = script.cwd if "$" in directory else directory
                continue
            case _:
                script.record(c)
        if c.words[:2] == ["printf", "%s"]:
            message.append(script.output(c) or "")

        head = tuple(c.words[:3])
        call = " ".join(c.words)
        is_api = c.words[0] in ("gh", "glab") and c.words[1:2] == ["api"]
        mr_api = c.words[0] == "glab" and is_api and bool(MR_API_WRITE.search(call) and MR_API_BODY.search(call))
        is_commit = c.words[0] == "git" and git(c.words)[0] == "commit"
        is_pr = mr_api or head in PR_CREATE | PR_EDIT
        if not (is_commit or is_api or is_pr or head in NOTE | RELEASE):
            continue

        parts, readable = message_parts(c, script)
        if is_api and not parts:
            continue
        checked = True
        message += parts
        if not is_pr:
            continue

        pr_text = "\n".join(parts)
        findings += lint(pr_text, "prose")
        creates = head in PR_CREATE or bool(mr_api and MR_API_CREATE.search(call) and not MR_API_PUT.search(call))
        if not readable:
            findings.append(
                Finding(
                    0,
                    "unreadable-body",
                    "the hook can't read the body: use a heredoc in this command, or a literal path to a file"
                    " written by an earlier command (for glab api: -F description=@file)",
                )
            )
        elif creates and pr_text and not any(FOOTER.search(part) for part in parts):
            findings.append(Finding(0, "pr-footer", f"body must end with a blank line, then: {FOOTER_TEMPLATE}"))
        evidence = test_evidence(pr_text, script.cwd)
        if evidence is not None:
            findings.append(Finding(0, "test-evidence", evidence))
    if not checked:
        return []

    findings = lint("\n".join(message), "commit") + findings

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
        mode = ("changelog" if CHANGELOG.search(file) else "doc") if PROSE_FILES.search(file) else "comment"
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
        + "\n".join(f'line {f.line} [{f.rule}]: "{f.match}"' for f in findings[:8])
    )


if __name__ == "__main__":
    run(handle, id="prose-lint")
