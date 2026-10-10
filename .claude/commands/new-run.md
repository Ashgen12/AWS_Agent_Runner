---
description: Start a demo run and drive it through pause → submit → completed.
argument-hint: [path to input JSON, default examples/sample_input.json]
---

Drive one full run of the pipeline end-to-end against the deployed stack.

1. `python -m cli start ${1:-examples/sample_input.json}` — capture the run id.
2. `python -m cli status <id>` — expect `WAITING_FOR_INPUT` and a pending request.
3. Print the question the run is asking.
4. `python -m cli submit <id> --answer approve --by demo` — resume.
5. `python -m cli status <id>` — expect `COMPLETED`, every step `SUCCEEDED`, and a
   history that shows the pause and the human decision.
6. Show the final output.

Then re-run the same `submit` once more to demonstrate idempotency: it must NOT
re-run the step or duplicate any side effect.

Report the CLI output at each step. This mirrors the flow recorded in
`docs/DEMO.md`.
