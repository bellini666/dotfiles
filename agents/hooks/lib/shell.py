"""Shell command splitter shared by the PreToolUse guards.

It is a word splitter for accident guards, not a shell parser.
"""

import re
from dataclasses import dataclass, field

WRAPPERS = {
    "sudo",
    "command",
    "time",
    "exec",
    "nohup",
    "env",
    "nice",
    "timeout",
    "xargs",
    "if",
    "then",
    "do",
    "while",
    "until",
    "else",
    "!",
    "{",
}
WRAPPER_VALUE_FLAGS = {
    "sudo": {"-u", "-g"},
    "env": {"-u"},
    "nice": {"-n"},
    "timeout": {"-s", "-k", "--signal", "--kill-after"},
    "xargs": {"-I", "-n", "-P", "-L", "-d", "-E", "-s", "-a"},
}
SHELLS = {"sh", "bash", "zsh", "dash"}
SHELL_LONG_OPTIONS_WITH_VALUE = {"--rcfile", "--init-file"}
GIT_OPTIONS_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace"}
SEPARATORS = ";&|\n()`"
COMMENT_START = SEPARATORS + " \t"
MAX_DEPTH = 6
MAX_NESTED_QUOTES = 50

HEREDOC = re.compile(r"""(<<-?\s*['"]?(\w+)['"]?[^\n]*\n)[\s\S]*?(\n\s*\2\b)""", re.ASCII)
LINE_CONTINUATION = re.compile(r"\\\r?\n\s*")
FD_REDIRECT = re.compile(r"[<>]&\d+")
REDIRECT_START = re.compile(r"\d+[<>]*|[<>]+")
ASSIGNMENT = re.compile(r"\w+=", re.ASCII)
DIRNAME = re.compile(r"^.*/(?=.)")


@dataclass(slots=True)
class Command:
    """One simple command.

    `piped` says whether it pipes into the next one and `prev` is the command piping into it. `env` holds the
    assignments in front of it and the variables exported before it.
    """

    words: list[str]
    piped: bool
    prev: "Command | None" = None
    env: dict[str, str] = field(default_factory=dict)


def strip_heredocs(cmd: str) -> str:
    return HEREDOC.sub(r"\1\3", cmd)


def closing_paren(text: str, start: int, nested: int = 0) -> int:
    """Return the index of the parenthesis closing the one at `start`, or -1."""
    if nested > MAX_NESTED_QUOTES:
        return -1
    depth = 0
    quote = None
    i = start
    while i < len(text):
        c = text[i]
        if c == "\\" and quote != "'":
            i += 1
        elif quote == "'":
            if c == "'":
                quote = None
        elif c == '"':
            quote = None if quote else '"'
        elif quote == '"':
            if text.startswith("$(", i):
                i = closing_paren(text, i + 1, nested + 1)
                if i < 0:
                    return -1
        elif c == "'":
            quote = "'"
        elif c == "#" and text[i - 1] in COMMENT_START:
            while i + 1 < len(text) and text[i + 1] != "\n":
                i += 1
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def tokenize(cmd: str) -> list[tuple[list[str], str]]:
    text = strip_heredocs(LINE_CONTINUATION.sub(" ", cmd))
    segments: list[tuple[list[str], str]] = []
    tokens: list[str] = []
    word = ""
    in_word = False
    quote = None
    # After one unclosed parenthesis the rest is split at every parenthesis, so the text is scanned only once.
    balanced = True

    def end_word() -> None:
        nonlocal word, in_word
        if in_word:
            tokens.append(word)
        word = ""
        in_word = False

    def end_segment(sep: str) -> None:
        nonlocal tokens
        end_word()
        if tokens:
            segments.append((tokens, sep))
        elif segments and not segments[-1][1]:
            segments[-1] = (segments[-1][0], sep)
        tokens = []

    i = 0
    while i < len(text):
        c = text[i]
        following = text[i + 1] if i + 1 < len(text) else ""

        end = -1
        if quote != "'" and c == "`":
            end = text.find("`", i + 1)
        elif quote != "'" and balanced:
            # items=(...) is one assignment, not a subshell.
            if c == "(" and word.endswith("=") and quote is None:
                end = closing_paren(text, i)
                balanced = end > 0
            elif following == "(" and (c == "$" or (c in "<>" and quote is None)):
                end = closing_paren(text, i + 1)
                balanced = end > 0

        if end > 0:
            word += text[i : end + 1]
            in_word = True
            i = end
        elif quote == "'":
            if c == "'":
                quote = None
            else:
                word += c
        elif quote == '"':
            if c == '"':
                quote = None
            elif c == "\\" and following and following in '"\\$`':
                word += following
                i += 1
            else:
                word += c
        elif c in "'\"":
            quote = c
            in_word = True
        elif c == "\\":
            word += following
            i += 1
            in_word = True
        elif c == "#" and not in_word:
            while i + 1 < len(text) and text[i + 1] != "\n":
                i += 1
        elif c in " \t":
            end_word()
        elif c in SEPARATORS:
            double = c in "&|" and following == c
            if double:
                i += 1
            end_segment(c + c if double else c)
        else:
            # A redirect starts a new word even without a space: path>/dev/null.
            if c in "<>" and not REDIRECT_START.fullmatch(word):
                end_word()
            # 2>&1 is dropped, because its & would end the command.
            duplicate = FD_REDIRECT.match(text, i)
            if duplicate:
                word = ""
                in_word = False
                i = duplicate.end()
                continue
            word += c
            in_word = True
        i += 1

    end_segment("")
    return segments


def substitutions(cmd: str) -> list[str]:
    """Return the bodies of $(...), <(...), >(...) and backticks.

    The tokenizer keeps each one inside a word, but the commands in it still run.
    """
    found = []
    quote = None
    balanced = True
    i = 0
    while i < len(cmd):
        c = cmd[i]
        if c == "\\" and quote != "'":
            i += 1
        elif quote == "'":
            if c == "'":
                quote = None
        elif c == '"':
            quote = None if quote else '"'
        elif c == "'" and not quote:
            quote = "'"
        elif c == "#" and not quote and (i == 0 or cmd[i - 1] in COMMENT_START):
            while i + 1 < len(cmd) and cmd[i + 1] != "\n":
                i += 1
        elif cmd[i + 1 : i + 2] == "(" and (c == "$" or (c in "<>" and not quote)) and (quote or balanced):
            end = closing_paren(cmd, i + 1)
            balanced = balanced and end >= 0
            if end < 0 and quote:
                end = len(cmd)
            if end >= 0:
                found.append(cmd[i + 2 : end])
                i = end
        elif c == "`":
            end = cmd.find("`", i + 1)
            if end < 0:
                break
            found.append(cmd[i + 1 : end])
            i = end
        i += 1
    return found


def shell_args(words: list[str]) -> tuple[str, list[str]]:
    """Split a shell invocation into its short option letters and the arguments after the options.

    With `c` among the letters, the first argument is the script: `bash -euo pipefail -c "..."`.
    """
    letters = ""
    i = 1
    while i < len(words) and words[i].startswith(("-", "+")):
        word = words[i]
        i += 1
        if word in ("-", "--"):
            break
        if word.startswith("--"):
            i += word in SHELL_LONG_OPTIONS_WITH_VALUE
        else:
            letters += word[1:]
            i += word.count("o") + (word.count("O") if words[0] == "bash" else 0)
    return letters, words[i:]


def commands(cmd: str, depth: int = 0, exported: dict[str, str] | None = None) -> list[Command]:
    segments = tokenize(cmd)
    exported = dict(exported or {})
    out: list[Command] = []
    previous: Command | None = None

    for index, (tokens, sep) in enumerate(segments):
        i = 0
        wrapper = None
        env = dict(exported)
        while i < len(tokens) and (ASSIGNMENT.match(tokens[i]) or tokens[i] in WRAPPERS):
            if tokens[i] == "command" and tokens[i + 1 : i + 2] in (["-v"], ["-V"]):
                break
            if tokens[i] in WRAPPERS:
                wrapper = tokens[i]
                i += 1
                while i < len(tokens) and tokens[i].startswith("-"):
                    i += 2 if tokens[i] in WRAPPER_VALUE_FLAGS.get(wrapper, ()) else 1
                if wrapper == "timeout" and i < len(tokens):
                    i += 1
            else:
                name, _, value = tokens[i].partition("=")
                env[name] = value
                i += 1

        words = tokens[i:]
        if not words and wrapper == "env":
            words = ["env"]
        if not words:
            previous = None
            continue

        # The slashes inside a leading substitution are not part of the command's path.
        head = 0
        if words[0].startswith("$("):
            head = closing_paren(words[0], 1) + 1
        elif words[0].startswith("`"):
            head = words[0].find("`", 1) + 1
        if head == 0 or "/" in words[0][head:]:
            words[0] = DIRNAME.sub("", words[0][head:])
        command = Command(words, piped=sep == "|", env=env)
        if index > 0 and segments[index - 1][1] == "|":
            command.prev = previous
        previous = command
        out.append(command)

        script = ""
        if words[0] == "export":
            exported |= {name: value for name, equals, value in (w.partition("=") for w in words[1:]) if equals}
        elif words[0] == "unset":
            exported = {name: value for name, value in exported.items() if name not in words[1:]}
        elif words[0] == "eval":
            script = " ".join(words[2:] if words[1:2] == ["--"] else words[1:])
        elif words[0] in SHELLS:
            letters, args = shell_args(words)
            if "c" in letters and args:
                script = args[0]
        if script and depth < MAX_DEPTH:
            out.extend(commands(script, depth + 1, env))

    if depth < MAX_DEPTH:
        for inner in substitutions(strip_heredocs(cmd)):
            out.extend(commands(inner, depth + 1, exported))
    return out


def git(command: list[str]) -> tuple[str | None, list[str]]:
    """Split a git command into its subcommand and the arguments after it."""
    i = 1
    while i < len(command) and command[i].startswith("-"):
        i += 2 if command[i] in GIT_OPTIONS_WITH_VALUE else 1
    return (command[i] if i < len(command) else None), command[i + 1 :]
