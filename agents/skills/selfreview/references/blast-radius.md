# Reviewer B: Blast Radius

What outside the diff does this break or slow down?

- Name the one fact this change's safety depends on (for example, "no caller passes None here"). Prove it by running the real code in a throwaway script or an existing test, and include the output. If you can't run it, mark it unproven.
- Find every existing caller of each changed function or endpoint. Does the new behavior still satisfy them?
- Changed signatures, return types, or exception types that callers depend on.
- Judge performance against the load the repo really has, from its README, deploy config and data sizes. Say which load you assumed.
- Unbounded work: unbounded querysets, `bulk_create` without batching, loops over unbounded input.
- Work done inside a lock or transaction that could be done outside it.
- Missing indexes for new filter/order columns.
- Deploy safety: migrations the old code can't run against, data migrations without a reverse, changed Celery task signatures while old messages are still queued, changed API or serializer contracts.
- Silent failures the diff adds: a broad `except` or `contextlib.suppress`, an error caught and only logged before execution continues, a default returned on error, a fallback that hides why the primary path failed, retries that give up without raising, `.get()` defaults hiding a key that must exist. For each catch, list the unrelated errors it would also swallow.
- Missing tests: for each behavior the diff changes, is there a test that would fail if it broke? A missing one is a WARN, even when the code is correct.
- Test quality: for each new test, would it fail if the fix were reverted? Reason it through. A test that passes either way guards nothing. Flag anything asserting nothing, or only that a mock was called.
