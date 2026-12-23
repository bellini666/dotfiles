---
name: selfreview
description: >-
  Use when the user asks to "self review", "review my changes", "review this diff", "check this before I commit", or "review your own work". Runs correctness, blast-radius and simplicity/rules reviewers over the branch diff and verifies their findings with separate agents. Reports only; pass `--resolve` to also fix every finding that isn't wrong. Prefer it over code-review for the agent's own local changes.
---

# Self Review

Adversarial pass over your own diff before the user sees it.

By default it only reports: change nothing, not even a confirmed BLOCKER. With `--resolve` in the arguments, or when the user asks for the fixes in words, also run **Resolve** below.

## Behavior

1. Detect the base: `origin/HEAD`, else `origin/main` or `origin/master`, else local main or master. Take `git merge-base <base> HEAD`. Write `git diff <merge-base>` (commits plus staged and unstaged changes) and the contents of untracked files from `git ls-files --others --exclude-standard` into one file in the scratchpad, skipping binaries, files over ~100 KB, and secrets (`.env*`, keys). Append the paths of the instruction files that apply, because reviewers start without them: every CLAUDE.md, CLAUDE.local.md and AGENTS.md from each changed file's directory up to the repo root, the `.claude/rules/**/*.md` files whose `paths` match a changed file or that have none, and the global ones (`${CLAUDE_CONFIG_DIR:-~/.claude}/CLAUDE.md` with its `rules/`, or `~/.codex/AGENTS.md`). Include every file they import with `@`. Reviewers read that file.
2. State the intended change in one sentence, taken from the user's request, not from what you did. When no request in the session describes the change, take it from the branch's commit messages; when those don't either, ask the user. Reviewers A and C get it. Reviewer B does not, so it judges the code without the author's framing.
3. Spawn reviewers A, B and C **in the background**, one `reviewer` agent each (a general agent where that type does not exist), all with the shared brief below. It starts without CLAUDE.md, skills or MCP tools, so the prompt carries everything it needs, with every `<...>` placeholder in the brief replaced by a real path. A and B run on `model: "opus"`, C on `model: "sonnet"`. Always pass the model, because the default for subagents may be a weaker one. Under ~50 changed lines, spawn two agents instead: one `opus` agent for A and B with the intent, and one `sonnet` agent for C.
4. When all have returned, merge duplicate findings, then verify every BLOCKER and WARN, plus the NITs with `--resolve`. Use at most two `reviewer` agents on `model: "opus"`, in parallel: one gets the findings from A and C with the intent, the other gets B's without it. A finding that B and another reviewer both raised goes to B's verifier. Skip a verifier that has no findings. When one agent did A and B, a single verifier with the intent takes everything.
5. Never judge a finding yourself in place of a verifier: you wrote the code. If a verifier can't run, leave its findings unchecked and say so in the report.
6. Drop what the verifiers refute, apply their corrected severities, and report. With `--resolve`, resolve first, then report.

Skip the review for docs-only, config-only, or single-line diffs.

### Resolve

`--resolve` is the user's approval to fix every finding, NITs included, that the verifiers did not refute.

1. Run `bash <this skill's base directory>/scripts/snapshot.sh` from the repo root and keep the tree id.
2. Fix each finding at its root cause with the smallest change. Leave a finding open only when fixing it needs a decision that is the user's, such as a change in product behavior the intent doesn't settle, and name that decision in the report.
3. Run the tests that cover the changed code.
4. Take another snapshot. Send `git diff <tree before> <tree after>` and the findings it fixes to one `reviewer` agent on `model: "opus"`: does each fix work, and does the diff add a new bug?
5. If it finds a problem, fix it and repeat steps 3 and 4 once. Report whatever is still open after that.

When the user picks findings from an earlier report to fix, run the same steps for those.

### Later rounds

A later run in the same session reviews only what changed since the last one, unless the user asks for a full review.

- Every round, right after step 1, run `bash <this skill's base directory>/scripts/snapshot.sh` from the repo root and keep the tree id it prints, together with the merge base.
- When an earlier round has a tree id and the merge base is the same, the scratchpad file holds `git diff <earlier tree> <new tree>` instead of the branch diff. The ~50-line limit counts that diff. When the merge base moved, review the whole branch.
- Give the verifiers the findings they would check that are still open from the earlier table, and carry the ones that remain into the new table.

When the user asks for a whole-repo review, the reviewers cover the repo instead of the diff, and these replace the matching rules above and below:

- The scratchpad file has no diff. It lists every instruction file in the repo plus the global ones, as in step 1.
- There is no intent. A and C skip their intent-based checks and run the rest.
- Checks on changed files or code cover every file.
- Pre-existing issues are in scope: the shared brief's "introduced or made worse" rule and the verifier's pre-existing check do not apply.

## Shared Brief

- Read whole changed files, not only the hunks.
- Flag only what the diff introduced or made worse. Do not flag anything the project's configured linter or type checker catches, or style preferences without a CLAUDE.md/AGENTS.md rule or an item in your checklist behind them. When citing a rule, quote it.
- Each finding: severity, `file:line`, claim, a failure scenario (concrete input or state → wrong result), and a one-line suggested fix.
- Severity is BLOCKER (ships a bug; needs a failure scenario), WARN (works but carries a risk, waste, or a convention break), or NIT. A finding with a concrete failure scenario is at least a WARN. A suspected bug without a concrete failure scenario is a WARN marked unsure. Anything you're unsure about gets stated as unsure, not dropped and not inflated.
- When the diff touches tests, read `<writing-tests skill dir>/SKILL.md` (the caller fills in the absolute path).
- If nothing survives, return `clean`.

## Reviewer A: Correctness

Given the stated intent, does the diff actually do it?

- Reconstruct what the code does from the code alone, then compare against the stated intent. Where they diverge, the code is the bug. Anything the intent asks for that the diff doesn't do is a BLOCKER.
- For every line the diff deletes or replaces, name the behavior it protected and find where the new code keeps it. If you can't, that is a finding: a removed guard, a dropped error path, a narrowed validation, a deleted test that covered a real case.
- Leave callers outside the diff to the blast-radius reviewer.
- Walk the edge cases: empty input, null, zero, boundary values, concurrent callers, the retry path.
- Error handling: is anything swallowed, and does a failure mid-way leave partial state behind?
- Transaction and lock ordering: a commit outside the lock protecting its rows is a race; two paths taking locks in opposite orders deadlock.
- Are parameters threaded correctly, with no semantically distinct params receiving the same value?
- Security in the new code: injection (SQL, shell, template), a new endpoint or task without an authz check, secrets or PII written to logs or errors, unsafe deserialization (`pickle`, `yaml.load`).

## Reviewer B: Blast Radius

What outside the diff does this break or slow down?

- Name the one fact this change's safety depends on (for example, "no caller passes None here"). Prove it by running the real code in a throwaway script or an existing test, and include the output. If you can't run it, mark it unproven.
- Find every existing caller of each changed function or endpoint. Does the new behavior still satisfy them?
- Changed signatures, return types, or exception types that callers depend on.
- Unbounded work: unbounded querysets, `bulk_create` without batching, loops over unbounded input.
- Work done inside a lock or transaction that could be done outside it.
- Missing indexes for new filter/order columns.
- Deploy safety: migrations the old code can't run against, data migrations without a reverse, changed Celery task signatures while old messages are still queued, changed API or serializer contracts.
- Silent failures the diff adds: a broad `except` or `contextlib.suppress`, an error caught and only logged before execution continues, a default returned on error, a fallback that hides why the primary path failed, retries that give up without raising, `.get()` defaults hiding a key that must exist. For each catch, list the unrelated errors it would also swallow.
- Missing tests: for each behavior the diff changes, is there a test that would fail if it broke? A missing one is a WARN, even when the code is correct.
- Test quality: for each new test, would it fail if the fix were reverted? Reason it through. A test that passes either way guards nothing. Flag anything asserting nothing, or only that a mock was called.

## Reviewer C: Simplicity and Rules

Given the stated intent, what in the diff should not exist, and which rule in the instruction files listed in the diff file does it break?

- Reimplemented standard-library functions or existing repo helpers, unneeded dependencies, abstractions with one implementation, config for values that never change, dead code, and flexibility nobody asked for.
- Test bloat. Every new test must guard a behavior the diff adds or a bug it fixes. Flag tests that:
  - exercise the framework, the language, or a library instead of this code;
  - cover a branch another new test already covers, or a case the intent never mentions;
  - differ from a sibling only in inputs: fold them into one `parametrize`;
  - pin implementation details (private calls, mock call order) a refactor would break without a behavior change.
- Functions the diff adds that have exactly one call site: inline them unless they recurse or the caller would run past ~50 lines.
- Comments the diff adds that restate the code, narrate the change, describe old behavior, or head a section.
- Every changed file, repo, doc, README section, test, logged field, alert, or health check the intent doesn't require. Each one is a revert.
- For each new pattern (a fixture, a version-gated test, an error path), find how the repo already handles the same case. A deviation from an existing convention is a finding.
- Check each changed file against every rule in the instruction files on its path and the global ones. A rule in a subdirectory's file applies only to files under that directory. Quote the rule in the finding. The intent doesn't excuse a broken rule. Skip a rule the code explicitly silences, such as with a lint ignore comment.

## Verifier

Receives findings to check, with the intent only when they come from A or C. For each one, read the cited code and try to disprove it. Return CONFIRMED, REFUTED, or UNSURE, the severity it deserves, and one line of evidence.

- REFUTED means the claim is factually wrong, or the intent requires what it objects to. When the problem is real but overstated, return CONFIRMED with a lower severity. A change being deliberate does not refute a finding.
- A bug: does the failure scenario reach that line, is it guarded elsewhere, is it pre-existing? A scenario that can't be traced through the code is REFUTED, except a finding marked unsure that you can't settle either way: keep it as unsure.
- A rule or convention violation: does the quoted rule exist, does it apply to that file, and does the diff break it? It needs no failure scenario.
- Unneeded code: does the intent require it, or does anything else use it?

## Output

One table, most severe first:

| # | Severity | File:line | Finding | Suggestion | Status |
| - | -------- | --------- | ------- | ---------- | ------ |

NITs skip verification unless `--resolve` is set.
`#` numbers rows from 1 so the user can refer to them. Finding and Suggestion are one short sentence each: the problem, then how to fix it. Status is ✅ when a verifier confirmed it, 🔧 when fixed, ❓ when unsure and not fixed, empty when not checked. After resolving, add the test results and any decision left to the user below the table.

Report the table before committing anything. If every pass comes back clean, say so in one line.
