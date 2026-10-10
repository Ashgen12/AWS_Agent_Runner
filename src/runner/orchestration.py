"""The runner's control plane.

This module contains the actual behaviour behind every operation — Start, Request
human input, Submit decision, Stop, Resume, Status — expressed as plain functions
over the ``Store`` so they are unit-testable without Step Functions. The Step
Functions state machine is a thin durability layer on top: it calls ``run_step``
and ``request_human`` and waits, but the *decisions* live here.

Two ideas carry the whole design:

1. **Checkpointed steps.** ``run_step`` skips any step already recorded
   ``SUCCEEDED``. Resume can therefore restart the state machine *from the top*
   and still not redo completed work.
2. **Conditional-write idempotency.** Every mutation in ``Store`` is guarded, so a
   duplicate Start, a duplicate answer, or a replayed step is a no-op that returns
   the existing value instead of a second side effect.
"""

from __future__ import annotations

from typing import Any

import boto3

from .config import Config
from .errors import Conflict, NotFound
from .ids import execution_id, new_run_id, now_iso, request_id
from .pipeline import PIPELINE, STEP_LOOKUP, StepContext, next_step, step_names
from .state import RunState, StepState, is_resumable

# --------------------------------------------------------------------------- #
# Step Functions control (start / stop / send task result)
# --------------------------------------------------------------------------- #
class StepFunctionsController:
    """The only place that talks to the Step Functions API."""

    def __init__(self, state_machine_arn: str, *, client: Any | None = None, region: str | None = None):
        self._arn = state_machine_arn
        self._client = client or boto3.client("stepfunctions", region_name=region)

    def start(self, run_id: str, version: int) -> str:
        resp = self._client.start_execution(
            stateMachineArn=self._arn,
            name=execution_id(run_id, version),
            input=_dumps({"run_id": run_id}),
        )
        return resp["executionArn"]

    def stop(self, execution_arn: str, reason: str = "Stopped by operator") -> None:
        try:
            self._client.stop_execution(executionArn=execution_arn, error="Stopped", cause=reason)
        except self._client.exceptions.ExecutionDoesNotExist:
            pass

    def send_success(self, task_token: str, output: dict[str, Any]) -> None:
        self._client.send_task_success(taskToken=task_token, output=_dumps(output))

    def send_failure(self, task_token: str, error: str, cause: str = "") -> None:
        self._client.send_task_failure(taskToken=task_token, error=error, cause=cause)


def _dumps(obj: dict[str, Any]) -> str:
    import json

    return json.dumps(obj)


# --------------------------------------------------------------------------- #
# Runner — the six operations
# --------------------------------------------------------------------------- #
class Runner:
    def __init__(self, store, config: Config, controller: StepFunctionsController, agent) -> None:
        self.store = store
        self.config = config
        self.controller = controller
        self.agent = agent

    # ---- Start ---------------------------------------------------------- #
    def start(self, run_input: dict[str, Any], *, run_id: str | None = None) -> dict[str, Any]:
        run_id = run_id or new_run_id()
        run = self.store.create_run(run_id, run_input)
        if run.get("state") == RunState.RUNNING.value and not run.get("execution_arn"):
            arn = self.controller.start(run_id, run["version"])
            self.store.update_run_state(
                run_id, RunState.RUNNING, allowed_from=[RunState.RUNNING],
                extra={"execution_arn": arn},
            )
            run = self.store.get_run(run_id)
        return run

    # ---- Status --------------------------------------------------------- #
    def status(self, run_id: str) -> dict[str, Any]:
        return self.store.full_run_view(run_id)

    # ---- Worker: run one step (called by the state machine) ------------- #
    def run_step(
        self, run_id: str, step: str, *, attempt: int = 1, decision: Any = None
    ) -> dict[str, Any]:
        run = self.store.get_run(run_id)

        # 1. Stop requested? Finalise and tell the state machine to end.
        if run.get("stop_requested") or run.get("state") == RunState.STOPPING.value:
            return self._finalize_stop(run)

        # 2. Already done? Skip — this is what makes resume cheap.
        existing = self.store.get_step(run_id, step)
        if existing and existing.get("status") == StepState.SUCCEEDED.value:
            return {"action": "continue", "step": step, "skipped": True,
                    "output": existing.get("output")}

        spec = STEP_LOOKUP.get(step)
        if spec is None:
            raise NotFound(f"unknown step {step}")

        self.store.start_step(run_id, step, attempt)
        self.store.set_current_step(run_id, step)

        prior = self._prior_outputs(run_id)
        ctx = StepContext(
            run_id=run_id,
            step=step,
            input=run["input"],
            prior=prior,
            attempt=attempt,
            decision=decision,
            agent_decide=self.agent.decide if spec.is_agent else None,
        )

        try:
            result = spec.fn(ctx)
        except Exception as e:  # noqa: BLE001 - recorded, then re-raised for SFN retry
            self.store.fail_step(run_id, step, str(e), attempt=attempt)
            self._mark_failed(run_id)
            raise

        # 3. Agent asked for a human: pause here (token is created by request_human).
        if result.needs_human:
            self.store.update_run_state(
                run_id, RunState.WAITING_FOR_INPUT,
                allowed_from=[RunState.RUNNING],
            )
            return {"action": "wait", "step": step, "attempt": attempt,
                    "question": result.question}

        # 4. Guarded side effect: only the first time.
        if result.side_effect is not None:
            first = self.store.remember_side_effect(run_id, result.side_effect)
            if not first:
                existing = self.store.get_step(run_id, step) or {}
                return {"action": "continue", "step": step, "output": existing.get("output")}

        self.store.complete_step(
            run_id, step, result.output, attempt=attempt, side_effect_key=result.side_effect
        )

        nxt = next_step(step)
        if nxt is None:
            self.store.update_run_state(
                run_id, RunState.COMPLETED,
                allowed_from=[RunState.RUNNING, RunState.WAITING_FOR_INPUT],
                extra={"output": self._aggregate_output(run_id)},
            )
            return {"action": "continue", "step": step, "done": True, "output": result.output}
        return {"action": "continue", "step": step, "next": nxt, "output": result.output}

    # ---- Request human input (called by the wait state, holds the token) - #
    def request_human(
        self, run_id: str, step: str, question: str, task_token: str, *, attempt: int = 1
    ) -> dict[str, Any]:
        run = self.store.get_run(run_id)
        rid = request_id_with_version(run_id, step, run["version"], attempt)
        req = self.store.create_request(run_id, rid, step, question, task_token)
        return {"request_id": req["request_id"], "question": req["question"], "status": req["status"]}

    # ---- Submit human decision ----------------------------------------- #
    def submit(
        self, run_id: str, *, answer: Any, answered_by: str = "unknown",
        request_id_: str | None = None,
    ) -> dict[str, Any]:
        run = self.store.get_run(run_id)
        rid = request_id_ or run.get("pending_request_id")
        if not rid:
            # No pending request. Could be a duplicate/retried answer arriving after
            # the first was already resolved — report the original, don't error.
            last = self.store.latest_resolved_request(run_id)
            if last is not None:
                return {"request": last, "duplicate": True}
            raise NotFound(f"run {run_id} has no pending human-input request")

        req, first_time = self.store.resolve_request(run_id, rid, answer, answered_by)
        if not first_time:
            # Duplicate answer: report the original decision, do nothing else.
            return {"request": req, "duplicate": True}

        run = self.store.get_run(run_id)
        if run.get("stop_requested"):
            return {"request": req, "stopped": True}

        # Move the run back to RUNNING; the wait state's token resumes it.
        try:
            self.store.update_run_state(
                run_id, RunState.RUNNING,
                allowed_from=[RunState.WAITING_FOR_INPUT],
            )
        except Conflict:
            pass  # already resumed by a concurrent submit; fine
        if req.get("task_token"):
            self.controller.send_success(req["task_token"], {"decision": answer, "answered_by": answered_by})
        return {"request": req, "duplicate": False}

    # ---- Stop ----------------------------------------------------------- #
    def stop(self, run_id: str, *, reason: str = "Stopped by operator") -> dict[str, Any]:
        run = self.store.get_run(run_id)
        state = RunState(run["state"])
        if state in (RunState.STOPPED, RunState.COMPLETED):
            return run  # idempotent

        # Invalidate any pending request and end its wait via the token.
        rid = run.get("pending_request_id")
        if rid:
            req = self.store.get_request(run_id, rid)
            self.store.invalidate_request(run_id, rid, reason)
            self.controller.send_failure(req["task_token"], "Stopped", reason)

        # Abort the running execution, if any.
        if run.get("execution_arn"):
            self.controller.stop(run["execution_arn"], reason)

        # Drive the state machine into STOPPED (RUNNING/WAITING -> STOPPING -> STOPPED).
        if state in (RunState.RUNNING, RunState.WAITING_FOR_INPUT):
            self.store.update_run_state(
                run_id, RunState.STOPPING,
                allowed_from=[RunState.RUNNING, RunState.WAITING_FOR_INPUT],
                extra={"stop_requested": True},
            )
            self.store.update_run_state(run_id, RunState.STOPPED, allowed_from=[RunState.STOPPING])
        return self.store.get_run(run_id)

    # ---- Resume --------------------------------------------------------- #
    def resume(self, run_id: str) -> dict[str, Any]:
        run = self.store.get_run(run_id)
        if not is_resumable(run["state"]):
            raise Conflict(f"run {run_id} is {run['state']}; only STOPPED or FAILED can resume")

        version = int(run["version"]) + 1
        self.store.update_run_state(
            run_id, RunState.RUNNING,
            allowed_from=[RunState.STOPPED, RunState.FAILED],
            extra={"version": version, "stop_requested": False, "execution_arn": None},
        )
        self.store.append_history(run_id, "RUN_RESUMED", {"version": version})
        arn = self.controller.start(run_id, version)
        self.store.update_run_state(
            run_id, RunState.RUNNING, allowed_from=[RunState.RUNNING], extra={"execution_arn": arn}
        )
        return self.store.get_run(run_id)

    # ---- internals ------------------------------------------------------ #
    def _finalize_stop(self, run: dict[str, Any]) -> dict[str, Any]:
        run_id = run["run_id"]
        state = RunState(run["state"])
        if state in (RunState.RUNNING, RunState.WAITING_FOR_INPUT):
            self.store.append_history(run_id, "RUN_STOPPED", {"reason": "operator"})
            self.store.update_run_state(
                run_id, RunState.STOPPING,
                allowed_from=[RunState.RUNNING, RunState.WAITING_FOR_INPUT],
                extra={"stop_requested": True},
            )
            self.store.update_run_state(run_id, RunState.STOPPED, allowed_from=[RunState.STOPPING])
        return {"action": "stopped", "step": run.get("current_step")}

    def _mark_failed(self, run_id: str) -> None:
        run = self.store.get_run(run_id)
        try:
            self.store.update_run_state(
                run_id, RunState.FAILED,
                allowed_from=[RunState.RUNNING, RunState.WAITING_FOR_INPUT],
            )
        except Conflict:
            pass

    def _prior_outputs(self, run_id: str) -> dict[str, Any]:
        view = self.store.full_run_view(run_id)
        out: dict[str, Any] = {}
        for s in view["steps"]:
            if s.get("status") == StepState.SUCCEEDED.value and s.get("output") is not None:
                out[s["step"]] = s["output"]
        return out

    def _aggregate_output(self, run_id: str) -> dict[str, Any]:
        return {"steps": self._prior_outputs(run_id)}


def request_id_with_version(run_id: str, step: str, version: int, attempt: int) -> str:
    """A request id unique per (run, step, run-version, attempt).

    Including the run version matters: after a resume the agent may legitimately
    ask again, and it must produce a *new* pending request rather than colliding
    with the stopped one from the previous version.
    """
    return f"{run_id}:{step}:v{version}:a{attempt}"


__all__ = ["Runner", "StepFunctionsController", "PIPELINE", "step_names"]
