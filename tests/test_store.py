"""Store-level tests: the idempotency primitives that everything else relies on."""

from __future__ import annotations

import pytest

from runner.errors import Conflict
from runner.state import RequestStatus, RunState, StepState


def test_create_run_is_idempotent(store):
    a = store.create_run("run-1", {"id": "x"})
    b = store.create_run("run-1", {"id": "x"})  # same id again
    assert a["run_id"] == b["run_id"]
    assert b["state"] == RunState.RUNNING.value
    # history recorded exactly one RUN_STARTED
    starts = [h for h in store.get_history("run-1") if h["event"] == "RUN_STARTED"]
    assert len(starts) == 1


def test_complete_step_second_time_is_noop(store):
    store.create_run("run-1", {"id": "x"})
    store.start_step("run-1", "s", 1)
    first = store.complete_step("run-1", "s", {"v": 1}, attempt=1)
    second = store.complete_step("run-1", "s", {"v": 1}, attempt=1)
    assert first is True
    assert second is False  # already succeeded
    assert store.get_step("run-1", "s")["status"] == StepState.SUCCEEDED.value


def test_side_effect_ledger_only_first_time(store):
    store.create_run("run-1", {"id": "x"})
    assert store.remember_side_effect("run-1", "emit:x") is True
    assert store.remember_side_effect("run-1", "emit:x") is False
    assert store.side_effect_seen("run-1", "emit:x") is True
    # different run, same key -> independent
    store.create_run("run-2", {"id": "x"})
    assert store.remember_side_effect("run-2", "emit:x") is True


def test_resolve_request_is_idempotent(store):
    store.create_run("run-1", {"id": "x"})
    store.create_request("run-1", "req-1", "s", "ok?", task_token="tok")
    req, first = store.resolve_request("run-1", "req-1", "approve", "alice")
    assert first is True
    assert req["status"] == RequestStatus.RESOLVED.value

    req2, first2 = store.resolve_request("run-1", "req-1", "reject", "bob")
    assert first2 is False
    assert req2["answer"] == "approve"        # original answer preserved
    assert req2["answered_by"] == "alice"


def test_invalidate_request(store):
    store.create_run("run-1", {"id": "x"})
    store.create_request("run-1", "req-1", "s", "ok?", task_token="tok")
    assert store.invalidate_request("run-1", "req-1", "stopped") is True
    assert store.invalidate_request("run-1", "req-1", "stopped") is False  # idempotent


def test_update_run_state_guard(store):
    store.create_run("run-1", {"id": "x"})
    store.update_run_state("run-1", RunState.WAITING_FOR_INPUT, allowed_from=[RunState.RUNNING])
    # now from WAITING we can only go to RUNNING/STOPPING/FAILED
    with pytest.raises(Conflict):
        store.update_run_state("run-1", RunState.COMPLETED, allowed_from=[RunState.RUNNING])


def test_pending_requests_are_discoverable(store):
    store.create_run("run-1", {"id": "x"})
    store.create_request("run-1", "req-1", "s", "ok?", task_token="tok")
    pending = store.list_pending_requests()
    assert any(r["request_id"] == "req-1" for r in pending)
    assert store.get_run("run-1")["pending_request_id"] == "req-1"


def test_history_is_monotonic(store):
    store.create_run("run-1", {"id": "x"})
    seqs = [h["seq"] for h in store.get_history("run-1")]
    assert seqs == sorted(seqs)
    assert len(seqs) == len(set(seqs))