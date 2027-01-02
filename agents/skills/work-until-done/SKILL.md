---
name: work-until-done
description: Implement a ready plan from start to finish without stopping, open the PR or MR, self-review it while CI runs, and finish with green CI and a short summary. Use only when the user asks for it by name or asks to take a plan all the way to a PR or MR unattended.
disable-model-invocation: true
argument-hint: "[--draft] [plan file, ticket, or extra instructions]"
---

# Work Until Done

The user has a plan and is away until the PR is ready. Work through every step below without waiting for them. "PR" also means a GitLab MR.

The plan is what the arguments point to, otherwise the one agreed in this session. If there is none, ask for it and stop: that is the only question allowed before the summary.

## Approval

Invoking this skill approves the edits the plan needs, the commits, the pushes to the PR's branch, opening the PR, setting its dependency on another PR, the fixes from `selfreview --resolve` and CI, and removing the worktrees this run created.

It does not approve merging, force-pushing, marking a draft as ready, other remote writes, global installs, or anything destructive. When the plan needs one of those, finish everything that doesn't depend on it and list it in the summary.

## Working unattended

- **Avoid commands that prompt for approval**, because a prompt stops the run until the user is back:
  - No `rm -r`, `rm -rf`, or `rm` with a glob, also inside scripts and compound commands. Delete single files by their explicit path, and tracked files or directories with `git rm`.
  - No `git clean`, `git reset --hard`, or discarding changes you didn't make.
  - Leave temp files and the scratchpad alone. Use a new file or directory name instead of clearing an old one.
  - Put these rules in the prompt of any subagent that runs commands.
- **When a command is denied**, reach the goal through a step that is allowed on its own merits. Never disguise the denied action. If there is no such step, treat it as blocked.
- **When the plan leaves something open**, choose what fits the plan's goal and the repo's conventions, prefer what is easy to change later, and keep going. This also covers questions that `pr` or another skill would ask, such as a missing ticket or an untracked file you didn't create: go without the ticket, leave the file unstaged.
- **When the plan is wrong** (it contradicts the code, or a step can't work), make the smallest deviation that keeps its goal.
- **When one part is blocked**, finish the others. Stop early only when nothing useful is left to do, or when going on would risk data or work that isn't yours.

Keep a notes file in the scratchpad with the plan's items and their status, every deviation with its reason, every choice made for the user, and the ID of each background task. Update it as you go: the summary comes from it, and it survives context compaction.

## Steps

### 1. Implement

1. Check `git status` and list the uncommitted and untracked files in the notes. They belong to the user: don't edit them beyond what the plan needs, and leave their changes out of your commits.
2. Check that the current branch is for this plan. If its commits or its open PR are about something else, create a new branch from the up-to-date default branch, because `pr` would push the plan's commits to the existing one. If the plan needs that branch's unmerged code, branch from it instead and open the PR as dependent on it, as `pr` describes. When that isn't possible because the branch isn't pushed, or has no MR on GitLab, don't push it: open the PR as a draft against the default branch and say in the summary that it includes that branch's commits. If uncommitted changes block the switch, work in a new git worktree.
3. Implement every item of the plan, with the tests it needs.
4. Run the linter, the type checker and the tests that cover the change, and fix what fails.
5. Go through the plan item by item against the diff. An item is done, deviated, or blocked, and the last two need a reason in the notes. Don't open the PR with an item that is only forgotten.

### 2. Open the PR

Run the `pr` skill. With `--draft`, create it as a draft: `--draft` for `gh pr create`, or a title starting with `Draft: ` on GitLab. Without it, create a normal PR.

`pr` ends by watching CI in the background. Go to step 3 as soon as the watcher runs.

### 3. Self-review while CI runs

1. Run the `selfreview` skill with `--resolve`. Its intent is the plan, plus the deviations in the notes. Its diff also contains the user's changes listed in the notes: resolve only the findings about this run's changes, and list the others in the summary without touching that code. Its table doesn't need the user's answer: continue after it.
2. If CI fails during the review, read the log, but hold the fix until the review's fixes are in, so the two don't edit the same tree at once and CI runs once for both.
3. Commit and push the fixes. If neither the review nor CI needed any, skip the push and wait for the running watcher.

### 4. Get CI green

After a push, watch CI for the new commit as `pr` describes, with its rules for fixes, flakes and giving up. Ignore the result of a watcher for an older commit.

Update the PR description if the fixes changed what it says.

### 5. Summary

First `cd` to the main checkout and remove the worktrees this run created with `git worktree remove <absolute path>`, without `--force`. Keep one whose `git status --short --ignored` shows more than caches and dependencies, because git deletes ignored files without a warning. Don't ask about the scratchpad: `/gc` clears it.

Report concisely, leaving out sections that are empty:

1. **PR**: the link, whether it is a draft, and the CI status. If CI isn't green, the failing job and why.
2. **Built**: what now works, in a few bullets.
3. **Deviations from the plan**: what changed and why, including items that are blocked or not done.
4. **Decisions for you**: numbered. Each says what was chosen for now, the alternative, and what changing it involves. Include the review findings left open.
5. **Next steps**: what remains after this PR, most important first.
6. **Leftovers**: worktrees that were kept or that git refused to remove, by path.
