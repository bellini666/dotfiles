---
name: fleet-rollout
description: Use when one change must land across many repos (library bumps, config or dependency migrations, API deprecations, mass rollbacks), roughly more than 3. Runs an audit gate, bounded parallel subagents, one PR or MR per repo, CI watched to green, and a ledger.
argument-hint: <change description> [repo list or search pattern]
---

# Fleet Rollout

Act as the orchestrator. Subagents implement; you track.

## 1. Audit (no changes)

Find the targets among the clones on disk, under the workspace directory the user names (default: the parent of the current repo). Confirm each clone with `git -C <dir> remote get-url origin` and use one clone per repo.

Run once, yourself, the command every worker will depend on, such as resolving from the private package registry. If it fails, get it fixed before spawning anyone: one expired login stops every worker.

Report one table and the PR text, then stop for approval:

| Repo | Affected | Files:lines | Clone state | Risk | PRs |
| ---- | -------- | ----------- | ----------- | ---- | --- |

Clone state is the current branch and whether the tree has uncommitted changes. A worker stops on a dirty tree, so ask what to do with those.

The PR text is one title and description for the whole rollout, already run through `humanizer`, and whether the PRs open as draft or ready. Default to draft.

Repos outside what the user named go in a separate "proposed" list. A library change gets its own PR: consumer changes can proceed in parallel with CI failing until the release, and dependency bumps follow the release. If `CLAUDE.md` or `AGENTS.md` describes cross-repo rules, they win.

## 2. Ledger

Write a ledger md file in your scratchpad, named after the rollout. It is the source of truth for the rollout's progress. Start with this table:

| Repo | PR | CI | Attempts | Needs human |
| ---- | -- | -- | -------- | ----------- |

Update it as each subagent reports, so the rollout can resume if the session dies.

## 3. Rollout

Spawn `repo-worker` subagents, one repo each. Each prompt carries the repo path, the exact change, the approved PR title and description, draft or ready, the link of the PR to update if one exists, and anything the audit found. The agent definition holds the rest.

Run at most 4 at a time, because more concurrent git and forge processes exhaust the laptop's RAM. Fill the slots as subagents finish, until all are done.

## 4. Reconcile

Diff the ledger against the approved target list. Every target ends as merge-ready (CI green), waiting on dependency release, failed (with the failing job and hypothesis), or skipped (with the reason). Report the ledger and the needs-human list.
