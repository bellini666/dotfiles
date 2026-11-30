---
name: writing-tests
description: "Use when the user asks to 'write tests', 'add tests', 'create test cases', 'cover this with tests', 'unit tests', 'integration tests', 'test coverage', 'test this function', 'fix failing tests', or when implementing tests as part of a feature or bug fix task, even when tests are only one step of a larger change. Covers matching the suite's existing style, regression tests that must fail first, parametrize over copies, and what never to weaken."
---

# Writing Tests

A test is worth its maintenance cost only if it fails when the behavior it names breaks. Every rule below serves that.

## Standing rules

- **A failing test means the code is wrong.** Main is green, so a failure after your change is yours, even in a test your diff never touched. Trace the connection. The exception is code you are deliberately refactoring.
- **Never weaken a test to make it pass**: no looser assertion, no higher query count, no field turned `Optional`, no `skip`. Each one hides the bug the test just found. Fix the code or the setup.
- **A regression test must be seen failing.** Write it before the fix, or revert the fix and re-run, and paste the failure. One that has only ever passed may not exercise the bug at all. Feature tests are exempt.
- **Ask "would this fail if the change were reverted?"** for every new test. If not, it guards nothing: delete or rewrite it. The same goes for tests asserting only that a mock was called.
- **Mock dependencies, never the code under test.** Prefer real inputs through real code paths. A mock that mirrors the implementation passes whatever the implementation does.
- **Test behavior through the public surface.** Tests that pin private helpers or call order break on every refactor without catching a bug. Skip trivial code entirely.

## Before the first test

The project's existing style beats any default here. Spend two minutes on it:

1. Find the test directory and read two or three test files near the code you're covering: function vs class style, fixture vs setup, assertion style, naming.
2. Read every `conftest.py` on the path and the test helpers. The fixture or factory you need probably exists.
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

## What to cover

Cover the behavior the change adds or the bug it fixes, and stop there: the happy path, then the error conditions and edge cases the change can actually hit (empty, boundary, None where it can arrive). Coverage percentage is not a goal. One parametrized test beats five near-copies.

## Running

`pytest -q --tb=line` on the files you touched. Never two pytest runs at once against the same repo: shared or reused test databases collide.
