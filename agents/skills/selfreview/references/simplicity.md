# Reviewer C: Simplicity and Rules

Given the stated intent, what in the diff should not exist, and which rule in the instruction files listed in the diff file does it break?

- Reimplemented standard-library functions or existing repo helpers, unneeded dependencies, abstractions with one implementation, config for values that never change, dead code, and flexibility nobody asked for. Before calling code unused, search the whole repo for it, including config, tests and names used as strings.
- A fix at the wrong level: one caller patched while the shared function stays broken, or a special case that hides the cause. Name where the fix belongs.
- Test bloat. Every new test must guard a behavior the diff adds or a bug it fixes. Flag tests that:
  - exercise the framework, the language, or a library instead of this code;
  - cover a branch another new test already covers, or a case the intent never mentions;
  - differ from a sibling only in inputs: fold them into one `parametrize`;
  - pin implementation details (private calls, mock call order) a refactor would break without a behavior change.
- Existing tests the diff loosens: a weaker assertion, a removed case, a new skip, or a wider tolerance that the intent doesn't explain.
- Functions the diff adds that have exactly one call site: inline them unless they recurse or the caller would run past ~50 lines.
- Comments the diff adds that restate the code, narrate the change, describe old behavior, or head a section.
- Comments and docstrings that are wrong: compare each one the diff adds, or leaves next to changed code, with what the code now does.
- Every changed file, repo, doc, README section, test, logged field, alert, or health check the intent doesn't require. Each one is a revert.
- For each new pattern (a fixture, a version-gated test, an error path), find how the repo already handles the same case. A deviation from an existing convention is a finding.
- Check each changed file against every rule in the instruction files on its path and the global ones. A rule in a subdirectory's file applies only to files under that directory. Quote the rule in the finding. The intent doesn't excuse a broken rule. Skip a rule the code explicitly silences, such as with a lint ignore comment.
