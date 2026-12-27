---
name: writing-tests
description: "Load before the first edit to any test file (test_*.py, conftest.py, *.test.ts, *.spec.ts), including when a feature, bug fix or refactor needs tests and the user never mentions them. Covers what deserves a test, testing functionality instead of private helpers, regression tests that must fail first, and matching the suite's style."
---

# Writing Tests

A test is worth its maintenance cost only if it fails when the behavior it names breaks. Every rule below serves that.

## Standing rules

- **A failing test means the code is wrong.** Main is green, so a failure after your change is yours, even in a test your diff never touched. Trace the connection. The exception is code you are deliberately refactoring.
- **Never weaken a test to make it pass**: no looser assertion, no higher query count, no field turned `Optional`, no `skip`. Each one hides the bug the test just found. Fix the code or the setup.
- **A regression test must be seen failing.** Write it before the fix, or revert the fix and re-run, and paste the failure. One that has only ever passed may not exercise the bug at all. Feature tests are exempt.
- **Ask "would this fail if the change were reverted?"** for every new test. If not, it guards nothing: delete or rewrite it. The same goes for tests asserting only that a mock was called.
- **Mock dependencies, never the code under test.** Prefer real inputs through real code paths. A mock that mirrors the implementation passes whatever the implementation does.
- **Expected values come from an independent source**: a known literal, a worked example, the spec. A test that repeats the code's own calculation always passes.
- **A mock returns only what the real dependency could return.** Take its behavior from a recorded response, the docs or the types.

## What to test

Start from the functionality the change adds or modifies, not from the list of functions in the diff. List what a user or caller can now do, or what no longer breaks, and test each of those through the entry point they use: the endpoint, the task, the command, the public class or function.

Then decide for each function in the diff:

| The function                                                                        | Test                                                   |
| ----------------------------------------------------------------------------------- | ------------------------------------------------------ |
| Is the functionality: an endpoint, task, command, or library API                    | Yes, directly                                          |
| Is core logic with rules of its own: pricing, parsing, permissions, a state machine | Yes, directly, even when it sits behind an entry point |
| Is shared by several features, which rely on its contract                           | Yes, directly                                          |
| Was split out for readability or complexity, or is a small utility for one caller   | No. The caller's test covers it                        |
| Is trivial: a getter, a passthrough, plain configuration                            | No                                                     |

- A leading underscore usually means no direct test. If a private function seems to need one, reach its cases through the caller. When that takes too many combinations, it is core logic: say so, and test it as such.
- Check: if the helper were inlined or renamed with the same behavior, every test should still pass.
- Cover the happy path, then the errors and edge cases the change can actually hit (empty, boundary, None where it can arrive), and stop there. Coverage percentage is not a goal.

## Before the first test

The project's existing style beats any default here. Spend two minutes on it:

1. Find the test directory and read the test file nearest the code you're covering: function vs class style, fixture vs setup, assertion style, naming. Read a second only if the style is still unclear.
2. Read the nearest `conftest.py`, then search the others on the path and the test helpers for fixture and factory names. The fixture or factory you need probably exists.
3. Read the runner config (`pyproject.toml`, `pytest.ini`, `setup.cfg`, `jest.config.*`) for markers, plugins and flags such as `--reuse-db`.
4. Add to the existing test file for that module before creating a new one.

## Shape

- **Names read as a sentence**: `test_<what>_<condition>_<outcome>`, such as `test_login_with_wrong_password_returns_401`. The name is what a reader sees when it fails.
- **One behavior per test.** Two unrelated assertions are two tests, so one failure doesn't mask the other.
- **Arrange, act, assert separated by blank lines**, without `# Arrange` comments. Comment only a non-obvious choice, such as why a magic value or unusual setup.
- **Cases that differ only in inputs go in one `parametrize`**, with `ids=` when the values alone don't read well in the output. Copy-pasted tests drift apart.

  ```python
  @pytest.mark.parametrize(
      "amount, currency, error",
      [(-1, "USD", "must be positive"), (0, "USD", "must be positive"), (100, "XXX", "Unsupported")],
      ids=["negative", "zero", "bad-currency"],
  )
  def test_payment_with_invalid_input_raises(amount, currency, error):
      with pytest.raises(ValidationError, match=error):
          process_payment(amount=amount, currency=currency)
  ```

- **Imports at module level.** The only exceptions: testing an import error or lazy import, a circular import, an optional dependency, or an import with side effects. Keeping an import near its use is not one.
- **Fixtures**: reuse first. A fixture used by one file lives in that file; by several, in the nearest shared `conftest.py`. Prefer factory fixtures when tests need variations. `autouse` only when every test in scope needs it.

## Running

`pytest -q --tb=line` on the files you touched. Never two pytest runs at once against the same repo: shared or reused test databases collide.
