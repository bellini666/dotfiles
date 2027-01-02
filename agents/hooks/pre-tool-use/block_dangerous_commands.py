"""Block dangerous Bash commands before they run.

Accident guard for git and shell habits, not a security boundary: the nono sandbox enforces the filesystem limits.
Each rule matches one simple command (heredocs, quoted strings and shell separators are handled by lib/shell.py).
It blocks:

- rm or an unfiltered find deletion of the home, current, parent or a system directory, and rm of .git
- running a download as code, chmod 777 and docker volume deletion
- git commands that lose work: clean, reset --hard, discarding the tree, dropping stashes, forced worktree removal
  outside a session scratchpad, pruning history
- force pushes to main/master, to every branch or without a named branch, and deleting main/master
- staging everything outside a throwaway repo in a session scratchpad, and skipping git hooks
- deleting repos, releases or API resources with gh and glab, and merging past branch protection

Commands inside script files and aliases are not seen. Blocked commands are logged to ~/.claude/hooks-logs/.
"""

import os
import re
import sys
from collections.abc import Callable, Collection
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
from hooks import HookInput, log, run
from shell import MAX_DEPTH, SHELLS, Command, commands, git, shell_args, substitutions

HOME_TARGET = re.compile(r"(?:~|\$HOME|\$\{HOME\}|/(?:Users|home)/[^/]+)(?:/\*?)?")
CWD_TARGET = re.compile(r"(?:\*|(?:\.|\.\.(?:/\.\.)*|\$PWD|\$\{PWD\}|\$\(pwd\)|`pwd`)(?:/\*?)?)")
GIT_DIR_TARGET = re.compile(r"(?:.*/)?\.git/?\*?")
ROOT_TARGET = re.compile(
    r"/(?:(?:Applications|Library|System|Users|Volumes|bin|boot|cores|dev|etc|home|lib|lib64|media|mnt|nix|opt|private"
    r"|proc|root|run|sbin|snap|srv|sys|tmp|usr|var)/?)?\*?"
)
WIDE_TARGETS = (HOME_TARGET, CWD_TARGET, ROOT_TARGET)
REDIRECT = re.compile(r"\d*[<>](?!\().*", re.DOTALL)
DOWNLOADERS = {"curl", "wget"}
INPUT_REDIRECT = re.compile(r"0?<+(?!\()(.*)", re.DOTALL)
PYTHON = re.compile(r"python[\d.]*")
PYTHON_CODE_FLAG = re.compile(r"-[bBdEiIOPqRsSuvx]*[cm](.*)", re.DOTALL)

DEFAULT_BRANCH_REF = re.compile(r"\+?(?:.*:)?(?:refs/heads/)?(?:main|master)", re.DOTALL)
DELETE_DEFAULT_BRANCH_REF = re.compile(r"\+?:(?:refs/heads/)?(?:main|master)")
# HEAD, @ and a command substitution push whatever branch is checked out, and : pushes every matching one.
UNNAMED_REF = re.compile(r"\+?(?:.*:)?(?:refs/heads/)?(?:HEAD|@|\$\(.*\)|`.*`)?", re.DOTALL)
SHORT_FORCE = re.compile(r"-[a-zA-Z]*f[a-zA-Z]*")
PUSH_VALUE_FLAGS = {"-o", "--push-option", "--receive-pack", "--exec"}
WHOLE_TREE = {".", "./", ":/", "*", "./*"}
COMMIT_VALUE_FLAG = re.compile(r"-[^-mFCctuS\s]*[mFCct]|--(?:message|file|trailer|author|date|template)")
BRANCHING = re.compile(r"-[bB]|--orphan")
CHECKOUT_FORCE = re.compile(r"--force|-[^-bB]*f.*")
SWITCH_FORCE = re.compile(r"--force|--discard-changes|-[^-cC]*f.*")
RESTORE_STAGED = re.compile(r"--staged|-[^-s]*S.*")
RESTORE_WORKTREE = re.compile(r"--worktree|-[^-s]*W.*")
SHELL_EXPANSION = re.compile(r"[$`*?\[{]")
ADD_ALL = re.compile(r"--all|--update|-[a-zA-Z]*[Au][a-zA-Z]*")

FIND_OPTION = re.compile(r"-[EHLPXdsx]+")
FIND_EXEC = ("-exec", "-execdir", "-ok", "-okdir")
FIND_FILTER = re.compile(
    r"-(?:i?name|i?path|i?wholename|i?regex|i?lname|newer.*|[amcB](?:time|min)|size|empty|samefile|inum)"
)
FORGE_DELETE = [["repo", "delete"], ["release", "delete"]]
API_DELETE = re.compile(r"(?:-[a-zA-Z]*X=?|--method=)DELETE", re.IGNORECASE)
API_METHOD_FLAG = re.compile(r"-[a-zA-Z]*X|--method")
DOCKER_VALUE_FLAGS = {
    "-c",
    "--context",
    "-H",
    "--host",
    "--config",
    "-l",
    "--log-level",
    "-f",
    "--file",
    "-p",
    "--project-name",
    "--project-directory",
    "--profile",
    "--env-file",
    "--ansi",
    "--parallel",
    "--progress",
}
VOLUMES_FLAG = re.compile(r"--volumes|-[a-zA-Z]*v[a-zA-Z]*")
WORLD_WRITABLE = re.compile(r"0?777|a[+=]rwx")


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


def without_redirects(args: list[str]) -> list[str]:
    out = []
    skip = False
    for a in args:
        if skip:
            skip = False
        elif REDIRECT.fullmatch(a):
            skip = a[-1] in "<>"
        else:
            out.append(a)
    return out


def operands(args: list[str], value_flags: Collection[str] = ()) -> list[str]:
    """Return the arguments that are not flags, flag values or redirections."""
    out = []
    skip = False
    for a in without_redirects(args):
        if skip:
            skip = False
        elif a in value_flags:
            skip = True
        elif not a.startswith("-"):
            out.append(a)
    return out


def rm_targets(c: Command, target: re.Pattern[str]) -> bool:
    return c.words[0] == "rm" and any(target.fullmatch(a) for a in c.words[1:])


def find_delete(c: Command) -> bool:
    if c.words[0] != "find":
        return False

    args = c.words[1:]
    while args and FIND_OPTION.fullmatch(args[0]):
        args = args[1:]
    end = next((i for i, a in enumerate(args) if a.startswith(("-", "(", "!"))), len(args))
    paths, expression = args[:end] or ["."], args[end:]
    if not any(t.fullmatch(p) for p in paths for t in WIDE_TARGETS):
        return False

    # find evaluates left to right, so only a filter before the deletion, in the same -o branch, limits it.
    # Each open group keeps whether a filter applied before it, whether all its -o branches had one, and its negation.
    groups: list[tuple[bool, bool, bool]] = []
    before, all_branches, filtered, negated = False, True, False, False
    i = 0
    while i < len(expression):
        a = expression[i]
        value = expression[i + 1] if i + 1 < len(expression) else ""
        i += 1
        if a in ("!", "-not"):
            negated = not negated
            continue
        if a == "(":
            groups.append((before, all_branches, negated))
            before, all_branches = filtered, True
        elif a == ")" and groups:
            group_filters = all_branches and filtered
            outer = before
            before, all_branches, group_negated = groups.pop()
            filtered = outer or (group_filters and not group_negated)
        elif a in ("-o", "-or", ","):
            all_branches = all_branches and filtered
            filtered = before
        elif a == "-delete" or (a in FIND_EXEC and Path(value).name == "rm"):
            if not filtered:
                return True
        elif a in FIND_EXEC:
            while i < len(expression) and expression[i] not in (";", "+"):
                i += 1
        elif FIND_FILTER.fullmatch(a) or (a in ("-type", "-xtype") and not set(value) & {"f", "d"}):
            # A negated filter keeps a few files and deletes the rest.
            filtered = filtered or not negated
            i += a != "-empty"
        negated = False
    return False


def is_download(word: str) -> bool:
    """Tell whether the word starts with a $(...), <(...) or backtick substitution that runs curl or wget."""
    if not word.startswith(("$(", "<(", "`")):
        return False
    # MAX_DEPTH leaves out nested substitutions: in $(x=$(curl ...)) the download is only stored.
    inner = [c for body in substitutions(word)[:1] for c in commands(body, MAX_DEPTH)[:1]]
    return any(c.words[0] in DOWNLOADERS for c in inner)


def runs_download(c: Command) -> bool:
    name = c.words[0]
    # $(curl ...) in command position, which is also how eval and bash -c "$(curl ...)" scripts parse.
    if is_download(name):
        return True

    args = without_redirects(c.words[1:])
    if name in ("source", "."):
        if not args:
            return False
    elif name in SHELLS:
        letters, args = shell_args([name, *args])
        if "c" in letters:
            return False
        if "s" in letters:
            args = []
    elif PYTHON.fullmatch(name):
        while args and args[0].startswith("-") and args[0] != "-":
            code = PYTHON_CODE_FLAG.fullmatch(args[0])
            if code:
                return is_download(code[1] or "".join(args[1:2]))
            args = args[2 if args[0] in ("-X", "-W") else 1 :]
    else:
        return False

    if args and args[0] not in ("-", "/dev/stdin"):
        return is_download(args[0])

    for word, following in pairwise([*c.words, ""]):
        stdin = INPUT_REDIRECT.fullmatch(word)
        if stdin:
            return is_download(stdin[1] or following)
    source = c.prev
    while source is not None and source.words[0] not in DOWNLOADERS:
        source = source.prev
    return source is not None


def push_forced(args: list[str]) -> bool:
    return any(a == "--force" or a.startswith(("--force-with-lease", "+")) or SHORT_FORCE.fullmatch(a) for a in args)


def push_all(c: Command) -> bool:
    args = git_args(c, "push") or []
    return "--mirror" in args or (push_forced(args) and ("--all" in args or "--branches" in args))


def delete_main(c: Command) -> bool:
    args = git_args(c, "push") or []
    refs = operands(args, PUSH_VALUE_FLAGS)
    deleting = "--delete" in args or "-d" in args
    return any(DELETE_DEFAULT_BRANCH_REF.fullmatch(r) or (deleting and DEFAULT_BRANCH_REF.fullmatch(r)) for r in refs)


def force_push_main(c: Command) -> bool:
    args = git_args(c, "push") or []
    return push_forced(args) and any(DEFAULT_BRANCH_REF.fullmatch(a) for a in args)


def force_push_unnamed(c: Command) -> bool:
    args = git_args(c, "push") or []
    refs = operands(args, PUSH_VALUE_FLAGS)[1:]
    return push_forced(args) and (not refs or any(UNNAMED_REF.fullmatch(r) for r in refs))


def discard_tree(c: Command) -> bool:
    if c.words[0] != "git":
        return False
    sub, args = git(c.words)
    if sub == "switch":
        return any(SWITCH_FORCE.fullmatch(a) for a in args)
    if sub == "checkout":
        # With paths after --, checkout -f touches only those.
        if "--" not in args[:-1] and any(CHECKOUT_FORCE.fullmatch(a) for a in args):
            return True
        excluded = any(BRANCHING.fullmatch(a) for a in args)
    elif sub == "restore":
        excluded = any(RESTORE_STAGED.fullmatch(a) for a in args) and not any(
            RESTORE_WORKTREE.fullmatch(a) for a in args
        )
    else:
        return False
    return not excluded and any(a in WHOLE_TREE for a in args)


def commit_flag(args: list[str], long: str, letter: str) -> bool:
    # In a short-flag cluster, everything after a flag that takes a value is that value: -uno is -u no.
    cluster = re.compile(rf"-[^-mFCctuS\s]*{letter}")
    return any(
        a == long or cluster.match(a)
        for i, a in enumerate(args)
        if i == 0 or not COMMIT_VALUE_FLAG.fullmatch(args[i - 1])
    )


def no_verify(c: Command) -> bool:
    commit = git_args(c, "commit")
    if commit is not None:
        return commit_flag(commit, "--no-verify", "n")
    return "--no-verify" in (git_args(c, "push") or ())


def hooks_bypass(c: Command) -> bool:
    config = git_args(c, "config")
    if config is not None:
        keys = [a.lower() for a in operands(config)]
        return "core.hookspath" in keys[:-1]
    args = git_args(c, "commit", "push")
    if args is None:
        return False
    git_options = c.words[1 : -len(args) - 1]
    return (
        any(w.lower().startswith("core.hookspath=") for w in git_options)
        or c.env.get("HUSKY") == "0"
        or bool(c.env.get("SKIP") or c.env.get("PREK_SKIP"))
    )


def in_scratchpad(path: str) -> bool:
    """Tell whether a literal absolute path is inside a session scratchpad."""
    sessions = (Path.home() / f".cache/claude/claude-{os.getuid()}/s").resolve()
    inside = re.compile(rf"{re.escape(str(sessions))}/[^/]+/scratchpad/.+", re.DOTALL)
    return (
        path.startswith("/") and not SHELL_EXPANSION.search(path) and bool(inside.fullmatch(str(Path(path).resolve())))
    )


def in_throwaway_repo(c: Command) -> bool:
    """Tell whether `c` is `git -C <path> add` or `commit` in a repo that lives in a session scratchpad."""
    match c.words:
        case ["git", "-C", path, "add" | "commit", *_] if in_scratchpad(path):
            repo = Path(path).resolve()
            # In a linked worktree .git is a file, and the commits go to a branch of the real repo.
            return not any((d / ".git").is_file() for d in (repo, *repo.parents))
        case _:
            return False


def add_all(c: Command) -> bool:
    args = git_args(c, "add")
    if args is None or "-N" in args or "--intent-to-add" in args or in_throwaway_repo(c):
        return False
    paths = operands(args)
    return any(p in WHOLE_TREE for p in paths) or (any(ADD_ALL.fullmatch(a) for a in args) and not paths)


def prune_history(c: Command) -> bool:
    reflog = git_args(c, "reflog") or []
    gc = git_args(c, "gc") or []
    return reflog[:1] in (["expire"], ["delete"]) or "--prune=now" in gc or "--prune=all" in gc


def worktree_force(c: Command) -> bool:
    args = git_args(c, "worktree") or []
    if args[:1] != ["remove"] or not any(a == "--force" or SHORT_FORCE.fullmatch(a) for a in args):
        return False

    paths = operands(args[1:])
    return not paths or not all(in_scratchpad(path) for path in paths)


def forge_delete(c: Command) -> bool:
    if c.words[0] not in ("gh", "glab"):
        return False
    args = c.words[1:]
    if "--help" in args or "-h" in args:
        return False
    sub = operands(args, {"-R", "--repo"})[:2]
    if sub[:1] == ["api"]:
        return any(API_DELETE.fullmatch(a) for a in args) or any(
            API_METHOD_FLAG.fullmatch(flag) and value.upper() == "DELETE" for flag, value in pairwise(args)
        )
    return (
        sub in FORGE_DELETE
        or (c.words[0] == "glab" and sub == ["project", "delete"])
        or (sub == ["pr", "merge"] and "--admin" in args)
    )


def docker_volumes(c: Command) -> bool:
    if c.words[0] not in ("docker", "docker-compose"):
        return False
    args = c.words[1:]
    sub = operands(args, DOCKER_VALUE_FLAGS)
    if c.words[0] == "docker-compose":
        sub = ["compose", *sub]
    match sub[:2]:
        case ["volume", "rm" | "prune"]:
            return True
        case ["compose", "down"]:
            return any(VOLUMES_FLAG.fullmatch(a) for a in args)
        case ["system", "prune"]:
            return "--volumes" in args
        case _:
            return False


PATTERNS = [
    Pattern("rm-home", "rm targeting a home directory", lambda c: rm_targets(c, HOME_TARGET)),
    Pattern("rm-cwd", "rm deleting the current or parent directory", lambda c: rm_targets(c, CWD_TARGET)),
    Pattern("rm-git-dir", "rm of .git loses the local history", lambda c: rm_targets(c, GIT_DIR_TARGET)),
    Pattern("rm-root", "rm targeting / or a top-level system directory", lambda c: rm_targets(c, ROOT_TARGET)),
    Pattern("find-delete", "find deleting a whole directory tree (add a -name, -path or age filter)", find_delete),
    Pattern("curl-pipe-sh", "running a download as code (RCE risk)", runs_download),
    Pattern("git-push-all", "push that overwrites every remote branch", push_all),
    Pattern("git-delete-main", "deletes main/master on the remote", delete_main),
    Pattern("git-force-main", "force push to main/master", force_push_main),
    Pattern(
        "git-force-unnamed",
        "force push without a named branch (use git push --force-with-lease origin <branch>)",
        force_push_unnamed,
    ),
    Pattern(
        "git-reset-hard", "git reset --hard loses uncommitted work", lambda c: "--hard" in (git_args(c, "reset") or ())
    ),
    Pattern(
        "git-clean", "git clean deletes untracked files (never run it)", lambda c: git_args(c, "clean") is not None
    ),
    Pattern("git-discard-tree", "discards changes in the whole tree", discard_tree),
    Pattern(
        "git-stash-drop",
        "deletes stashed work",
        lambda c: (git_args(c, "stash") or [])[:1] in (["drop"], ["clear"]),
    ),
    Pattern(
        "git-worktree-force",
        "deletes a worktree with its uncommitted work (ask the user to run it; only a literal absolute path inside a"
        " session scratchpad is allowed)",
        worktree_force,
    ),
    Pattern("git-prune-history", "deletes the history that recovers lost commits", prune_history),
    Pattern("git-no-verify", "skipping git hooks (fix the hook failure instead)", no_verify),
    Pattern("git-hooks-bypass", "disabling git hooks (fix the hook failure instead)", hooks_bypass),
    Pattern(
        "git-add-all",
        "git add -A/-u/. stages files you did not touch (stage by path; in a throwaway scratchpad repo, use"
        " git -C <literal absolute path> add .)",
        add_all,
    ),
    Pattern(
        "git-commit-all",
        "git commit -a stages files you did not touch (stage by path; in a throwaway scratchpad repo, use"
        " git -C <literal absolute path> commit -a)",
        lambda c: commit_flag(git_args(c, "commit") or [], "--all", "a") and not in_throwaway_repo(c),
    ),
    Pattern("forge-delete", "deletes a remote resource or merges past branch protection", forge_delete),
    Pattern(
        "chmod-777",
        "chmod 777 is a security risk",
        lambda c: c.words[0] == "chmod" and any(WORLD_WRITABLE.fullmatch(a) for a in c.words[1:]),
    ),
    Pattern("docker-vol-rm", "docker volume deletion loses data", docker_volumes),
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
