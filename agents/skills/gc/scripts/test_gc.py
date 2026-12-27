"""Self-check for gc.py: run with `python3 -I test_gc.py`. Every case runs the CLI against a fake home."""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

SCRIPT = Path(__file__).with_name("gc.py")
DAY = 86400
NOW = time.time()
# Git exports GIT_DIR and GIT_INDEX_FILE to the pre-commit hook that runs this file.
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k != "CLAUDE_CONFIG_DIR"}

finished = subprocess.Popen(["true"])
finished.wait()
DEAD_PID = finished.pid

UNSAVED = (
    "pushed",
    "dirty",
    "ahead",
    "stash",
    "local",
    "tag",
    "hidden",
    "bare",
    "filter",
    "unreadable",
    "core-bare",
    "renamed-git-dir",
)


class Home:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.old = path / f".claude/tmp/claude-{os.getuid()}"
        self.new = path / f".cache/claude/claude-{os.getuid()}"
        self.git_env = {
            **ENV,
            "GIT_CONFIG_GLOBAL": os.devnull,
            **{f"GIT_{role}_{key}": "gc@test" for role in ("AUTHOR", "COMMITTER") for key in ("NAME", "EMAIL")},
        }

    def run(self, *args: str, **variables: str) -> str:
        env = {**ENV, "HOME": str(self.path), **variables}
        result = subprocess.run(
            [sys.executable, "-I", SCRIPT, *args], capture_output=True, text=True, env=env, check=False
        )
        return result.stdout + result.stderr

    def session(
        self,
        sid: str,
        pid: int,
        transcript: str | None,
        config: str = ".claude",
        *,
        age: float = 0,
        used: float = 0,
    ) -> None:
        directory = self.path / config / "sessions"
        directory.mkdir(parents=True, exist_ok=True)
        data = {"pid": pid, "sessionId": sid, "startedAt": (NOW - age * DAY) * 1000}
        (directory / f"{sid}.json").write_text(json.dumps(data), encoding="utf-8")
        if transcript is not None:
            project = self.path / config / "projects/-p"
            project.mkdir(parents=True, exist_ok=True)
            (project / f"{sid}.jsonl").write_text(transcript + "\n", encoding="utf-8")
            self.age(project / f"{sid}.jsonl", used)

    def scratchpad(self, root: Path, name: str, age: float) -> Path:
        path = root / "s" / name
        (path / "scratchpad/deep").mkdir(parents=True)
        (path / "scratchpad/deep/file").write_text("x", encoding="utf-8")
        return self.age(path, age)

    def age(self, path: Path, days: float) -> Path:
        for p in [*path.rglob("*"), path]:
            os.utime(p, (NOW - days * DAY, NOW - days * DAY), follow_symlinks=False)
        return path

    def git(self, *args: str | Path) -> None:
        subprocess.run(
            ["git", "-c", "maintenance.auto=false", *args], check=True, capture_output=True, env=self.git_env
        )


def test_clean_deletes_what_is_untouched_for_15_days(home: Home) -> None:
    for root in (home.old, home.new):
        home.scratchpad(root, "000000000001", 16)
        home.scratchpad(root, "000000000002", 14)
        for name, age in (("stale", 16), ("recent", 14)):
            (root / name).write_text("x", encoding="utf-8")
            home.age(root / name, age)

    home.run("clean")

    for root in (home.old, home.new):
        assert sorted(p.name for p in root.iterdir()) == ["recent", "s"]
        assert [p.name for p in (root / "s").iterdir()] == ["000000000002"]


def test_closed_session_keeps_its_untouched_files_for_15_days_after_its_last_use(home: Home) -> None:
    for sid, used, config in (("1", 14, ".claude"), ("2", 16, ".claude"), ("3", 14, "dev/sc/.claude")):
        pad = home.scratchpad(home.old, f"{sid:0>12}", 30)
        home.session(sid, DEAD_PID, f"Scratchpad directory: {pad}/scratchpad", config, used=used)
        (home.old / "-p" / sid).mkdir(parents=True)
    home.age(home.old / "-p", 30)

    home.run("clean")

    assert sorted(p.name for p in (home.old / "s").iterdir()) == ["000000000001", "000000000003"]
    assert sorted(p.name for p in (home.old / "-p").iterdir()) == ["1", "3"]


def test_idle_session_loses_only_its_rebuildable_directories_after_3_days(home: Home) -> None:
    rebuildable = {"node_modules": "x", "venv": "pyvenv.cfg", "target": "CACHEDIR.TAG"}
    kept = {"project": "pyvenv.cfg", "repo": "CACHEDIR.TAG"}
    pads = {}
    for number, (name, age) in enumerate({"idle": 4, "recent": 2, "used": 4, "open": 4}.items()):
        pads[name] = home.scratchpad(home.new, f"{number:012}", age)
        for directory, marker in {**rebuildable, **kept}.items():
            path = pads[name] / "scratchpad" / directory
            path.mkdir()
            (path / marker).touch()
        (pads[name] / "scratchpad/project/work.py").touch()
        home.git("init", "-q", pads[name] / "scratchpad/repo")
        home.age(pads[name], age)
    home.session("used", DEAD_PID, f"Scratchpad directory: {pads['used']}/scratchpad", used=2)
    home.session("open", os.getpid(), f"Scratchpad directory: {pads['open']}/scratchpad", used=4)

    home.run("scan")
    assert (pads["idle"] / "scratchpad/venv").exists()
    home.run("clean")

    assert {p.name for p in (pads["idle"] / "scratchpad").iterdir()} == {"deep", *kept}
    for name in ("recent", "used", "open"):
        assert {p.name for p in (pads[name] / "scratchpad").iterdir()} == {"deep", *kept, *rebuildable}, name


def test_clearing_rebuildable_directories_does_not_restart_the_15_days(home: Home) -> None:
    pad = home.scratchpad(home.new, "000000000001", 4)
    (pad / "scratchpad/node_modules").mkdir()
    home.age(pad, 4)

    home.run("clean")

    assert not (pad / "scratchpad/node_modules").exists()
    assert (pad / "scratchpad").stat().st_mtime < NOW - 3 * DAY


def test_unreadable_transcripts_delete_nothing(home: Home) -> None:
    pad = home.scratchpad(home.old, "000000000001", 30)
    project = home.path / ".claude/projects/-p"
    project.mkdir(parents=True)
    project.chmod(0)

    home.run("clean")
    project.chmod(0o700)

    assert pad.exists()


def test_scan_deletes_nothing(home: Home) -> None:
    stale = home.scratchpad(home.old, "000000000001", 30)

    output = home.run("scan")

    assert "would delete: 1" in output
    assert stale.exists()


def test_recent_file_deep_in_an_old_scratchpad_keeps_it(home: Home) -> None:
    path = home.scratchpad(home.old, "000000000001", 30)
    os.utime(path / "scratchpad/deep/file")

    home.run("clean")

    assert path.exists()


def test_open_sessions_of_both_homes_keep_their_directories(home: Home) -> None:
    mine = home.scratchpad(home.old, "000000000001", 30)
    work = home.scratchpad(home.old, "000000000002", 30)
    closed = home.scratchpad(home.old, "000000000003", 30)
    for sid, pid, pad, config in (
        ("open", os.getpid(), mine, ".claude"),
        ("work", os.getpid(), work, "dev/sc/.claude"),
        ("closed", DEAD_PID, closed, ".claude"),
    ):
        home.session(sid, pid, f"Scratchpad directory: {pad}/scratchpad — use it", config, used=30)
        (home.new / "-p" / sid).mkdir(parents=True)
    home.age(home.new / "-p", 30)

    home.run("clean")

    assert mine.exists()
    assert work.exists()
    assert not closed.exists()
    assert sorted(p.name for p in (home.new / "-p").iterdir()) == ["open", "work"]


def test_session_that_declared_no_scratchpad_keeps_every_one_it_mentions(home: Home) -> None:
    mentioned = home.scratchpad(home.old, "000000000001", 30)
    home.session("open", os.getpid(), f"cat {mentioned}/scratchpad/x")

    home.run("clean")

    assert mentioned.exists()


def test_session_without_transcript_keeps_scratchpads_created_after_it_started(home: Home) -> None:
    before = home.scratchpad(home.old, "000000000001", 30)
    after = home.scratchpad(home.old, "000000000002", 22)
    home.session("open", os.getpid(), None, age=25)

    home.run("clean")

    assert not before.exists()
    assert after.exists()


def test_unreadable_session_deletes_nothing(home: Home) -> None:
    stale = home.scratchpad(home.old, "000000000001", 30)
    home.session("broken", os.getpid(), None)
    (home.path / ".claude/sessions/broken.json").write_text("{", encoding="utf-8")

    home.run("clean")

    assert stale.exists()


def test_process_of_another_sandbox_counts_as_open(home: Home) -> None:
    pad = home.scratchpad(home.old, "000000000001", 30)
    home.session("open", 1, f"Scratchpad directory: {pad}/scratchpad")

    home.run("clean")

    assert pad.exists()


def test_session_whose_socket_answers_counts_as_open(home: Home) -> None:
    pad = home.scratchpad(home.old, "000000000001", 30)
    home.session("open", DEAD_PID, f"Scratchpad directory: {pad}/scratchpad")
    registration = home.path / ".claude/sessions/open.json"
    data = json.loads(registration.read_text(encoding="utf-8"))
    address = str(home.path / "s")
    registration.write_text(json.dumps({**data, "messagingSocketPath": address}), encoding="utf-8")

    with socket.socket(socket.AF_UNIX) as server:
        server.bind(address)
        server.listen()
        home.run("clean")

    assert pad.exists()


def test_loose_files_changed_since_the_oldest_open_session_started_are_kept(home: Home) -> None:
    home.session("open", os.getpid(), None, age=25)
    home.old.mkdir(parents=True)
    for name, age in (("before", 30), ("after", 22)):
        (home.old / name).write_text("x", encoding="utf-8")
        home.age(home.old / name, age)

    home.run("clean")

    assert [p.name for p in home.old.iterdir()] == ["after"]


def test_shared_directories_are_kept_while_a_session_uses_the_root(home: Home) -> None:
    pad = home.scratchpad(home.old, "000000000001", 30)
    home.session("open", os.getpid(), f"Scratchpad directory: {pad}/scratchpad", age=5)
    for root in (home.old, home.new):
        (root / "bundled-skills").mkdir(parents=True)
        home.age(root / "bundled-skills", 30)

    home.run("clean")

    assert (home.old / "bundled-skills").exists()
    assert (home.new / "bundled-skills").exists()

    (home.path / ".claude/sessions/open.json").unlink()
    home.run("clean")

    assert not (home.old / "bundled-skills").exists()
    assert (home.new / "bundled-skills").exists()


def test_symlinked_root_is_ignored(home: Home) -> None:
    outside = home.path / "outside"
    stale = home.scratchpad(outside, "000000000001", 30)
    (outside / "-p").mkdir()
    home.old.parent.mkdir(parents=True)
    home.old.symlink_to(outside)

    home.run("clean")

    assert stale.exists()
    assert (outside / "-p").exists()


def test_changes_during_the_git_checks_keep_the_entry(home: Home) -> None:
    real_git = shutil.which("git")
    stubs = home.path / "bin"
    stubs.mkdir()
    written = home.scratchpad(home.old, "000000000001", 30)
    resumed = home.scratchpad(home.old, "000000000002", 30)
    for pad in (written, resumed):
        home.git("init", "-q", pad / "scratchpad/repo")
        home.age(pad, 30)
    home.session("open", os.getpid(), f"Scratchpad directory: {resumed}/scratchpad")
    registration = home.path / ".claude/sessions/open.json"
    registration.rename(home.path / "open.json")
    stub = stubs / "git"
    stub.write_text(
        f'#!/bin/sh\ntouch "{written}/scratchpad/new"\ncp "{home.path}/open.json" "{registration}"\n'
        f'exec "{real_git}" "$@"\n',
        encoding="utf-8",
    )
    stub.chmod(0o700)

    home.run("clean", PATH=f"{stubs}:{ENV['PATH']}")

    assert written.exists()
    assert resumed.exists()


def test_unreadable_entry_is_kept_and_reported(home: Home) -> None:
    pad = home.scratchpad(home.old, "000000000001", 30)
    (pad / "scratchpad/deep").chmod(0)

    output = home.run("clean")
    (pad / "scratchpad/deep").chmod(0o700)

    assert (pad / "scratchpad/deep/file").exists()
    assert f"{pad}: " in output.partition("Errors:")[2]


def test_checkouts_with_unsaved_work_are_listed_until_deleted_by_path(home: Home) -> None:
    origin = home.path / "origin"
    home.git("init", "-q", origin)
    home.git("-C", origin, "commit", "-q", "--allow-empty", "-m", "a")
    pads = {}
    home.git("init", "-q", home.old / "loose")
    (home.old / "loose/f").write_text("work", encoding="utf-8")
    home.git("init", "-q", home.old / "pytest-of-me")
    (home.old / "pytest-of-me/f").write_text("fixture", encoding="utf-8")
    for name in ("loose", "pytest-of-me"):
        home.age(home.old / name, 30)
    for number, name in enumerate(UNSAVED):
        pads[name] = home.scratchpad(home.old, f"{number:012}", 30)
        repo = pads[name] / "scratchpad/repo"
        bare = ("--bare",) if name == "bare" else ()
        home.git(*(("init", "-q", repo) if name == "local" else ("clone", "-q", *bare, origin, repo)))
        if name in {"dirty", "stash", "local", "hidden"}:
            (repo / "f").write_text("work", encoding="utf-8")
        if name == "stash":
            home.git("-C", repo, "stash", "-u")
        if name in {"ahead", "tag"}:
            home.git("-C", repo, "commit", "-q", "--allow-empty", "-m", "b")
        if name == "tag":
            home.git("-C", repo, "tag", "kept")
            home.git("-C", repo, "reset", "-q", "--hard", "HEAD~")
        if name == "renamed-git-dir":
            (repo / "f").write_text("work", encoding="utf-8")
            (repo / ".git").rename(pads[name] / "scratchpad/repo.git")
        if name == "core-bare":
            (repo / "f").write_text("work", encoding="utf-8")
            home.git("-C", repo, "config", "core.bare", "true")
        if name == "hidden":
            home.git("-C", repo, "config", "status.showUntrackedFiles", "no")
        if name == "filter":
            home.git("-C", repo, "config", "filter.x.clean", f"touch {home.path}/ran; cat")
            (repo / ".git/info/attributes").write_text("* filter=x\n", encoding="utf-8")
        if name == "unreadable":
            (repo / ".git/HEAD").write_text("broken", encoding="utf-8")
        home.age(pads[name], 30)
        if name == "pushed":
            os.utime(repo / ".git/index")

    output = home.run("clean")

    assert not pads["pushed"].exists()
    assert not (home.old / "pytest-of-me").exists()
    assert f"{home.old}/loose: " in output
    assert (home.old / "loose").exists()
    assert not (home.path / "ran").exists()
    for name in UNSAVED[1:]:
        assert pads[name].exists(), name
        assert f"{pads[name]}/scratchpad/repo" in output, name

    home.run("delete", str(pads["dirty"]))

    assert not pads["dirty"].exists()
    assert pads["ahead"].exists()


def test_work_in_a_worktree_inside_a_bare_repo_is_kept(home: Home) -> None:
    origin = home.path / "origin"
    home.git("init", "-q", "-b", "main", origin)
    home.git("-C", origin, "commit", "-q", "--allow-empty", "-m", "a")
    recent = home.scratchpad(home.old, "000000000001", 30)
    old = home.scratchpad(home.old, "000000000002", 30)
    for pad in (recent, old):
        home.git("clone", "-q", "--bare", origin, pad / "project")
        home.git("-C", pad / "project", "worktree", "add", "-q", "main")
        (pad / "project/main/work").write_text("x", encoding="utf-8")
        home.age(pad, 30)
    os.utime(recent / "project/main/work")

    output = home.run("clean")

    assert recent.exists()
    assert f"{old}/project/main: 1 changed files" in output


def test_unreadable_project_directory_is_reported_and_the_rest_cleaned(home: Home) -> None:
    stale = home.scratchpad(home.old, "000000000001", 30)
    (home.old / "-p/closed").mkdir(parents=True)
    (home.old / "-p").chmod(0)

    output = home.run("clean")
    (home.old / "-p").chmod(0o700)

    assert not stale.exists()
    assert f"{home.old}/-p: " in output.partition("Errors:")[2]


def test_worktree_of_an_outside_repo_is_deleted_unless_its_head_is_detached_work(home: Home) -> None:
    origin = home.path / "origin"
    home.git("init", "-q", origin)
    home.git("-C", origin, "commit", "-q", "--allow-empty", "-m", "a")
    branch = home.scratchpad(home.old, "000000000001", 30)
    detached = home.scratchpad(home.old, "000000000002", 30)
    home.git("-C", origin, "worktree", "add", "-q", "-b", "x", branch / "wt")
    home.git("-C", origin, "worktree", "add", "-q", "--detach", detached / "wt")
    for path in (branch, detached):
        home.git("-C", path / "wt", "commit", "-q", "--allow-empty", "-m", path.name)
        home.age(path, 30)

    home.run("clean")

    assert not branch.exists()
    assert detached.exists()


def test_symlinks_are_not_followed(home: Home) -> None:
    outside = home.path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("x", encoding="utf-8")
    pad = home.scratchpad(home.old, "000000000001", 30)
    (pad / "link").symlink_to(outside)
    (home.old / "loose-link").symlink_to(outside)
    home.age(pad, 30)
    home.age(home.old / "loose-link", 30)

    home.run("clean")

    assert not pad.exists()
    assert not (home.old / "loose-link").is_symlink()
    assert (outside / "keep").exists()


def test_read_only_trees_are_deleted(home: Home) -> None:
    pad = home.scratchpad(home.old, "000000000001", 30)
    (pad / "scratchpad/deep").chmod(0o500)

    home.run("clean")

    assert not pad.exists()


def test_inherited_git_variables_do_not_hide_unsaved_work(home: Home) -> None:
    clean = home.path / "clean"
    home.git("init", "-q", clean)
    pad = home.scratchpad(home.old, "000000000001", 30)
    home.git("init", "-q", pad / "repo")
    home.git("-C", pad / "repo", "commit", "-q", "--allow-empty", "-m", "a")
    home.age(pad, 30)

    home.run("clean", GIT_DIR=str(clean / ".git"), GIT_WORK_TREE=str(clean))

    assert pad.exists()


def test_delete_refuses_open_sessions_and_unlisted_paths(home: Home) -> None:
    pad = home.scratchpad(home.old, "000000000001", 30)
    home.session("open", os.getpid(), f"Scratchpad directory: {pad}/scratchpad")
    other = home.path / "dev/project"
    other.mkdir(parents=True)

    output = home.run("delete", str(pad), str(other), str(home.path / ".claude/projects"))

    assert output.count("refused") == 3
    assert pad.exists()
    assert other.exists()
    assert (home.path / ".claude/projects").exists()


def test_delete_refuses_recent_entries(home: Home) -> None:
    pad = home.scratchpad(home.old, "000000000001", 0)

    output = home.run("delete", str(pad))

    assert "refused, recent" in output
    assert pad.exists()


def test_unknown_large_directory_is_listed_and_deletable_despite_an_unreadable_one(home: Home) -> None:
    large = home.path / ".claude/store"
    large.mkdir()
    (large / "blob").write_bytes(b"x" * 101 * 1024**2)
    unreadable = home.path / ".claude/locked"
    unreadable.mkdir(mode=0)

    listed = home.run("clean")
    home.run("delete", str(large))
    unreadable.chmod(0o700)

    asked, _, errors = listed.partition("Errors:")
    assert str(large) in asked
    assert str(unreadable) in errors
    assert not large.exists()


def test_clean_removes_emptied_project_directories_from_the_old_root(home: Home) -> None:
    (home.old / "-p/closed").mkdir(parents=True)
    home.age(home.old / "-p", 30)

    home.run("clean")

    assert not (home.old / "-p").exists()


def test_evidence_reports_only_the_last_30_days(home: Home) -> None:
    logs = home.path / ".claude/hooks-logs"
    logs.mkdir()
    for age, rule in ((1, "new-rule"), (40, "old-rule")):
        day = time.strftime("%Y-%m-%d", time.gmtime(NOW - age * DAY))
        event = {"id": "prose-lint", "session_id": "1", "findings": [{"rule": rule}, {"rule": rule}]}
        self_check = {"id": "prose-lint", "session_id": None, "findings": [{"rule": "self-check"}]}
        (logs / f"{day}.jsonl").write_text(f"{json.dumps(event)}\n{json.dumps(self_check)}\n", encoding="utf-8")
    prompts = [
        {"display": text, "timestamp": (NOW - age * DAY) * 1000, "project": "/dev/app"}
        for age, text in ((1, "new prompt"), (40, "old prompt"))
    ]
    history = "".join(json.dumps(p) + "\n" for p in prompts)
    (home.path / ".claude/history.jsonl").write_text(history, encoding="utf-8")
    for skill in ("used", "unused"):
        (home.path / ".claude/skills" / skill).mkdir(parents=True)
        (home.path / ".claude/skills" / skill / "SKILL.md").touch()
    usage = {name: {"usageCount": 2, "lastUsedAt": NOW * 1000} for name in ("used", "plugin:used")}
    (home.path / ".claude.json").write_text(json.dumps({"skillUsage": usage}), encoding="utf-8")

    output = home.run("evidence")

    assert "\n1 prose-lint new-rule\n" in output
    assert "self-check" not in output
    assert "old-rule" not in output
    assert "\nused: 4, " in output
    assert "\nunused: 0, never" in output
    assert "app: new prompt" in output
    assert "old prompt" not in output


def test_new_home_has_no_backup_and_no_evidence(home: Home) -> None:
    assert home.run("backup") == "No memories to back up\n"
    assert not (home.path / ".claude/gc").exists()
    assert "Traceback" not in home.run("evidence")


def test_memory_reports_index_problems(home: Home) -> None:
    directory = home.path / ".claude/projects/-p/memory"
    directory.mkdir(parents=True)
    (directory / "a.md").write_text("fact", encoding="utf-8")
    (directory / "MEMORY.md").write_text("- [Gone](gone.md): x\n", encoding="utf-8")

    output = home.run("memory")

    assert "a.md (not in the index)" in output
    assert "linked but missing: gone.md" in output


def test_backup_copies_every_memory_directory_and_keeps_the_newest_three(home: Home) -> None:
    custom = home.path / "work-memory"
    (home.path / ".claude/settings.json").write_text(json.dumps({"autoMemoryDirectory": str(custom)}), encoding="utf-8")
    for directory in (home.path / ".claude/projects/-p/memory", custom):
        directory.mkdir(parents=True)
        (directory / "a.md").write_text(directory.name, encoding="utf-8")
    for day in range(1, 5):
        (home.path / f".claude/gc/memory-2020010{day}-000000").mkdir(parents=True)

    target = Path(home.run("backup").strip())

    assert (target / "-p/a.md").read_text(encoding="utf-8") == "memory"
    assert (target / "autoMemoryDirectory/a.md").read_text(encoding="utf-8") == "work-memory"
    assert sorted(p.name for p in target.parent.iterdir()) == [
        "memory-20200103-000000",
        "memory-20200104-000000",
        target.name,
    ]


if __name__ == "__main__":
    tests = [(name, test) for name, test in list(globals().items()) if name.startswith("test_")]
    failed = 0
    for name, test in tests:
        with tempfile.TemporaryDirectory(prefix="gc-test-") as directory:
            fake = Home(Path(directory).resolve())
            (fake.path / ".claude").mkdir()
            try:
                test(fake)
            except AssertionError:
                failed += 1
                sys.stderr.write(f"FAILED {name}\n{traceback.format_exc()}")
    print(f"{len(tests) - failed}/{len(tests)} gc cases passed")
    sys.exit(1 if failed else 0)
