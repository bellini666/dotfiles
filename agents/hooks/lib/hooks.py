"""Input, output and logging shared by the PreToolUse hooks."""

import json
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import TypedDict, cast

LOG_DIR = Path(os.environ.get("HOME", "")) / ".claude" / "hooks-logs"


class Edit(TypedDict, total=False):
    new_string: str


class ToolInput(TypedDict, total=False):
    command: str
    file_path: str
    path: str
    glob: str
    content: str
    new_string: str
    edits: list[Edit]


class HookInput(TypedDict, total=False):
    tool_name: str
    tool_input: ToolInput
    cwd: str
    session_id: str
    permission_mode: str


def log(**fields: object) -> None:
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with (LOG_DIR / time.strftime("%Y-%m-%d.jsonl", time.gmtime())).open("a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **fields}) + "\n")
    except OSError:
        pass


def run(handler: Callable[[HookInput], str | None], **log_fields: object) -> None:
    """Read the hook input from stdin and print a deny decision when the handler returns a reason.

    Empty output allows the tool call. Hooks fail open: an error is logged and the tool call goes ahead, because a
    guard bug must not block every tool call in the session.
    """
    try:
        reason = handler(cast("HookInput", json.load(sys.stdin.buffer)))
    except Exception as e:  # noqa: BLE001
        log(**log_fields, level="ERROR", error=str(e))
        return

    if reason is not None:
        decision = {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}
        sys.stdout.write(json.dumps({"hookSpecificOutput": decision}) + "\n")
