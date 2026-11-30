---
name: fleet-rollout
description: Use when one change must land across many repos (library bumps, config or dependency migrations, API deprecations, mass rollbacks), roughly more than 3. Runs an audit gate, bounded parallel subagents, one PR or MR per repo, CI watched to green, and a ledger.
argument-hint: <change description> [repo list or search pattern]
---

# Fleet Rollout

Act as the orchestrator. Subagents implement; you track.

## 1. Audit (no changes)

Find the targets among the clones on disk, under the workspace directory the user names (default: the parent of the current repo). Confirm each clone with `git -C <dir> remote get-url origin` and use one clone per repo.

Report one table, then stop for approval:

| Repo | Affected | Files:lines | Risk | PRs |
| ---- | -------- | ----------- | ---- | --- |

Repos outside what the user named go in a separate "proposed" list. A library change gets its own PR: consumer changes can proceed in parallel with CI failing until the release, and dependency bumps follow the release. If `CLAUDE.md` or `AGENTS.md` describes cross-repo rules, they win.

## 2. Ledger

Write `$CLAUDE_CONFIG_DIR/_rollouts/<slug>.md` (`~/.claude` when the variable is unset) before starting, one row per approved repo:

| Repo | PR  | CI  | Attempts | Needs human |
| ---- | --- | --- | -------- | ----------- |

Update it as each subagent reports. It is the source of truth if the session dies.

## 3. Rollout

Spawn at most 4 `repo-worker` subagents at a time, one repo each. Each prompt carries the repo path, the exact change, and anything the audit found. The agent definition holds the rest.

Start the next repo when a slot frees up. Never raise the cap: each subagent runs its own git, ssh, `gh` or `glab` processes.

## 4. Reconcile

Diff the ledger against the approved target list. Every target ends as merge-ready (CI green), waiting on dependency release, failed (with the failing job and hypothesis), or skipped (with the reason). Report the ledger and the needs-human list.
