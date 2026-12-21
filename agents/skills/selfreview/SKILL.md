---
name: selfreview
description: >-
  Use when the user asks to "self review", "review my changes", "review this diff", "check this before I commit", or "review your own work". Runs a correctness pass (the built-in code-review skill) alongside blast-radius, simplifier and instruction-compliance reviewers over the branch diff, and verifies findings before fixing. Prefer it over code-review for the agent's own local changes: it runs code-review itself.
---

# Self Review

Adversarial pass over your own diff before the user sees it.

## Behavior

1. Detect the base: `origin/HEAD`, else `origin/main` or `origin/master`, else local main or master. Take `git merge-base <base> HEAD`. Write `git diff <merge-base>` (commits plus staged and unstaged changes) and the contents of untracked files from `git ls-files --others --exclude-standard` into one file in the scratchpad, skipping binaries, files over ~100 KB, and secrets (`.env*`, keys). Append the paths of the instruction files that apply, because reviewers start without them: every CLAUDE.md, CLAUDE.local.md and AGENTS.md from each changed file's directory up to the repo root, the `.claude/rules/**/*.md` files whose `paths` match a changed file or that have none, and the global ones (`${CLAUDE_CONFIG_DIR:-~/.claude}/CLAUDE.md` with its `rules/`, or `~/.codex/AGENTS.md`). Include every file they import with `@`. Reviewers read that file.
2. State the intended change in one sentence, taken from the user's request, not from what you did. When no request in the session describes the change, take it from the branch's commit messages; when those don't either, ask the user. Reviewers A (when it runs) and C get it. Reviewers B and D do not, so they judge the code without the author's framing.
3. Spawn reviewers B, C and D **in the background**, one `reviewer` agent each (a general agent where that type does not exist), all with the shared brief below. It starts without CLAUDE.md, skills or MCP tools, so the prompt carries everything it needs, with every `<...>` placeholder in the brief replaced by a real path. B runs on `model: "opus"`, C and D on `model: "sonnet"`. Under ~50 changed lines, spawn two agents instead: one `opus` agent for B and D without the intent, and one `sonnet` agent for C with it.
4. While they run, do the correctness pass in the foreground: invoke the `code-review` skill with args `high`. Always pass the level, because the skill otherwise reuses the last one the user typed. It reviews the working tree against the base but does not verify its findings at this level; carry them into the table as `code-review`: important → BLOCKER, nit → NIT, pre_existing dropped. It never sees the intent, so afterwards check yourself that the diff does everything the intent asks; each gap is a BLOCKER. When that skill is not available (Codex, older Claude Code), spawn Reviewer A on `model: "opus"` alongside B, C and D instead, and skip that check: A does it.
5. When all have returned, merge duplicate findings. Verify every BLOCKER and WARN from `code-review`, B, C, D, or A, with `reviewer` agents, all on `model: "opus"` and in parallel. Every finding from A, C and your intent check, BLOCKERs included, goes to one verifier that also gets the intent. The rest get one verifier per BLOCKER (one for all of them when there are more than three) and one for all WARNs, none of them with the intent. Drop everything they refute.
6. Fix every confirmed BLOCKER with the smallest change, then report. Invoking this skill is approval for those fixes. WARN and NIT findings are reported only, never fixed without the user's pick. A fix that adds a class or new state goes to the user first.

### Later rounds

A later run in the same session reviews only what changed since the last one, unless the user asks for a full review.

- Every round, right after step 1, run `bash <this skill's base directory>/scripts/snapshot.sh` from the repo root and keep the tree id it prints, together with the merge base.
- When an earlier round has a tree id and the merge base is the same, the scratchpad file holds `git diff <earlier tree> <new tree>` instead of the branch diff. The ~50-line limit counts that diff. When the merge base moved, review the whole branch.
- Reviewer A on `model: "opus"` replaces the `code-review` skill, which can't take that diff.
- Give the verifiers the BLOCKERs and WARNs still open from the earlier table, and carry the ones that remain into the new table.

Skip this for docs-only, config-only, or single-line diffs.

When the user asks for a whole-repo review, the reviewers cover the repo instead of the diff, and these replace the matching rules above and below:

- The scratchpad file has no diff. It lists every instruction file in the repo plus the global ones, as in step 1.
- There is no intent. A and C skip their intent-based checks and run the rest.
- Checks on changed files or code cover every file. C skips the `git diff` comment lint and reads comments directly.
- Reviewer A runs on `model: "opus"` alongside B, C and D, in place of `code-review`.
- Pre-existing issues are in scope: the shared brief's "introduced or made worse" rule and the verifier's pre-existing check do not apply.
- BLOCKERs are reported, not fixed.

## Shared Brief

- Read whole changed files and the callers of changed code, not only the hunks.
- Flag only what the diff introduced or made worse. Do not flag anything the project's configured linter or type checker catches, or style preferences without a CLAUDE.md/AGENTS.md rule or an item in your checklist behind them. When citing a rule, quote it.
- Each finding: severity, `file:line`, claim, a failure scenario (concrete input or state → wrong result), and a one-line suggested fix.
- Severity is BLOCKER (ships a bug; needs a failure scenario), WARN (works but carries a risk, waste, or a convention break), or NIT. A suspected bug without a concrete failure scenario is a WARN marked unsure. Anything you're unsure about gets stated as unsure, not dropped and not inflated.
- When the diff touches tests, read `<writing-tests skill dir>/SKILL.md` (the caller fills in the absolute path).
- If nothing survives, return `clean`.

## Reviewer A: Correctness

Fallback for the `code-review` skill. Given the stated intent, does the diff actually do it?

- Reconstruct what the code does from the code alone, then compare against the stated intent. Where they diverge, the code is the bug.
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
- Test quality: for each new test, would it fail if the fix were reverted? Reason it through. A test that passes either way guards nothing. Flag anything asserting nothing, or only that a mock was called.

## Reviewer C: Simplifier

Given the stated intent, what in the diff should not exist?

- Reimplemented standard-library functions or existing repo helpers, unneeded dependencies, abstractions with one implementation, config for values that never change, dead code, and flexibility nobody asked for.
- Test bloat. Every new test must guard a behavior the diff adds or a bug it fixes. Flag tests that:
  - exercise the framework, the language, or a library instead of this code;
  - cover a branch another new test already covers, or a case the intent never mentions;
  - differ from a sibling only in inputs: fold them into one `parametrize`;
  - pin implementation details (private calls, mock call order) a refactor would break without a behavior change.
- Functions the diff adds that have exactly one call site: inline them unless they recurse or the caller would run past ~50 lines.
- Comments the diff adds that restate the code, narrate the change, describe old behavior, or head a section. Mechanical check for the narration cases:

  ```bash
  git diff <merge-base> | grep '^+[^+]' | cut -c2- | python3 -I ~/.dotfiles/agents/hooks/lib/prose_lint.py --mode comment
  ```

- Every changed file, repo, doc, README section, test, logged field, alert, or health check the intent doesn't require. Each one is a revert.
- For each new pattern (a fixture, a version-gated test, an error path), find how the repo already handles the same case. A deviation from an existing convention is a finding.

## Reviewer D: Instruction Compliance

Does the diff break a rule in the instruction files listed in the diff file?

- For each changed file, check the diff against every rule in the instruction files on its path and the global ones. A rule in a subdirectory's file applies only to files under that directory.
- Quote the rule in the finding. Skip a rule the code explicitly silences, such as with a lint ignore comment.

## Verifier

Receives the BLOCKER and WARN findings, not the intent, except the one for A's and C's findings and your intent check, which gets it. For each one, read the cited code and try to disprove it. Return CONFIRMED, REFUTED, or UNSURE with one line of evidence. A change being deliberate does not refute a finding.

- A bug: does the failure scenario reach that line, is it guarded elsewhere, is it pre-existing? A scenario that can't be traced through the code is REFUTED, except a finding marked unsure that you can't settle either way: keep it as unsure.
- A rule or convention violation: does the quoted rule exist, does it apply to that file, and does the diff break it? It needs no failure scenario.
- Unneeded code: does the intent require it, or does anything else use it?

## Output

One table, most severe first:

| # | Severity | File:line | Finding | Suggestion | Status |
| - | -------- | --------- | ------- | ---------- | ------ |

NITs skip verification.
`#` numbers rows from 1 so the user can refer to them. Finding and Suggestion are one short sentence each: the problem, then how to fix it. Status is ✅ when a verifier confirmed it, 🔧 when fixed, ❓ when unsure, empty when not checked.

Report the table before committing anything. If every pass comes back clean, say so in one line.
