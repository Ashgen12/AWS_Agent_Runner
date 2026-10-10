"""Step-level tests: the workload contract (pure, deterministic, idempotent)."""

from __future__ import annotations

import pytest

from runner.agent import AgentContext, get_agent
from runner.pipeline import (
    STEP_LOOKUP,
    StepContext,
    emit_record,
    next_step,
    normalize_record,
    step_names,
    validate_input,
)

agent = get_agent("stub")


def make_ctx(**kw) -> StepContext:
    defaults = dict(run_id="run-1", step="s", input={}, prior={}, attempt=1)
    defaults.update(kw)
    return StepContext(**defaults)


def test_pipeline_order_is_stable():
    assert step_names() == [
        "validate_input",
        "normalize_record",
        "agent_evaluate",
        "emit_record",
    ]
    assert next_step("validate_input") == "normalize_record"
    assert next_step("emit_record") is None
    assert next_step(None) == "validate_input"


def test_validate_input_rejects_bad_record():
    with pytest.raises(ValueError):
        validate_input(make_ctx(input={"name": "no id"}))


def test_validate_input_ok():
    out = validate_input(make_ctx(input={"id": "a"}))
    assert out.output == {"validated": True, "id": "a"}
    assert out.side_effect is None


def test_normalize_is_deterministic():
    a = normalize_record(make_ctx(input={"id": "a", "name": "  acme ", "amount": "5", "tags": ["b", "a"]}))
    b = normalize_record(make_ctx(input={"id": "a", "name": "  acme ", "amount": "5", "tags": ["b", "a"]}))
    assert a.output == b.output
    assert a.output["normalized"]["name"] == "Acme"
    assert a.output["normalized"]["amount"] == 5.0
    assert a.output["normalized"]["tags"] == ["a", "b"]


def test_emit_record_declares_stable_side_effect_key():
    ctx = make_ctx(prior={"normalize_record": {"normalized": {"id": "rec-1"}}})
    out = emit_record(ctx)
    assert out.side_effect == "emit:rec-1"     # stable, not time/random based
    assert out.output["emission"]["status"] == "emitted"


def _decide(input_record, prior_approved=None):
    spec = STEP_LOOKUP["agent_evaluate"]
    ctx = make_ctx(
        step="agent_evaluate",
        input=input_record,
        decision=prior_approved,
        agent_decide=agent.decide,
    )
    return spec.fn(ctx)


def test_agent_asks_for_human_when_approval_needed():
    res = _decide({"id": "x", "needs_approval": True})
    assert res.needs_human is True
    assert res.question


def test_agent_proceeds_once_approved():
    res = _decide({"id": "x", "needs_approval": True}, prior_approved=True)
    assert res.needs_human is False
    assert res.output["agent"]["decision"] == "approved"


def test_agent_auto_approves_when_not_flagged():
    res = _decide({"id": "x", "needs_approval": False})
    assert res.needs_human is False
    assert res.output["agent"]["decision"] == "auto"


def test_stub_agent_is_deterministic():
    ctx = AgentContext(run_id="r", step="s", input={"id": "x", "needs_approval": True}, prior={})
    assert agent.decide(ctx) == agent.decide(ctx)