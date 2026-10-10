---
name: add-pipeline-step
description: >-
  How to add a new step to the pipeline without breaking durability or
  idempotency. Use whenever a task says "add a step", "insert a transform",
  "add an agent/approval step", or otherwise extends the pipeline. Covers the
  step contract, the idempotency key, state-machine wiring, registration and the
  required tests.
---

# Adding a pipeline step

A step is one unit of work in the run. Steps are **resumable**: on resume the
runner must be able to skip every step already recorded `SUCCEEDED`, so a step
must be (a) individually addressable by name and (b) idempotent when repeated.

## The step contract

Every step implements:

```python
def run(ctx: StepContext) -> StepResult: ...
```

- `StepContext` carries `run_id`, `step` (its own name), `input` (the run input
  plus accumulated `prior` outputs), `attempt`, and `decision` (the human answer,
  if this attempt has one).
- `StepResult` carries `output: dict` and `side_effect: str | None`. A step that
  writes to the outside world (S3, an API, a queue) MUST declare a stable
  `side_effect` key so the ledger can suppress a duplicate.
- Steps must be **pure with respect to the runner**: no reading Step Functions
  state, no direct DynamoDB access (the store owns that).

## Checklist

1. **Name it.** Pick a stable, unique `step` name (it is the step's primary key
   component — never rename it later or history breaks).
2. **Write it** in `src/runner/pipeline.py` as a class or function with
   signature `run(ctx: StepContext) -> StepResult`.
3. **Declare its idempotency key.** For any side effect, the key must be a pure
   function of `(run_id, step, logical_operation)` — not a timestamp, not a
   random id. `store.remember_side_effect(key)` returns `True` only the first time.
4. **Register it** in the pipeline definition so the state machine includes it.
5. **Agent steps** call `agent.decide(AgentContext(...))` and return a decision;
   do not call an LLM directly.
6. **Tests** — add to `tests/test_pipeline.py` at minimum:
   - the happy path produces the expected output,
   - running the step twice does not duplicate its side effect,
   - resuming a run that stopped *before* this step runs it exactly once.
7. **Docs** — note the step in `docs/DESIGN.md` §3 if it changes the shape of the
   pipeline.

## Do not

- Do not mutate run state directly; return a `StepResult` and let the handler/store
  do it.
- Do not make a step's output depend on wall-clock time or a random value — that
  breaks idempotency checks.
- Do not add a step that can never complete if a human never answers; it must be
  `STOPPABLE` while waiting (the wait lives in the step-token, not a tight loop).

## Verify

```bash
pytest -q tests/test_pipeline.py
python -m cli start examples/step_demo.json   # exercise the new step end-to-end
```