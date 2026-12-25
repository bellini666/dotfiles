# Reviewer A: Correctness

Given the stated intent, does the diff actually do it?

- Reconstruct what the code does from the code alone, then compare against the stated intent. Where they diverge, the code is the bug. Anything the intent asks for that the diff doesn't do is a BLOCKER.
- For every line the diff deletes or replaces, name the behavior it protected and find where the new code keeps it. If you can't, that is a finding: a removed guard, a dropped error path, a narrowed validation, a deleted test that covered a real case.
- Leave callers outside the diff to the blast-radius reviewer.
- Walk the edge cases: empty input, null, zero, concurrent callers, the retry path. At every limit, try the values just below and just above it.
- Error handling: is anything swallowed, and does a failure mid-way leave partial state behind?
- Transaction and lock ordering: a commit outside the lock protecting its rows is a race; two paths taking locks in opposite orders deadlock.
- Are parameters threaded correctly, with no semantically distinct params receiving the same value?
- Security in the new code and in every guard the diff removes. Start from the least privileged attacker who can reach it, then look for:
  - Access: compare each new endpoint or task with its siblings for authentication, authorization, object and tenant ownership, CSRF protection, and limits.
  - Input reaching a dangerous call: injection (SQL, shell, template), XSS, SSRF, path traversal, unsafe deserialization (`pickle`, `yaml.load`).
  - Checks that fail open: an error, a timeout, or a missing setting that lets the request through.
  - Tokens and signatures: a skipped or partial check, a missing expiry, predictable randomness.
  - Exposure: secrets or PII written to logs or errors, a serializer or response that returns more fields than the caller may see.

  Each security finding names the attacker, the input they control, the missing check, and what they gain. Without all four, mark it unsure.
