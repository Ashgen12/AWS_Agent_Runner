---
description: Add a new, idempotent, resumable step to the pipeline.
argument-hint: <step-name> [one-line description of what it does]
---

Add a new pipeline step named `$1`.

Follow the `add-pipeline-step` skill exactly. In short:

1. Read `src/runner/pipeline.py` and `src/runner/handlers/` to match the existing
   step contract (`run(ctx: StepContext) -> StepResult`).
2. Implement `$1` in `src/runner/pipeline.py`. Description: $ARGUMENTS
3. Give it a stable idempotency key for any side effect, and register it in the
   pipeline definition.
4. Add tests to `tests/test_pipeline.py`: happy path, run-twice (no duplicate side
   effect), and resume-past-the-stop-point (runs exactly once).
5. Run `pytest -q` and report the result verbatim.

Do not touch run-state transitions by hand; use `state.py`. Do not call an LLM
except through `Agent.decide`.
