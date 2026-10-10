"""State-machine worker: run a single step, or finalise a stop.

Invoked by Step Functions *inside* the Map iteration. Returns an action the state
machine branches on:

- ``wait``     -> the step wants a human; the state machine enters a callback wait.
- ``continue`` -> proceed to the next step.
- ``stopped``  -> stop was requested; the state machine ends the execution.
"""

from __future__ import annotations

from typing import Any

from .common import get_runner, log


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """event: {"run_id", "step", "attempt"?, "decision"?}"""
    runner = get_runner()
    run_id = event["run_id"]
    step = event["step"]
    attempt = int(event.get("attempt", 1))
    decision = event.get("decision")

    log("step_worker", run_id=run_id, step=step, attempt=attempt)
    result = runner.run_step(run_id, step, attempt=attempt, decision=decision)
    log("step_worker_result", run_id=run_id, step=step, action=result.get("action"))
    return result


def finalize_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Called after the loop to make the run COMPLETED (the worker may already have)."""
    runner = get_runner()
    run_id = event["run_id"]
    run = runner.store.get_run(run_id)
    log("finalize", run_id=run_id, state=run["state"])
    return {"run_id": run_id, "state": run["state"]}