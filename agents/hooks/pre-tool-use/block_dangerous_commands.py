"""Block dangerous Bash commands before they run.

Accident guard for git and shell habits, not a security boundary: the nono sandbox enforces the filesystem limits.
Each rule matches one simple command (heredocs, quoted strings and shell separators are handled by lib/shell.py).
It blocks rm of the home directory, the current directory contents or a system directory, piping a download to a
shell, chmod 777, docker volume deletion, and the user's git rules (clean, reset --hard, discarding the tree,
add -A, --no-verify, force push to main).

Blocked commands are logged to ~/.claude/hooks-logs/.
"""

import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
from hooks import HookInput, log, run
from shell import Command, commands, git

HOME_TARGET = re.compile(r"(?:~|\$HOME|\$\{HOME\})(?:/\*?)?")
CWD_TARGET = re.compile(r"(?:\./?|\*|\./\*)")
ROOT_TARGET = re.compile(
    r"/(?:(?:Applications|Library|System|Users|Volumes|bin|boot|cores|dev|etc|home|lib|lib64|media|mnt|nix|opt|private"
    r"|proc|root|run|sbin|snap|srv|sys|tmp|usr|var)/?)?\*?"
)
DEFAULT_BRANCH_REF = re.compile(r"\+?(?:[^:]*:)?(?:refs/heads/)?(?:main|master)")
SHORT_FORCE = re.compile(r"-[a-zA-Z]*f[a-zA-Z]*")
SHELL_NAME = re.compile(r"(?:ba|z)?sh")
VALUE_FLAG = re.compile(r"-m|-F|-C|-c|--message|--file")
SHORT_FLAGS = re.compile(r"-[a-zA-Z]+")
NO_VERIFY_CLUSTER = re.compile(r"[^mFCctuS]*n")
BRANCHING = re.compile(r"-[bB]|--orphan")


@dataclass(frozen=True, slots=True)
class Pattern:
    id: str
    reason: str
    match: Callable[[Command], bool]


def git_args(c: Command, *subs: str) -> list[str] | None:
    """Return the arguments after the subcommand when `c` is `git <one of subs>`."""
    if c.words[0] != "git":
        return None
    sub, args = git(c.words)
    return args if sub in subs else None


def rm_targets(c: Command, target: re.Pattern[str]) -> bool:
    return c.words[0] == "rm" and any(target.fullmatch(a) for a in c.words[1:])


def force_push_main(c: Command) -> bool:
    args = git_args(c, "push")
    if args is None:
        return False
    forced = any(a == "--force" or a.startswith(("--force-with-lease", "+")) or SHORT_FORCE.fullmatch(a) for a in args)
    return forced and any(DEFAULT_BRANCH_REF.fullmatch(a) for a in args)


def discard_tree(c: Command) -> bool:
    if c.words[0] != "git":
        return False
    sub, args = git(c.words)
    if sub not in ("checkout", "restore"):
        return False
    staged_only = sub == "restore" and "--staged" in args and "--worktree" not in args
    branching = sub == "checkout" and any(BRANCHING.fullmatch(a) for a in args)
    return not staged_only and not branching and any(a in (".", ":/") for a in args)


def no_verify(c: Command) -> bool:
    if c.words[0] != "git":
        return False
    sub, args = git(c.words)
    if sub not in ("commit", "push"):
        return False
    # In a short-flag cluster, everything after a flag that takes a value is that value: -uno is -u no.
    flags = [a for i, a in enumerate(args) if i == 0 or not VALUE_FLAG.fullmatch(args[i - 1])]
    return any(
        a == "--no-verify" or (sub == "commit" and SHORT_FLAGS.fullmatch(a) and NO_VERIFY_CLUSTER.match(a[1:]))
        for a in flags
    )


def add_all(c: Command) -> bool:
    args = git_args(c, "add")
    if args is None or "-N" in args or "--intent-to-add" in args:
        return False
    paths = [a for a in args if not a.startswith("-")]
    return "." in paths or (any(a in ("-A", "--all") for a in args) and not paths)


PATTERNS = [
    Pattern("rm-home", "rm targeting home directory", lambda c: rm_targets(c, HOME_TARGET)),
    Pattern("rm-cwd", "rm deleting current directory contents", lambda c: rm_targets(c, CWD_TARGET)),
    Pattern("rm-root", "rm targeting / or a top-level system directory", lambda c: rm_targets(c, ROOT_TARGET)),
    Pattern(
        "curl-pipe-sh",
        "piping URL to shell (RCE risk)",
        lambda c: bool(SHELL_NAME.fullmatch(c.words[0])) and c.prev is not None and c.prev.words[0] in ("curl", "wget"),
    ),
    Pattern("git-force-main", "force push to main/master", force_push_main),
    Pattern(
        "git-reset-hard", "git reset --hard loses uncommitted work", lambda c: "--hard" in (git_args(c, "reset") or ())
    ),
    Pattern(
        "git-clean", "git clean deletes untracked files (never run it)", lambda c: git_args(c, "clean") is not None
    ),
    Pattern("git-discard-tree", "discards changes in the whole tree", discard_tree),
    Pattern("git-no-verify", "skipping git hooks (fix the hook failure instead)", no_verify),
    Pattern("git-add-all", "git add -A/. stages files you did not touch (stage by path)", add_all),
    Pattern("chmod-777", "chmod 777 is a security risk", lambda c: c.words[0] == "chmod" and "777" in c.words),
    Pattern(
        "docker-vol-rm",
        "docker volume deletion loses data",
        lambda c: c.words[:2] == ["docker", "volume"] and c.words[2:3] in (["rm"], ["prune"]),
    ),
]


def handle(data: HookInput) -> str | None:
    if data.get("tool_name") != "Bash":
        return None

    cmd = data.get("tool_input", {}).get("command", "")
    p = next((p for c in commands(cmd) for p in PATTERNS if p.match(c)), None)
    if p is None:
        return None

    log(
        level="BLOCKED",
        id=p.id,
        cmd=cmd,
        session_id=data.get("session_id"),
        cwd=data.get("cwd"),
        permission_mode=data.get("permission_mode"),
    )
    return f"⛔ [{p.id}] {p.reason}"


if __name__ == "__main__":
    run(handle)
