"""Handler-adapter tests: they must stay thin and return the right action shape."""

from __future__ import annotations

import json

import pytest


@pytest.fixture
def wired(dynamodb, monkeypatch):
    """Point the handler's lazy Runner at the moto table + fake controller."""
    from runner.agent import get_agent
    from runner.config import Config
    from runner.orchestration import Runner
    from runner.store import Store

    from tests.conftest import TABLE, FakeStepFunctions

    store = Store(TABLE, dynamodb_resource=dynamodb)
    cfg = Config(
        table_name=TABLE,
        state_machine_arn="arn:aws:states:us-east-1:123456789012:stateMachine:agent-runner-test",
        region="us-east-1",
        agent_backend="stub",
        environment="test",
    )
    controller = FakeStepFunctions()
    runner = Runner(store, cfg, controller, get_agent("stub"))

    import runner.handlers.common as common

    monkeypatch.setattr(common, "_runner", runner)
    return runner, controller


def test_step_worker_returns_continue_then_wait(wired):
    from runner.handlers import step_worker

    runner, _ = wired
    run = runner.start({"id": "x", "needs_approval": True})
    run_id = run["run_id"]

    out = step_worker.handler({"run_id": run_id, "step": "validate_input"}, None)
    assert out["action"] == "continue"

    out = step_worker.handler({"run_id": run_id, "step": "agent_evaluate"}, None)
    assert out["action"] == "wait"
    assert out["question"]


def test_human_input_handler_creates_request(wired):
    from runner.handlers import human_input

    runner, _ = wired
    run = runner.start({"id": "x", "needs_approval": True})
    run_id = run["run_id"]
    runner.run_step(run_id, "validate_input")
    runner.run_step(run_id, "normalize_record")
    runner.run_step(run_id, "agent_evaluate")

    out = human_input.handler(
        {
            "run_id": run_id,
            "step": "agent_evaluate",
            "question": "ok?",
            "taskToken": "tok-123",
            "attempt": 1,
        },
        None,
    )
    assert out["status"] == "pending"
    assert out["question"] == "ok?"
    # discoverable + token persisted so submit() can find it later
    pending = runner.store.list_pending_requests()
    assert any(r["request_id"] == out["request_id"] for r in pending)


def test_api_handler_routes(wired, monkeypatch):
    from runner.client import RunnerClient
    from runner.handlers import api

    runner, _ = wired

    class FakeClient(RunnerClient):
        def __init__(self):  # noqa: D401 - skip AWS wiring
            self.runner = runner
            self.store = runner.store
            self.config = runner.config
            self.controller = runner.controller
            self.agent = runner.agent

    monkeypatch.setattr(api, "_client", FakeClient())

    # start
    resp = api.handler(
        {"rawPath": "/runs", "requestContext": {"http": {"method": "POST"}},
         "body": json.dumps({"input": {"id": "rec-9", "needs_approval": False}})},
        None,
    )
    assert resp["statusCode"] == 202
    run_id = json.loads(resp["body"])["run_id"]

    # status
    resp = api.handler(
        {"rawPath": f"/runs/{run_id}", "requestContext": {"http": {"method": "GET"}}},
        None,
    )
    assert resp["statusCode"] == 200
    assert json.loads(resp["body"])["run"]["run_id"] == run_id

    # unknown route
    resp = api.handler(
        {"rawPath": "/nope", "requestContext": {"http": {"method": "GET"}}}, None
    )
    assert resp["statusCode"] == 404