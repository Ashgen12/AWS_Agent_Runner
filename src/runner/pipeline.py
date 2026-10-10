"""The (deliberately trivial) workload.

Four steps transform a JSON record; the third is an *agent* step that may decide
it needs a human. The interesting part of this project is the runner, so the
business logic here is small on purpose — but it still demonstrates every runner
feature: a pure transform, an agent step that pauses, and a step with an external
side effect guarded by the idempotency ledger.

Step contract
-------------
Each step is a pure function of ``StepContext`` returning a ``StepResult``. Steps
never touch the store or an LLM directly; the handler wires those in. That is what
lets the same step object run identically inside the state machine and in a unit
test.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from .agent import AgentContext, AgentDecision


@dataclass
class StepContext:
    run_id: str
    step: str
    input: dict[str, Any]              # the original run input
    prior: dict[str, Any] = field(default_factory=dict)  # outputs of earlier steps
    attempt: int = 1
    decision: Any = None              # human answer, if this attempt has one
    # injectable seam so steps stay testable without AWS:
    agent_decide: Callable[[AgentContext], AgentDecision] | None = None


@dataclass
class StepResult:
    output: dict[str, Any]
    side_effect: str | None = None    # stable idempotency key, or None for pure steps
    needs_human: bool = False
    question: str | None = None
    rationale: str | None = None


# --------------------------------------------------------------------------- #
# The steps
# --------------------------------------------------------------------------- #
def validate_input(ctx: StepContext) -> StepResult:
    """Step 1 — fail fast on a malformed record (pure, no side effect)."""
    record = ctx.input
    if not isinstance(record, dict) or "id" not in record:
        raise ValueError("input record must be a JSON object with an 'id' field")
    return StepResult(output={"validated": True, "id": record["id"]})


def normalize_record(ctx: StepContext) -> StepResult:
    """Step 2 — a pure JSON transform (the 'trivial workload')."""
    record = ctx.input
    normalized = {
        "id": record["id"],
        "name": str(record.get("name", "")).strip().title(),
        "amount": float(record.get("amount", 0)),
        "tags": sorted(record.get("tags", [])),
    }
    return StepResult(output={"normalized": normalized})


def agent_evaluate(ctx: StepContext) -> StepResult:
    """Step 3 — the agent step: may decide it needs a human.

    This is the only step that talks to the agent seam. Note it does not know
    whether the agent is a stub or a real LLM — it just calls ``decide``.
    """
    if ctx.agent_decide is None:
        raise RuntimeError("agent step requires an agent_decide function")
    decision = ctx.agent_decide(
        AgentContext(
            run_id=ctx.run_id,
            step=ctx.step,
            input=ctx.input,
            prior={"normalized": ctx.prior.get("normalize_record", {}), "human_approved": ctx.decision},
            attempt=ctx.attempt,
        )
    )
    if decision.needs_human:
        return StepResult(
            output={},
            needs_human=True,
            question=decision.question,
            rationale=decision.rationale,
        )
    return StepResult(
        output={"agent": decision.output},
        rationale=decision.rationale,
    )


def emit_record(ctx: StepContext) -> StepResult:
    """Step 4 — a step with an external side effect, guarded by the ledger.

    In a real system this would write to S3/Firehose/an API. Here it produces a
    deterministic 'emission' and declares a side-effect key; the handler records
    that key in the ledger and only performs the effect the first time, so resumes
    and retries never double-emit.
    """
    normalized = ctx.prior.get("normalize_record", {}).get("normalized", {})
    emission = {
        "emitted_id": normalized.get("id", ctx.input.get("id")),
        "status": "emitted",
    }
    return StepResult(
        output={"emission": emission},
        side_effect=f"emit:{normalized.get('id', ctx.input.get('id'))}",
    )


# --------------------------------------------------------------------------- #
# Pipeline definition — order matters, and is the resume checkpoint order.
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class StepSpec:
    name: str
    fn: Callable[[StepContext], StepResult]
    is_agent: bool = False
    description: str = ""


PIPELINE: tuple[StepSpec, ...] = (
    StepSpec("validate_input", validate_input, description="Validate the record shape"),
    StepSpec("normalize_record", normalize_record, description="Pure JSON transform"),
    StepSpec(
        "agent_evaluate",
        agent_evaluate,
        is_agent=True,
        description="Agent step; may pause for human approval",
    ),
    StepSpec("emit_record", emit_record, description="Emit result (guarded side effect)"),
)

STEP_LOOKUP: dict[str, StepSpec] = {s.name: s for s in PIPELINE}


def step_names() -> list[str]:
    return [s.name for s in PIPELINE]


def next_step(current: str | None) -> str | None:
    names = step_names()
    if current is None:
        return names[0]
    if current not in names:
        return None
    i = names.index(current)
    return names[i + 1] if i + 1 < len(names) else None
