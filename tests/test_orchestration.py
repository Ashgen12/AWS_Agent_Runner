"""The six operations and the edge cases the assignment calls out.

Edge cases covered:
- stop while waiting for a human,
- the same answer submitted twice,
- resume after a stop (no redoing, no double side effects),
- resume after a failure.
"""

from __future__ import annotations

import pytest

from runner.pipeline import step_names
from runner.state import RunState

from .conftest import AUTO, SAMPLE

STEPS = step_names()  # validate_input, normalize_record, agent_evaluate, emit_record


def advance(runner, run_id, *, decision=None, stop_at_wait=True):
    """Mimic the state machine: run steps until it waits or the run ends.

    Returns the outcome dict of the step that caused the last transition.
    """
    outcome = None
    for step in STEPS:
        outcome = runner.run_step(run_id, step, decision=decision)
        if outcome.get("action") == "wait" and stop_at_wait:
            return outcome
    return outcome


# --------------------------------------------------------------------------- #
# Happy paths
# --------------------------------------------------------------------------- #
def test_auto_run_completes_without_human(runner):
    run = runner.start(AUTO)
    outcome = advance(runner, run["run_id"])
    view = runner.status(run["run_id"])
    assert view["run"]["state"] == RunState.COMPLETED.value
    assert outcome["done"] is True
    assert all(s["status"] == "SUCCEEDED" for s in view["steps"])
    assert view["pending_requests"] == []
    # the guarded side effect happened exactly once
    assert view["side_effects"] == ["emit:rec-2002"]


def test_agent_step_pauses_then_completes_on_decision(runner):
    run = runner.start(SAMPLE)
    run_id = run["run_id"]

    outcome = advance(runner, run_id)
    assert outcome["action"] == "wait"
    view = runner.status(run_id)
    assert view["run"]["state"] == RunState.WAITING_FOR_INPUT.value

    # the wait state then registers the question + task token (pending request)
    runner.request_human(run_id, "agent_evaluate", outcome["question"], task_token="tok-1")
    view = runner.status(run_id)
    assert len(view["pending_requests"]) == 1
    assert "Approve" in view["pending_requests"][0]["question"]

    runner.submit(run_id, answer="approve", answered_by="alice")
    assert runner.status(run_id)["run"]["state"] == RunState.RUNNING.value

    # the agent step re-runs with the decision, then remaining steps proceed
    advance(runner, run_id, decision="approve")
    view = runner.status(run_id)
    assert view["run"]["state"] == RunState.COMPLETED.value
    assert view["side_effects"] == ["emit:rec-1001"]


# --------------------------------------------------------------------------- #
# Idempotency: duplicate answer
# --------------------------------------------------------------------------- #
def test_duplicate_answer_is_a_noop(runner):
    run = runner.start(SAMPLE)
    run_id = run["run_id"]
    outcome = advance(runner, run_id)
    runner.request_human(run_id, "agent_evaluate", outcome["question"], task_token="tok-1")

    first = runner.submit(run_id, answer="approve", answered_by="alice")
    assert first["duplicate"] is False

    second = runner.submit(run_id, answer="reject", answered_by="bob")
    assert second["duplicate"] is True
    assert second["request"]["answer"] == "approve"      # original wins
    assert second["request"]["answered_by"] == "alice"

    # task token was only sent once
    assert len(runner.controller.task_success) == 1


# --------------------------------------------------------------------------- #
# Stop while waiting
# --------------------------------------------------------------------------- #
def test_stop_while_waiting(runner):
    run = runner.start(SAMPLE)
    run_id = run["run_id"]
    outcome = advance(runner, run_id)
    runner.request_human(run_id, "agent_evaluate", outcome["question"], task_token="tok-1")

    run = runner.stop(run_id)
    assert run["state"] == RunState.STOPPED.value

    view = runner.status(run_id)
    assert view["pending_requests"] == []                      # invalidated
    req = view["requests"][0]
    assert req["status"] == "STOPPED"
    # the wait was failed so the state machine does not hang
    assert runner.controller.task_failure
    # the execution was asked to stop
    assert runner.controller.stopped


def test_stop_is_idempotent(runner):
    run = runner.start(SAMPLE)
    run_id = run["run_id"]
    runner.stop(run_id)
    again = runner.stop(run_id)
    assert again["state"] == RunState.STOPPED.value


# --------------------------------------------------------------------------- #
# Resume after stop: no redoing, no double side effects
# --------------------------------------------------------------------------- #
def test_resume_after_stop_skips_completed_steps(runner):
    run = runner.start(SAMPLE)
    run_id = run["run_id"]

    # complete the first two steps, then stop while waiting at the agent step
    runner.run_step(run_id, "validate_input")
    runner.run_step(run_id, "normalize_record")
    outcome = runner.run_step(run_id, "agent_evaluate")
    runner.request_human(run_id, "agent_evaluate", outcome["question"], task_token="tok-1")
    runner.stop(run_id)
    assert runner.status(run_id)["run"]["state"] == RunState.STOPPED.value

    # resume -> new execution version
    resumed = runner.resume(run_id)
    assert resumed["state"] == RunState.RUNNING.value
    assert resumed["version"] == 1
    assert (run_id, f"{run_id}-v1") in runner.controller.started

    # walking steps again: completed steps are skipped
    skip = runner.run_step(run_id, "validate_input")
    assert skip.get("skipped") is True
    skip = runner.run_step(run_id, "normalize_record")
    assert skip.get("skipped") is True

    # agent asks again (new version -> new request), answer and finish
    outcome = runner.run_step(run_id, "agent_evaluate")
    assert outcome["action"] == "wait"
    runner.request_human(run_id, "agent_evaluate", outcome["question"], task_token="tok-2")
    runner.submit(run_id, answer="approve", answered_by="alice")
    advance(runner, run_id, decision="approve")

    view = runner.status(run_id)
    assert view["run"]["state"] == RunState.COMPLETED.value
    # the emission happened exactly once across the whole life of the run
    assert view["side_effects"] == ["emit:rec-1001"]


def test_resume_does_not_duplicate_side_effect(runner):
    run = runner.start(AUTO)          # no human needed -> completes immediately
    run_id = run["run_id"]
    advance(runner, run_id)
    assert runner.status(run_id)["side_effects"] == ["emit:rec-2002"]

    # Forcing a re-run of emit_record must not emit a second time.
    runner.run_step(run_id, "emit_record")
    assert runner.status(run_id)["side_effects"] == ["emit:rec-2002"]


# --------------------------------------------------------------------------- #
# Failure and resume
# --------------------------------------------------------------------------- #
def test_failed_step_marks_run_failed_then_resume(runner):
    bad = {"name": "no id"}           # validate_input raises
    run = runner.start(bad)
    run_id = run["run_id"]
    with pytest.raises(ValueError):
        runner.run_step(run_id, "validate_input")
    assert runner.status(run_id)["run"]["state"] == RunState.FAILED.value

    resumed = runner.resume(run_id)
    assert resumed["state"] == RunState.RUNNING.value


def test_resume_rejects_completed_run(runner):
    from runner.errors import Conflict

    run = runner.start(AUTO)
    advance(runner, run["run_id"])
    with pytest.raises(Conflict):
        runner.resume(run["run_id"])


# --------------------------------------------------------------------------- #
# Status
# --------------------------------------------------------------------------- #
def test_status_reports_history_and_steps(runner):
    run = runner.start(SAMPLE)
    run_id = run["run_id"]
    outcome = advance(runner, run_id)
    runner.request_human(run_id, "agent_evaluate", outcome["question"], task_token="tok-1")

    view = runner.status(run_id)
    events = [h["event"] for h in view["history"]]
    assert "RUN_STARTED" in events
    assert "HUMAN_INPUT_REQUESTED" in events
    steps = {s["step"]: s["status"] for s in view["steps"]}
    assert steps["validate_input"] == "SUCCEEDED"
    assert steps["agent_evaluate"] == "RUNNING"