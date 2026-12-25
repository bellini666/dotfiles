---
name: selfreview
description: >-
  Use when the user asks to "self review", "review my changes", "review this diff", "check this before I commit", or "review your own work". Runs correctness, blast-radius and simplicity/rules reviewers over the branch diff and verifies their findings with separate agents. Reports only; pass `--resolve` to also fix the findings. Prefer it over code-review for the agent's own local changes.
---

# Self Review

Adversarial pass over your own diff before the user sees it.

By default it only reports: change nothing, not even a confirmed BLOCKER. With `--resolve` in the arguments, or when the user asks for the fixes in words, also run **Resolve** below.

## Behavior

1. Detect the base: `origin/HEAD`, else `origin/main` or `origin/master`, else local main or master. Take `git merge-base <base> HEAD`. Run `bash <this skill's base directory>/scripts/snapshot.sh` from the repo root. It prints the id of a git tree with the whole working state, and names the new files it skipped for being over 100 KB. Keep the tree id, the merge base and those names. Write `git diff <merge-base> <tree>` into one file in the scratchpad, with an exclude pathspec for each changed file that holds secrets (`.env*`, keys). Append the paths of the instruction files that apply, because reviewers start without them: every CLAUDE.md, CLAUDE.local.md and AGENTS.md from each changed file's directory up to the repo root, the `.claude/rules/**/*.md` files whose `paths` match a changed file or that have none, and the global ones (`${CLAUDE_CONFIG_DIR:-~/.claude}/CLAUDE.md` with its `rules/`, or `~/.codex/AGENTS.md`). Include every file they import with `@`. Reviewers read that file.
2. State the intended change in one sentence, taken from the user's request, not from what you did. When no request in the session describes the change, take it from the branch's commit messages; when those don't either, ask the user. Reviewers A and C get it. Reviewer B does not, so it judges the code without the author's framing.
3. Spawn reviewers A, B and C **in the background**, one `reviewer` agent each (a general agent where that type does not exist):

   | Reviewer | Model              | Checklist         | Intent |
   | -------- | ------------------ | ----------------- | ------ |
   | A        | `opus`             | `correctness.md`  | yes    |
   | B        | `opus`             | `blast-radius.md` | no     |
   | C        | `sonnet` or `opus` | `simplicity.md`   | yes    |

   - C runs on `opus` when any of these is true, otherwise on `sonnet`:
     - the diff changes or deletes existing tests;
     - the change is a bug fix;
     - the diff adds a dependency, a module or a base class;
     - the diff has more than ~500 changed lines.
   - Under ~50 changed lines, spawn two instead: one `opus` agent with the A and B checklists and the intent, and one agent for C.
   - Always pass the model, because the default for subagents may be a weaker one.
   - Reviewers start without CLAUDE.md, skills or MCP tools. Each prompt tells the agent to read these absolute paths in full and follow them: `references/shared.md` and its checklist, both in this skill's base directory, the scratchpad file, and the writing-tests `SKILL.md` when the diff touches tests. It also names the repo root and a scratch directory.
   - Never copy, reword or summarize a checklist into the prompt. Facts about the repo, such as how to run its tests, go in as extra lines. For B, keep the intent out of those.
   - While agents run, don't write a status for each one that returns.
4. When all have returned, merge duplicate findings, then verify every BLOCKER and WARN, plus the NITs with `--resolve`. Use at most two `reviewer` agents on `model: "opus"`, in parallel: one gets the findings from A and C with the intent, the other gets B's without it. A finding that B and another reviewer both raised goes to B's verifier. Each one reads `references/verifier.md` instead of `shared.md` and a checklist, and gets the full text of its findings, the scratchpad file and the repo root. Skip a verifier that has no findings. When one agent did A and B, a single verifier with the intent takes everything.
5. Never judge a finding yourself in place of a verifier: you wrote the code. If a verifier can't run, leave its findings unchecked and say so in the report.
6. Drop what the verifiers refute, apply their corrected severities, and report. With `--resolve`, resolve first, then report.

Skip the review for docs-only, config-only, or single-line diffs.

### Resolve

`--resolve` is the user's approval to fix every BLOCKER and WARN that the verifiers did not refute, and the NITs they confirmed and marked `trims`. NITs marked `adds` stay in the table for the user to pick.

1. Run `bash <this skill's base directory>/scripts/snapshot.sh` from the repo root and keep the tree id.
2. Fix each of those findings at its root cause with the smallest change. Leave a finding open only when fixing it needs a decision that is the user's, such as a change in product behavior the intent doesn't settle, and name that decision in the report.
3. Run the tests that cover the changed code.
4. Take another snapshot. Send `git diff <tree before> <tree after>` and the findings it fixes to one `reviewer` agent on `model: "opus"`: does each fix work, and does the diff add a new bug?
5. If it finds a problem, fix it and repeat steps 3 and 4 once. Report whatever is still open after that.

When the user picks findings from an earlier report to fix, run the same steps for those, NITs marked `adds` included.

### Later rounds

A later run in the same session reviews only what changed since the last one, unless the user asks for a full review.

- When an earlier round has a tree id and the merge base is the same, the scratchpad file holds `git diff <earlier tree> <new tree>` instead of the branch diff. The ~50-line limit counts that diff. When the merge base moved, review the whole branch.
- Give the verifiers the findings they would check that are still open from the earlier table, and carry the ones that remain into the new table.

When the user asks for a whole-repo review, the reviewers cover the repo instead of the diff, and these replace the matching rules here and in the references. Put the last three in the prompts:

- The scratchpad file has no diff. It lists every instruction file in the repo plus the global ones, as in step 1.
- There is no intent. Tell A and C to skip their intent-based checks and run the rest.
- Checks on changed files or code cover every file.
- Pre-existing issues are in scope: the shared brief's "introduced or made worse" rule and the verifier's pre-existing check do not apply.

## Output

One table, most severe first:

| # | Severity | File:line | Finding | Suggestion | Status |
| - | -------- | --------- | ------- | ---------- | ------ |

NITs skip verification unless `--resolve` is set.
`#` numbers rows from 1 so the user can refer to them. Finding and Suggestion are one short sentence each: the problem, then how to fix it. Status is ✅ when a verifier confirmed it, 🔧 when fixed, ❓ when unsure and not fixed, ✋ when it is a NIT left for the user to pick after `--resolve`, empty when not checked. Below the table, name the files the snapshot skipped. After resolving, add the test results and any decision left to the user there too.

Report the table before committing anything. If every pass comes back clean, say so in one line.
