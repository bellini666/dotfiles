"""Shell command splitter shared by the PreToolUse guards.

It is a word splitter for accident guards, not a shell parser.
"""

import re
from dataclasses import dataclass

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
SHELLS = {"sh", "bash", "zsh"}
GIT_OPTIONS_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace"}
SEPARATORS = ";&|\n()`"
MAX_DEPTH = 3

HEREDOC = re.compile(r"""(<<-?\s*['"]?(\w+)['"]?[^\n]*\n)[\s\S]*?(\n\s*\2\b)""", re.ASCII)
LINE_CONTINUATION = re.compile(r"\\\r?\n\s*")
FD_REDIRECT = re.compile(r"\d*[<>]&\d+")
ASSIGNMENT = re.compile(r"\w+=", re.ASCII)
DIRNAME = re.compile(r"^.*/(?=.)")


@dataclass(slots=True)
class Command:
    """One simple command's words, whether it pipes into the next one, and the command piping into it."""

    words: list[str]
    piped: bool
    prev: "Command | None" = None


def strip_heredocs(cmd: str) -> str:
    return HEREDOC.sub(r"\1\3", cmd)


def tokenize(cmd: str) -> list[tuple[list[str], str]]:
    text = FD_REDIRECT.sub(" ", strip_heredocs(LINE_CONTINUATION.sub(" ", cmd)))
    segments: list[tuple[list[str], str]] = []
    tokens: list[str] = []
    word = ""
    in_word = False
    quote = None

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
        if quote == "'":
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
            word += c
            in_word = True
        i += 1

    end_segment("")
    return segments


def quoted_substitutions(cmd: str) -> list[str]:
    """Return the $(...) and backtick bodies inside double quotes.

    The tokenizer keeps double-quoted text as one word, but these substitutions still run.
    """
    found = []
    quote = None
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
        elif quote == '"' and c == "$" and cmd[i + 1 : i + 2] == "(":
            depth = 0
            j = i + 1
            while j < len(cmd):
                if cmd[j] == "(":
                    depth += 1
                elif cmd[j] == ")":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            found.append(cmd[i + 2 : j])
            i = j
        elif quote == '"' and c == "`":
            end = cmd.find("`", i + 1)
            if end < 0:
                break
            found.append(cmd[i + 1 : end])
            i = end
        i += 1
    return found


def commands(cmd: str, depth: int = 0) -> list[Command]:
    segments = tokenize(cmd)
    out: list[Command] = []
    previous: Command | None = None

    for index, (tokens, sep) in enumerate(segments):
        i = 0
        wrapper = None
        while i < len(tokens) and (ASSIGNMENT.match(tokens[i]) or tokens[i] in WRAPPERS):
            if tokens[i] in WRAPPERS:
                wrapper = tokens[i]
                i += 1
                while i < len(tokens) and tokens[i].startswith("-"):
                    i += 2 if tokens[i] in WRAPPER_VALUE_FLAGS.get(wrapper, ()) else 1
                if wrapper == "timeout" and i < len(tokens):
                    i += 1
            else:
                i += 1

        words = tokens[i:]
        if not words and wrapper == "env":
            words = ["env"]
        if not words:
            previous = None
            continue

        words[0] = DIRNAME.sub("", words[0])
        command = Command(words, piped=sep == "|")
        if index > 0 and segments[index - 1][1] == "|":
            command.prev = previous
        previous = command
        out.append(command)

        match words:
            case [shell, "-c", script, *_] if shell in SHELLS and script and depth < MAX_DEPTH:
                out.extend(commands(script, depth + 1))
            case _:
                pass

    if depth < MAX_DEPTH:
        for inner in quoted_substitutions(strip_heredocs(cmd)):
            out.extend(commands(inner, depth + 1))
    return out


def git(command: list[str]) -> tuple[str | None, list[str]]:
    """Split a git command into its subcommand and the arguments after it."""
    i = 1
    while i < len(command) and command[i].startswith("-"):
        i += 2 if command[i] in GIT_OPTIONS_WITH_VALUE else 1
    return (command[i] if i < len(command) else None), command[i + 1 :]
