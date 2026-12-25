"""Stop Read, Edit, Write, Grep, Bash and apply_patch from touching secret files.

Accident guard, not a security boundary: it stops the agent from casually reading or copying secret files.
The nono sandbox is the boundary, so exfiltration and indirect readers (xargs, find -exec) are not covered.

It covers what nono leaves readable: .env files, private keys and secrets files inside projects, and bare
environment dumps. nono denies the credentials in the home directory. A file that matches git's HEAD can be read.

Blocked calls are logged to ~/.claude/hooks-logs/.
"""

import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
from hooks import HookInput, log, run
from shell import commands, git, tokenize


@dataclass(frozen=True, slots=True)
class Finding:
    id: str
    reason: str


@dataclass(frozen=True, slots=True)
class FileRule:
    id: str
    regex: re.Pattern[str]
    reason: str


@dataclass(frozen=True, slots=True)
class Kind:
    id: str
    label: str
    test: Callable[[str], bool]


@dataclass(frozen=True, slots=True)
class Verb:
    label: str
    kinds: list[Kind]


ALLOWLIST = [
    re.compile(r"\.env\.example$", re.IGNORECASE),
    re.compile(r"\.env\.sample$", re.IGNORECASE),
    re.compile(r"\.env\.template$", re.IGNORECASE),
    re.compile(r"\.env\.schema$", re.IGNORECASE),
    re.compile(r"\.env\.defaults$", re.IGNORECASE),
    re.compile(r"env\.example$", re.IGNORECASE),
    re.compile(r"example\.env$", re.IGNORECASE),
]

# What a committed file is exempt from. Copying, overwriting or deleting it stays blocked.
READ_VERBS = {"cat", "source"}
READ_TOOLS = {"Read", "Grep", "Edit"}

SENSITIVE_FILES = [
    FileRule("env-file", re.compile(r"(?:^|/)\.env(?:\.[^/]*)?$"), ".env file contains secrets"),
    FileRule("envrc", re.compile(r"(?:^|/)\.envrc$"), ".envrc (direnv) contains secrets"),
    FileRule("ssh-private-key", re.compile(r"(?:^|/)(id_rsa|id_ed25519|id_ecdsa|id_dsa)$"), "SSH private key"),
    FileRule("pem-key", re.compile(r"\.pem$", re.IGNORECASE), "PEM key file"),
    FileRule("key-file", re.compile(r"\.key$", re.IGNORECASE), "Key file"),
    FileRule("p12-key", re.compile(r"\.(p12|pfx)$", re.IGNORECASE), "PKCS12 key file"),
    FileRule("credentials-json", re.compile(r"(?:^|/)credentials\.json$", re.IGNORECASE), "Credentials file"),
    FileRule(
        "secrets-file",
        re.compile(r"(?:^|/)(secrets?|credentials?)\.(json|ya?ml|toml)$", re.IGNORECASE),
        "Secrets configuration file",
    ),
    FileRule("service-account", re.compile(r"service[_-]?account.*\.json$", re.IGNORECASE), "GCP service account key"),
    FileRule("npmrc", re.compile(r"(?:^|/)\.npmrc$"), ".npmrc may contain auth tokens"),
    FileRule("keystore", re.compile(r"\.(keystore|jks)$", re.IGNORECASE), "Java keystore"),
    FileRule("htpasswd", re.compile(r"(?:^|/)\.?htpasswd$"), "htpasswd contains hashed passwords"),
]

SENSITIVE_GLOBS = [
    FileRule("grep-glob-env", re.compile(r"^\*?\.env", re.IGNORECASE), "Grep glob targets .env files"),
    FileRule("grep-glob-pem", re.compile(r"^\*?\.pem$", re.IGNORECASE), "Grep glob targets PEM files"),
    FileRule("grep-glob-key", re.compile(r"^\*?\.key$", re.IGNORECASE), "Grep glob targets key files"),
    FileRule(
        "grep-glob-secrets", re.compile(r"^\*?(credentials|secrets)", re.IGNORECASE), "Grep glob targets secrets files"
    ),
]

ENV_FILE = re.compile(r"(?:^|/)[\w.*-]*\.env(?:[.*][\w.*-]*)?$", re.IGNORECASE)
SSH_KEY = re.compile(
    r"(?:^|/)id_(?:rsa|ed25519|ecdsa|dsa)$|\.key$",
    re.IGNORECASE,
)
SECRETS_NAME = re.compile(r"(?:credentials?|secrets?)\.(?:json|ya?ml|toml)", re.IGNORECASE)
PROC_ENVIRON = re.compile(r"/proc/[^/]*/environ")
SED_IN_PLACE = re.compile(r"-[a-zA-Z]*i|--in-place")
PATTERN_FLAG = re.compile(r"-e|--regexp|--expression")
ATTACHED_PATTERN = re.compile(r"-e.+|--regexp=.*|--expression=.*")
REDIRECT_PREFIX = re.compile(r"^[<>@]+")
PATH_SEPARATORS = re.compile(r"[{},=:]")
PATCH_FILE = re.compile(r"^\*\*\* (?:(?:Add|Update|Delete) File|Move to): (.+)$", re.MULTILINE)


def is_allowlisted(file_path: str) -> bool:
    return any(p.search(file_path) for p in ALLOWLIST)


KINDS = [
    Kind("env", ".env file", lambda p: bool(ENV_FILE.search(p)) and not is_allowlisted(p)),
    Kind("ssh-key", "private key", lambda p: bool(SSH_KEY.search(p))),
    Kind("secrets-file", "secrets file", lambda p: bool(SECRETS_NAME.search(p))),
]
KEY_KINDS = KINDS[:2]
VERBS = {
    "cat": Verb("Reading", KINDS),
    "source": Verb("Sourcing", KINDS[:1]),
    "cp": Verb("Copying", KEY_KINDS),
    "mv": Verb("Moving", KEY_KINDS),
    "rm": Verb("Deleting", KEY_KINDS),
    "truncate": Verb("Truncating", KEY_KINDS),
}

READERS = {
    "cat",
    "less",
    "more",
    "head",
    "tail",
    "bat",
    "batcat",
    "view",
    "nl",
    "tac",
    "awk",
    "gawk",
    "sed",
    "rg",
    "grep",
    "egrep",
    "fgrep",
    "ag",
    "ack",
    "cut",
    "sort",
    "uniq",
    "strings",
    "xxd",
    "od",
    "hexdump",
    "base64",
    "jq",
    "yq",
    "diff",
    "cmp",
}
GLOB_FLAG = re.compile(r"-[a-zA-Z]*g|--i?glob|--include")
DIRECTORY_CHANGES = {"cd", "pushd", "popd"}
GIT_READ_SUBS = {"show", "cat-file", "diff", "log", "blame"}
PATTERN_FIRST = {"rg", "grep", "egrep", "fgrep", "ag", "ack", "awk", "gawk", "sed", "jq", "yq"}

ACTIONS = {
    "Read": "read",
    "Edit": "modify",
    "Write": "write to",
    "Bash": "execute",
    "Grep": "search",
    "apply_patch": "patch",
}


def first_match(rules: list[FileRule], subject: str) -> Finding | None:
    for p in rules:
        if p.regex.search(subject):
            return Finding(p.id, p.reason)
    return None


def join(cwd: Path, path: str) -> Path:
    try:
        return cwd / Path(path).expanduser()
    except RuntimeError:  # `~name` with no such user, which the shell leaves as is
        return cwd / path


def is_committed(file_path: str, cwd: Path | None) -> bool:
    """Return whether the file's content is what git has in HEAD.

    Without `cwd`, a relative path can't be resolved, so it doesn't count as committed.
    """
    path = join(cwd or Path(), file_path)
    if cwd is None and not path.is_absolute():
        return False

    # A committed symlink can point at an uncommitted file.
    path = path.resolve()
    try:
        head = subprocess.run(
            ["git", "-C", str(path.parent), "cat-file", "blob", f"HEAD:./{path.name}"],
            capture_output=True,
            check=True,
            timeout=2,
        )
        return path.read_bytes() == head.stdout
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def check_file_path(file_path: str) -> Finding | None:
    if not file_path or is_allowlisted(file_path):
        return None
    return first_match(SENSITIVE_FILES, file_path)


def check_bash_command(cmd: str, cwd: Path | None) -> Finding | None:
    found = commands(cmd)
    base = cwd
    changes = sum(c.words[0] in DIRECTORY_CHANGES for c in found)
    if changes:
        # Only a leading `cd dir` surely applies to the rest: others can sit in a subshell or a skipped branch.
        base = None
        if cwd and changes == 1 and cmd.lstrip().startswith("cd "):
            match tokenize(cmd)[0]:
                case ([_, target, *_], "&&" | ";" | "\n") if not target.startswith("-"):
                    base = join(cwd, target)
                case _:
                    pass

    for c in found:
        name, args = c.words[0], c.words[1:]
        operands = [a for a in args if not a.startswith("-")]
        verb = None
        targets = args

        if (
            name in READERS
            and not (name == "sed" and any(SED_IN_PLACE.match(a) for a in args))
            and not (name == "rg" and "--files" in args)
        ):
            verb = "cat"
            if name in PATTERN_FIRST:
                pattern = next((i for i, a in enumerate(args) if PATTERN_FLAG.fullmatch(a)), None)
                if pattern is not None:
                    targets = [a for i, a in enumerate(args) if i != pattern + 1]
                elif any(ATTACHED_PATTERN.fullmatch(a) for a in args):
                    targets = operands
                else:
                    targets = operands[1:]
        elif name in {"source", "."}:
            verb = "source"
        elif name == "git" and git(c.words)[0] in GIT_READ_SUBS:
            verb = "cat"
            targets = [a for a in git(c.words)[1] if not a.startswith("HEAD:")]
        elif name in {"cp", "mv"}:
            verb = name
            targets = operands[:-1]
        elif name in {"rm", "truncate"}:
            verb = name
        elif name.startswith(">"):
            verb = "truncate"
            targets = [name, *args]

        if verb:
            # git can print other revisions of a file, and a glob matches files in any directory.
            globs = {value for flag, value in pairwise(args) if GLOB_FLAG.fullmatch(flag)}
            for target in targets:
                # A token can carry a path in several forms: `<.env`, `--file=.env`, `{.env,a}`, `HEAD:.env`.
                bare = REDIRECT_PREFIX.sub("", target)
                candidates = filter(None, [bare, *PATH_SEPARATORS.split(bare)])
                kind = next((k for path in candidates for k in VERBS[verb].kinds if k.test(path)), None)
                exempt = verb in READ_VERBS and name != "git" and target not in globs
                if kind and not (exempt and is_committed(bare, base)):
                    return Finding(f"{verb}-{kind.id}", f"{VERBS[verb].label} {kind.label}")

        if PROC_ENVIRON.search(name) or any(PROC_ENVIRON.search(a) for a in args):
            return Finding("proc-environ", "Reading process environment")

        bare_dump = not c.piped and (
            (name in {"printenv", "env"} and not operands)
            or (name == "set" and not args)
            or (name == "export" and all(a == "-p" for a in args))
        )
        if bare_dump:
            return Finding("env-dump", "Environment dump may expose secrets")
    return None


def handle(data: HookInput) -> str | None:
    tool_name = data.get("tool_name", "")
    if tool_name not in ACTIONS:
        return None

    arguments = data.get("tool_input", {})
    cwd = Path(data["cwd"]) if bool(data.get("cwd")) else None
    if tool_name == "apply_patch":
        paths = [m[1].strip() for m in PATCH_FILE.finditer(arguments.get("command", ""))]
        finding = next(filter(None, map(check_file_path, paths)), None)
    elif tool_name == "Bash":
        finding = check_bash_command(arguments.get("command", ""), cwd)
    else:
        file_path = arguments.get("path" if tool_name == "Grep" else "file_path", "")
        finding = check_file_path(file_path)
        if finding and tool_name in READ_TOOLS and is_committed(file_path, cwd):
            finding = None
        if finding is None and tool_name == "Grep":
            finding = first_match(SENSITIVE_GLOBS, arguments.get("glob", ""))
    if finding is None:
        return None

    log(
        hook="protect-secrets",
        level="BLOCKED",
        id=finding.id,
        tool=tool_name,
        target=arguments.get("file_path") or arguments.get("command", "")[:100],
        session_id=data.get("session_id"),
        cwd=data.get("cwd"),
        permission_mode=data.get("permission_mode"),
    )
    return f"🔐 [{finding.id}] Cannot {ACTIONS[tool_name]}: {finding.reason}"


if __name__ == "__main__":
    run(handle, hook="protect-secrets")
