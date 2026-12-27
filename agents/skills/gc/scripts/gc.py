"""Delete stale Claude Code temp files, and collect what the gc skill reviews.

  scan             list what `clean` would delete and what it keeps, without deleting
  clean            delete the stale entries
  delete PATH...   delete entries that `scan` or `clean` listed under "Ask first"
  backup           copy the memory directories of this Claude home, keeping the newest 3 copies
  memory           list the memory files and the index problems of each directory
  evidence         print recent hook blocks, skill usage and user prompts

An entry is stale 15 days after its files last changed and, when it belongs to a session, after that session was last
used. A session is matched to its scratchpad by the path in its transcript. Entries of open sessions are always kept.
Loose temp files don't record an owner, so they are also kept when they changed after the oldest open session started.
Stale entries are deleted, unless a git checkout in them holds work that may exist nowhere else.

A session's entry idle for 3 days loses its rebuildable directories first: virtualenvs, node_modules and tagged caches.
"""

import argparse
import contextlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal

DAY = 86400
HOME = Path.home()
CONFIG = Path(os.environ.get("CLAUDE_CONFIG_DIR") or HOME / ".claude")
# Every Claude home shares the temp directories, so sessions from all of them count as open.
CONFIGS = {HOME / ".claude", HOME / "dev/sc/.claude", CONFIG}
OLD_ROOT = HOME / f".claude/tmp/claude-{os.getuid()}"
NEW_ROOT = HOME / f".cache/claude/claude-{os.getuid()}"
ROOTS = (OLD_ROOT, NEW_ROOT)
STALE_AGE = 15 * DAY
REBUILDABLE_AGE = 3 * DAY
CACHE_TAG = "CACHEDIR.TAG"
# A virtualenv created inside a project directory has other names next to these, and is kept.
VENV_NAMES = {"bin", "etc", "include", "lib", "lib64", "share", "pyvenv.cfg", ".gitignore", ".lock", CACHE_TAG}
# Claude Code's own directories, shared by the sessions that use the root.
SHARED = {"bash-edit-diff", "bundled-skills"}
# Large by nature and managed by Claude Code or by `clean`.
EXPECTED_LARGE = {"file-history", "plugins", "projects", "skills", "tmp"}
KIB = 1024
LARGE = 100 * KIB**2
# Loose directories where test suites leave `git init` repos.
FIXTURES = ("gc-test-", "hooks-home-", "lint-prose-", "pytest-of-")
EVIDENCE_DAYS = 30
KEPT_BACKUPS = 3

DECLARED = re.compile(rb"Scratchpad directory: \S*/([\w-]+)/scratchpad")
MENTIONED = re.compile(rb"/s/(\d{12})/scratchpad")
INDEX_LINK = re.compile(r"\]\(([^)#]+\.md)\)")

type State = Literal["stale", "open", "recent", "unsaved"]


@dataclass(frozen=True, slots=True)
class Session:
    id: str
    started: float
    scratchpads: frozenset[str]


@dataclass(frozen=True, slots=True)
class Entry:
    root: Path
    path: Path
    kind: Literal["scratchpad", "session", "loose"]
    error: str | None = None


@dataclass(slots=True)
class Tree:
    size: int = 0
    newest: float = 0
    repos: list[Path] = field(default_factory=list)
    rebuildable: dict[Path, int] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Result:
    entry: Entry
    state: State
    size: int = 0
    notes: tuple[str, ...] = ()
    rebuildable: dict[Path, int] = field(default_factory=dict)
    error: str | None = None


def alive(pid: int, socket_path: str | None) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        pass
    except PermissionError:
        return True
    else:
        return True

    if socket_path is None:
        return False
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(2)
        try:
            s.connect(socket_path)
        except (ConnectionRefusedError, FileNotFoundError):
            return False
        except OSError:
            return True
    return True


transcripts: dict[tuple[Path, int], frozenset[str]] = {}


def scratchpad_ids(transcript: Path) -> frozenset[str]:
    """Return the scratchpad ids the session declared, or every id it mentions when it declared none."""
    key = (transcript, transcript.stat().st_size)
    if key not in transcripts:
        declared: set[str] = set()
        mentioned: set[str] = set()
        with transcript.open("rb") as f:
            for line in f:
                if b"/scratchpad" in line:
                    declared.update(m.decode() for m in DECLARED.findall(line))
                    mentioned.update(m.decode() for m in MENTIONED.findall(line))
        transcripts[key] = frozenset(declared or mentioned)
    return transcripts[key]


def recently_used() -> dict[str, float]:
    """Return when each session and scratchpad id was last used, for sessions within the age limit in every Claude home.

    A denied read raises, because skipping the transcript would make its session look unused.
    """
    cutoff = time.time() - STALE_AGE
    used: dict[str, float] = {}
    for config in CONFIGS:
        try:
            projects = [e.path for e in os.scandir(config / "projects") if e.is_dir()]
        except FileNotFoundError:
            continue
        for project in projects:
            for file in os.scandir(project):
                if file.name.endswith(".jsonl") and (last := file.stat().st_mtime) >= cutoff:
                    transcript = Path(file.path)
                    for name in {transcript.stem} | scratchpad_ids(transcript):
                        used[name] = max(last, used.get(name, 0))
    return used


def open_sessions() -> list[Session]:
    """Return the running sessions of every Claude home, failing when one can't be read.

    Only a missing directory means "no sessions": treating a denied read the same way would delete live scratchpads.
    """
    sessions = []
    for config in CONFIGS:
        try:
            files = [Path(e.path) for e in os.scandir(config / "sessions") if e.name.endswith(".json")]
        except FileNotFoundError:
            continue
        for file in files:
            try:
                data = json.loads(file.read_text(encoding="utf-8"))
            except FileNotFoundError:
                continue
            if not alive(data["pid"], data.get("messagingSocketPath")):
                continue

            ids: set[str] = set()
            for transcript in (config / "projects").glob(f"*/{data['sessionId']}.jsonl"):
                ids |= scratchpad_ids(transcript)
            sessions.append(Session(data["sessionId"], data["startedAt"] / 1000, frozenset(ids)))
    return sessions


def usable(root: Path) -> bool:
    return root.is_dir() and not root.is_symlink()


def entries() -> Iterator[Entry]:
    for root in ROOTS:
        if not usable(root):
            continue
        for child in root.iterdir():
            if child.is_symlink() or not child.is_dir() or not (child.name == "s" or child.name.startswith("-")):
                yield Entry(root, child, "loose")
                continue
            kind = "scratchpad" if child.name == "s" else "session"
            try:
                grandchildren = list(child.iterdir())
            except OSError as e:
                yield Entry(root, child, "loose", str(e))
                continue
            for grandchild in grandchildren:
                yield Entry(root, grandchild, kind)


def in_use(entry: Entry, sessions: list[Session]) -> bool:
    name = entry.path.name
    if entry.kind == "session":
        return any(s.id == name for s in sessions)
    if entry.kind == "scratchpad":
        if any(name in s.scratchpads for s in sessions):
            return True
        # A session without a transcript yet can only own a scratchpad created after it started.
        unknown = [s.started for s in sessions if not s.scratchpads]
        return bool(unknown) and entry.path.lstat().st_mtime >= min(unknown) - 60
    if name not in SHARED:
        return False
    return entry.root == NEW_ROOT or any(
        not s.scratchpads or any((entry.root / "s" / i).exists() for i in s.scratchpads) for s in sessions
    )


def is_recent(
    entry: Entry, newest: float, sessions: list[Session], used: dict[str, float], age: float = STALE_AGE
) -> bool:
    cutoff = time.time() - age
    if entry.kind == "loose":
        cutoff = min([cutoff, *(s.started for s in sessions)])
    else:
        newest = max(newest, used.get(entry.path.name, 0))
    return newest >= cutoff


def is_rebuildable(directory: Path, names: set[str]) -> bool:
    if "pyvenv.cfg" in names:
        return names <= VENV_NAMES
    return directory.name == "node_modules" or CACHE_TAG in names


def measure(path: Path) -> Tree:
    """Walk `path` without following symlinks.

    Changes inside .git don't count as recent, because any `git status` rewrites the index.
    """
    stat = path.lstat()
    tree = Tree(stat.st_blocks * 512, stat.st_mtime)
    if path.is_symlink() or not path.is_dir():
        return tree

    top = {path, path / "scratchpad"}
    stack: list[tuple[str, bool, bool, Path | None]] = [(str(path), False, False, None)]
    while stack:
        directory, in_git, in_dependencies, rebuildable = stack.pop()
        try:
            children = list(os.scandir(directory))
        except FileNotFoundError:
            continue
        names = {c.name for c in children}
        bare = not in_git and {"HEAD", "objects", "refs"} <= names
        if (bare or ".git" in names) and not in_dependencies:
            tree.repos.append(Path(directory))
        current = Path(directory)
        if rebuildable is None and not in_git and current not in top and is_rebuildable(current, names):
            rebuildable = current
            tree.rebuildable[current] = 0
        for child in children:
            child_in_git = in_git or child.name == ".git"
            try:
                stat = child.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            tree.size += stat.st_blocks * 512
            if rebuildable is not None:
                tree.rebuildable[rebuildable] += stat.st_blocks * 512
            if not child_in_git:
                tree.newest = max(tree.newest, stat.st_mtime)
            if child.is_dir(follow_symlinks=False):
                dependencies = in_dependencies or child.name in {"node_modules", ".venv"}
                stack.append((child.path, child_in_git, dependencies, rebuildable))
    for directory in [d for d in tree.rebuildable if any(r.is_relative_to(d) for r in tree.repos)]:
        del tree.rebuildable[directory]
    return tree


def git(repo: Path, *args: str) -> str:
    # An inherited GIT_DIR or GIT_WORK_TREE would point every check at another repo.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(
        ["git", "-c", "core.fsmonitor=false", "-C", repo, *args],
        capture_output=True,
        text=True,
        errors="replace",
        check=True,
        timeout=60,
        env={**env, "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_LAZY_FETCH": "1"},
    ).stdout.strip()


def classify(entry: Entry, sessions: list[Session], used: dict[str, float]) -> Result:
    if entry.error is not None:
        return Result(entry, "recent", error=entry.error)

    try:
        if in_use(entry, sessions):
            return Result(entry, "open")
        tree = measure(entry.path)
    except OSError as e:
        return Result(entry, "recent", error=str(e))
    if is_recent(entry, tree.newest, sessions, used):
        idle = entry.kind != "loose" and not is_recent(entry, tree.newest, sessions, used, REBUILDABLE_AGE)
        return Result(entry, "recent", tree.size, rebuildable=tree.rebuildable if idle else {})

    notes = []
    for repo in tree.repos:
        try:
            remotes = git(repo, "remote")
            if not remotes and entry.kind == "loose" and entry.path.name.startswith(FIXTURES):
                continue
            config = git(repo, "config", "--show-scope", "--list").splitlines()
            if any(line.startswith(("local\tfilter.", "worktree\tfilter.")) for line in config):
                # `git status` would run them, and the checkout may come from a downloaded archive.
                notes.append(f"{repo}: not checked, its git config defines filter commands")
                continue

            changed = 0
            # A checkout can be left with core.bare=true, and a git directory doesn't have to be called .git.
            if (repo / ".git").exists() or git(repo, "rev-parse", "--is-bare-repository") == "false":
                status = git(repo, "status", "--porcelain", "--untracked-files=normal", "--ignore-submodules=all")
                changed = len(status.splitlines())
            common = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
            commits = tagged = 0
            if git(repo, "rev-list", "-n1", "--all"):
                if common.is_relative_to(entry.path.resolve()):
                    revisions = ["HEAD", "--branches", "--glob=refs/stash*", "--not", "--remotes"]
                    tagged = int(git(repo, "rev-list", "--count", "--tags", "--not", *revisions[:-2], "--remotes"))
                else:
                    # A worktree of a repo elsewhere: its branches survive there, only a detached HEAD is lost.
                    revisions = ["HEAD", "--not", "--branches", "--tags", "--remotes"]
                commits = int(git(repo, "rev-list", "--count", *revisions))
        except subprocess.CalledProcessError as e:
            notes.append(f"{repo}: git state unreadable, {e.stderr.strip()}")
            continue
        except (subprocess.SubprocessError, OSError, ValueError) as e:
            notes.append(f"{repo}: git state unreadable, {e}")
            continue
        if changed or commits or tagged:
            where = "" if remotes else ", no remote"
            tags = f", {tagged} commits only on tags" if tagged else ""
            notes.append(f"{repo}: {changed} changed files, {commits} commits not on a remote{tags}{where}")
    return Result(entry, "unsaved" if notes else "stale", tree.size, tuple(notes))


def remove(path: Path) -> None:
    if path.is_symlink() or not path.is_dir():
        path.unlink(missing_ok=True)
        return

    def make_writable(_function: Callable[..., object], name: str, error: BaseException) -> None:
        if isinstance(error, FileNotFoundError):
            return
        target = Path(name)
        if not isinstance(error, PermissionError) or target in retried:
            raise error
        retried.add(target)
        if target != path:
            target.parent.chmod(0o700)
        if target.is_dir() and not target.is_symlink():
            target.chmod(0o700)
            shutil.rmtree(target, onexc=make_writable)
        else:
            target.unlink(missing_ok=True)

    retried: set[Path] = set()
    shutil.rmtree(path, onexc=make_writable)


def clean_entry(entry: Entry, sessions: list[Session], used: dict[str, float]) -> Result:
    result = classify(entry, sessions, used)
    if result.state != "stale" and not result.rebuildable:
        return result
    try:
        # Classifying a large tree takes a while, and a session may have been resumed or written to it since.
        sessions = open_sessions()
        if in_use(entry, sessions):
            return Result(entry, "open")
        age = STALE_AGE if result.state == "stale" else REBUILDABLE_AGE
        if is_recent(entry, measure(entry.path).newest, sessions, used, age):
            return Result(entry, "recent", result.size)
        if result.state == "stale":
            remove(entry.path)
        for directory in result.rebuildable:
            # Deleting a child updates the parent's time, which would restart the entry's 15 days.
            parent = directory.parent.stat()
            remove(directory)
            os.utime(directory.parent, ns=(parent.st_atime_ns, parent.st_mtime_ns))
    except (OSError, ValueError) as e:
        return replace(result, error=str(e))
    return result


def human(size: float) -> str:
    for unit in ("B", "K", "M"):
        if size < KIB:
            return f"{size:.0f}{unit}"
        size /= KIB
    return f"{size:.1f}G"


def large_directories() -> tuple[list[tuple[Path, int]], list[str]]:
    """Return the unexpected large directories directly inside the current Claude home, and the read errors."""
    found = []
    errors = []
    for child in CONFIG.iterdir():
        if child.is_symlink() or not child.is_dir() or child.name in EXPECTED_LARGE:
            continue
        try:
            size = measure(child).size
        except OSError as e:
            errors.append(f"{child}: {e}")
            continue
        if size >= LARGE:
            found.append((child, size))
    return found, errors


def sweep(*, delete: bool) -> None:
    sessions = open_sessions()
    used = recently_used()
    listed = list(entries())
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda e: (clean_entry if delete else classify)(e, sessions, used), listed))

    print(f"{len(sessions)} open sessions")
    labels = {
        "stale": "deleted" if delete else "would delete",
        "open": "kept, open session",
        "recent": "kept, used or changed in the last 15 days",
    }
    for root in ROOTS:
        print(f"\n{root}")
        for state, label in labels.items():
            group = [r for r in results if r.entry.root == root and r.state == state and r.error is None]
            if group:
                size = "" if state == "open" else f", {human(sum(r.size for r in group))}"
                print(f"  {label}: {len(group)}{size}")
                for r in sorted(group, key=lambda r: -r.size)[:3] if state != "open" else []:
                    print(f"    {human(r.size)} {r.entry.path}")
        cleared = [size for r in results if r.entry.root == root and r.error is None for size in r.rebuildable.values()]
        if cleared:
            label = "deleted" if delete else "would delete"
            print(f"  {label} inside kept entries, rebuildable: {len(cleared)}, {human(sum(cleared))}")

    print("\nAsk first:")
    for r in sorted((r for r in results if r.state == "unsaved"), key=lambda r: -r.size):
        print(f"  {human(r.size)} {r.entry.path}")
        for note in r.notes:
            print(f"    {note}")
    large, errors = large_directories()
    for path, size in large:
        print(f"  {human(size)} {path}\n    not a directory Claude Code is known to fill")

    print("\nErrors:")
    for error in [*(f"{r.entry.path}: {r.error}" for r in results if r.error is not None), *errors]:
        print(f"  {error}")

    if delete and usable(OLD_ROOT):
        for project in OLD_ROOT.glob("-*"):
            if project.is_dir() and not project.is_symlink():
                with contextlib.suppress(OSError):  # Not empty.
                    project.rmdir()


def delete(paths: list[Path]) -> None:
    known = {e.path: e for e in entries()}
    large = {path for path, _ in large_directories()[0]}
    used = recently_used()
    failed = False
    for path in paths:
        if path not in known and path not in large:
            print(f"refused, not a listed entry: {path}")
            continue
        if path in known:
            result = classify(known[path], open_sessions(), used)
            if result.error is not None or result.state in {"open", "recent"}:
                print(f"refused, {result.error or result.state}: {path}")
                continue
        try:
            remove(path)
        except OSError as e:
            failed = True
            print(f"failed, {e}: {path}")
        else:
            print(f"deleted: {path}")
    if failed:
        sys.exit(1)


def memory_directories() -> dict[str, Path]:
    directories = {d.parent.name: d for d in CONFIG.glob("projects/*/memory")}
    try:
        settings = json.loads((CONFIG / "settings.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        settings = {}
    if custom := settings.get("autoMemoryDirectory"):
        directories["autoMemoryDirectory"] = Path(custom).expanduser()
    return {name: d for name, d in directories.items() if any(d.rglob("*.md"))}


def backup() -> None:
    directories = memory_directories()
    if not directories:
        print("No memories to back up")
        return

    backups = CONFIG / "gc"
    target = backups / time.strftime("memory-%Y%m%d-%H%M%S")
    for name, directory in directories.items():
        shutil.copytree(directory, target / name)
    for old in sorted(backups.glob("memory-*"))[:-KEPT_BACKUPS]:
        remove(old)
    print(target)


def memory() -> None:
    for directory in memory_directories().values():
        index = directory / "MEMORY.md"
        text = index.read_text(encoding="utf-8") if index.is_file() else ""
        linked = set(INDEX_LINK.findall(text))
        files = {str(f.relative_to(directory)) for f in directory.rglob("*.md")} - {"MEMORY.md"}
        print(f"{directory}: {len(files)} files, index {len(text.splitlines())} lines, {len(text.encode())} bytes")
        for name in sorted(files):
            print(f"  {name}" if name in linked else f"  {name} (not in the index)")
        for name in sorted(linked - files):
            print(f"  linked but missing: {name}")


def evidence() -> None:
    since = time.time() - EVIDENCE_DAYS * DAY

    blocks: Counter[str] = Counter()
    for log in (HOME / ".claude/hooks-logs").glob("*.jsonl"):
        if log.stem < time.strftime("%Y-%m-%d", time.gmtime(since)):
            continue
        for line in log.read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            # The hooks' self-checks log blocks without a session.
            if not event.get("session_id"):
                continue
            rules = {f["rule"] for f in event.get("findings", [])} or {""}
            blocks.update(f"{event.get('id')} {rule}".strip() for rule in rules)
    print(f"# Hook blocks, last {EVIDENCE_DAYS} days")
    for name, count in blocks.most_common():
        print(f"{count} {name}")

    uses: Counter[str] = Counter()
    last: defaultdict[str, float] = defaultdict(float)
    for state in (CONFIG / ".claude.json", HOME / ".claude.json"):
        if state.is_file():
            for name, usage in json.loads(state.read_text(encoding="utf-8")).get("skillUsage", {}).items():
                skill = name.removesuffix(":COMMAND").rpartition(":")[2]
                uses[skill] += usage["usageCount"]
                last[skill] = max(last[skill], usage["lastUsedAt"] / 1000)
            break
    print("\n# Installed skills: uses ever, last used")
    for skill in sorted(p.parent.name for p in (CONFIG / "skills").glob("*/SKILL.md")):
        used = time.strftime("%Y-%m-%d", time.localtime(last[skill])) if uses[skill] else "never"
        print(f"{skill}: {uses[skill]}, {used}")

    print(f"\n# User prompts, last {EVIDENCE_DAYS} days")
    history = CONFIG / "history.jsonl"
    for line in history.read_text(encoding="utf-8").splitlines() if history.is_file() else []:
        prompt = json.loads(line)
        if prompt["timestamp"] / 1000 >= since:
            text = " ".join(prompt["display"].split())[:300]
            print(f"{Path(prompt.get('project') or '?').name}: {text}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("scan", "clean", "backup", "memory", "evidence"):
        commands.add_parser(command)
    commands.add_parser("delete").add_argument("paths", nargs="+", type=Path)
    arguments = parser.parse_args()

    match arguments.command:
        case "delete":
            delete(arguments.paths)
        case "backup":
            backup()
        case "memory":
            memory()
        case "evidence":
            evidence()
        case _:
            sweep(delete=arguments.command == "clean")
