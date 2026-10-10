---
description: Run the pytest suite and report pass/fail, then summarise failures.
argument-hint: [pytest args, e.g. tests/test_store.py -k idempotent]
---

Run the test suite: `pytest -q $ARGUMENTS` (default: the whole suite).

Then:

1. Report the exact pass/fail counts from the output, verbatim.
2. If anything failed, list each failure with its assertion and the file:line,
   and state the most likely cause.
3. Do **not** mark a flaky or skipped test as passing.

The suite must not require AWS access — DynamoDB is tested with `moto` and Step
Functions with an in-process fake. If a test tries to reach real AWS, that is a
bug in the test; fix the test, not the network.
