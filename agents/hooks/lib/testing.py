"""Run PreToolUse hook cases the way the agent does: the command from skillshare.yaml, the JSON event on stdin."""

import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

AGENTS_DIR = Path(__file__).resolve().parents[2]
HOOKS_DIR = str(AGENTS_DIR / "hooks")


@dataclass(frozen=True, slots=True)
class Case:
    tool_name: str
    tool_input: dict[str, object]
    blocked: bool
    cwd: str = HOOKS_DIR


def run_cases(hook: str, cases: list[Case], home: str | None = None) -> None:
    events = json.loads(
        subprocess.run(
            [
                "yq",
                "-o=json",
                ".hooks.entries.guards.bindings.claude.events",
                str(AGENTS_DIR / "skillshare.yaml"),
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    )
    group = next(g for g in events["PreToolUse"] if any(f"/{hook}.py" in h["command"] for h in g["hooks"]))
    command = next(h["command"] for h in group["hooks"] if f"/{hook}.py" in h["command"])
    command = command.replace("$HOME/.dotfiles/agents", str(AGENTS_DIR))
    env = {**os.environ, "HOME": home or tempfile.mkdtemp(prefix="hooks-home-")}

    failures = 0
    for case in cases:
        event = {
            "hook_event_name": "PreToolUse",
            "tool_name": case.tool_name,
            "tool_input": case.tool_input,
            "cwd": case.cwd,
        }
        result = subprocess.run(
            ["sh", "-c", command], input=json.dumps(event), capture_output=True, text=True, env=env, check=False
        )
        error = None
        if not re.search(group["matcher"], case.tool_name):
            error = f"matcher {group['matcher']!r} does not match"
        elif result.returncode != 0:
            error = f"exit {result.returncode}: {result.stderr}"
        else:
            output = json.loads(result.stdout) if result.stdout.strip() else {}
            denied = output.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"
            if denied != case.blocked:
                error = f"expected blocked={case.blocked}"
        if error is not None:
            failures += 1
            sys.stderr.write(f"{hook} {case.tool_name} {json.dumps(case.tool_input)}: {error}\n")

    sys.stdout.write(f"{len(cases) - failures}/{len(cases)} {hook} cases passed\n")
    sys.exit(1 if failures else 0)
