---
name: selfreview
description: >-
  Use when the user asks to "self review", "review my changes", "review this diff", "check this before I commit", or "review your own work". Runs a correctness pass (the built-in code-review skill) alongside blast-radius, simplifier and instruction-compliance reviewers over the branch diff, and verifies findings before fixing. Prefer it over code-review or ponytail-review for the agent's own local changes: it runs code-review itself.
---

# Self Review

Adversarial pass over your own diff before the user sees it.

## Behavior

1. Detect base branch (main or master) and take `git merge-base <base> HEAD`. Write `git diff <merge-base>` (commits plus staged and unstaged changes) and the contents of untracked files from `git ls-files --others --exclude-standard` into one file in the scratchpad. Append the paths of the instruction files that apply: every CLAUDE.md and AGENTS.md from each changed file's directory up to the repo root, plus the global ones. Reviewers read that file.
2. State the intended change in one sentence. Reviewers A (when it runs) and C get it. Reviewers B and D do not, so they judge the code without the author's framing.
3. Spawn reviewers B, C and D **in the background**, one agent each, all with the shared brief below. B runs on `model: "opus"`, C and D on `model: "sonnet"`. Under ~50 changed lines, spawn one agent that runs all three checklists instead.
4. While they run, do the correctness pass in the foreground: invoke the `code-review` skill with args `high`. Always pass the level, because the skill otherwise reuses the last one the user typed. It reviews the working tree against the base and verifies its own findings; carry them into the table as `code-review`, verified. When that skill is not available (Codex, older Claude Code), spawn Reviewer A on `model: "opus"` alongside B and C instead.
5. Verify every BLOCKER and WARN from B, C, D, or A: one verifier per BLOCKER and one for all WARNs together, all on `model: "opus"` and in parallel. Drop everything they refute.
6. Fix every confirmed BLOCKER with the smallest change, then report. Invoking this skill is approval for those fixes. WARN and NIT findings are reported only, never fixed without the user's pick. A fix that adds a class or new state goes to the user first.

Skip this for docs-only, config-only, or single-line diffs. When the user asks for a whole-repo review, the reviewers cover the repo instead of the diff.

## Shared Brief

- Read whole changed files and the callers of changed code, not only the hunks.
- Do not flag pre-existing issues on lines the diff leaves alone, anything a linter or type checker catches, or style preferences without a CLAUDE.md/AGENTS.md rule behind them. When citing a rule, quote it.
- Each finding: severity, `file:line`, claim, a failure scenario (concrete input or state → wrong result), and a one-line suggested fix. A BLOCKER without a concrete failure scenario is a WARN.
- Load **writing-tests** when the diff touches tests.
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

- Find every existing caller of each changed function or endpoint. Does the new behavior still satisfy them?
- Changed signatures, return types, or exception types that callers depend on.
- Unbounded work: unbounded querysets, `bulk_create` without batching, loops over unbounded input.
- Work done inside a lock or transaction that could be done outside it.
- Missing indexes for new filter/order columns.
- Silent failures the diff adds: a broad `except` or `contextlib.suppress`, an error caught and only logged before execution continues, a default returned on error, a fallback that hides why the primary path failed, retries that give up without raising, `.get()` defaults hiding a key that must exist. For each catch, list the unrelated errors it would also swallow.
- Test quality: for each new test, would it fail if the fix were reverted? Reason it through. A test that passes either way guards nothing. Flag anything asserting nothing, or only that a mock was called.

## Reviewer C: Simplifier

Given the stated intent, what in the diff should not exist?

- Run `ponytail-review` on the diff first and carry its findings over as WARN. Without that skill, check directly for reimplemented standard-library functions, unneeded dependencies, abstractions with one implementation, config for values that never change, and flexibility nobody asked for.
- Test bloat, which `ponytail-review` skips. Every new test must guard a behavior the diff adds or a bug it fixes. Flag tests that:
  - exercise the framework, the language, or a library instead of this code;
  - cover a branch another new test already covers, or a case the intent never mentions;
  - differ from a sibling only in inputs: fold them into one `parametrize`;
  - pin implementation details (private calls, mock call order) a refactor would break without a behavior change.
- Functions the diff adds that have exactly one call site: inline them unless they recurse or the caller would run past ~50 lines.
- Comments the diff adds that restate the code, narrate the change, describe old behavior, or head a section. Mechanical check for the narration cases:

  ```bash
  git diff <merge-base> | grep '^+[^+]' | cut -c2- | python3 -I <humanizer skill dir>/scripts/prose_lint.py --mode comment
  ```

- Every changed file, repo, doc, README section, test, logged field, alert, or health check the intent doesn't require. Each one is a revert.
- For each new pattern (a fixture, a version-gated test, an error path), find how the repo already handles the same case. A deviation from an existing convention is a finding.

## Reviewer D: Instruction Compliance

Does the diff break a rule in the instruction files listed in the diff file?

- For each changed file, check the diff against every rule in the instruction files on its path and the global ones. A rule in a subdirectory's file applies only to files under that directory.
- Quote the rule in the finding. Skip a rule the code explicitly silences, such as with a lint ignore comment.

## Verifier

Receives the BLOCKER and WARN findings, not the intent. For each one, read the cited code and try to disprove it. Return CONFIRMED or REFUTED with one line of evidence. A change being deliberate does not refute a finding.

- A bug: does the failure scenario reach that line, is it guarded elsewhere, is it pre-existing? A scenario that can't be traced through the code is REFUTED.
- A rule or convention violation: does the quoted rule exist, does it apply to that file, and does the diff break it? It needs no failure scenario.

## Output

One table, most severe first:

| # | Severity | File:line | Finding | Suggestion | Verified |
| - | -------- | --------- | ------- | ---------- | -------- |

Severity is BLOCKER (ships a bug), WARN (works but violates a convention), or NIT. NITs skip verification.
`#` numbers rows from 1 so the user can refer to them. Finding and Suggestion are one short sentence each: the problem, then how to fix it. Verified is ✅ when a verifier or `code-review` confirmed it, empty when not checked.
Anything a reviewer is unsure about gets stated as unsure, not dropped and not inflated.

Report the table before committing anything. If every pass comes back clean, say so in one line.
