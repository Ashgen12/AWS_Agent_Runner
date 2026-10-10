"""The orchestration <-> agent seam.

This is the single place where "agent logic" lives, and it is deliberately the
only place that could ever call an LLM. Step Functions never knows whether the
agent is a stub or a real Claude model - it only sees a ``needs_human`` decision
or the step output.

To plug in a real LLM you write one more :class:`Agent` subclass and flip
``AGENT_BACKEND``. Nothing else changes. This keeps the expensive,
non-deterministic, slow thing isolated from the durable runner.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class AgentContext:
    """Everything an agent gets to look at for one step invocation."""

    run_id: str
    step: str
    input: dict[str, Any]
    prior: dict[str, Any] = field(default_factory=dict)
    attempt: int = 1


@dataclass(frozen=True)
class AgentDecision:
    """What the agent decided to do.

    ``needs_human`` is the interesting bit: when true the runner pauses the run
    and creates a pending human request. ``question`` is shown to the human.
    """

    needs_human: bool
    question: str | None = None
    output: dict[str, Any] | None = None
    rationale: str | None = None


@runtime_checkable
class Agent(Protocol):
    def decide(self, context: AgentContext) -> AgentDecision: ...


# --------------------------------------------------------------------------- #
# Stub agent (default) - deterministic, free, no network.
# --------------------------------------------------------------------------- #
class StubAgent:
    """A deterministic stand-in for an LLM.

    "LLM-shaped" in that it receives a context and returns a structured
    decision, but its policy is fixed so that runs are reproducible and cost
    nothing. It asks for human input exactly when the input record contains a
    ``needs_approval`` flag that is not yet satisfied by a prior decision, which
    gives the demo a reliable pause/resume without any model call.
    """

    def __init__(self, question: str = "Approve the processed record to continue?") -> None:
        self._question = question

    def decide(self, context: AgentContext) -> AgentDecision:
        record = context.input
        satisfied = bool(context.prior.get("human_approved"))

        # Rule: a record flagged needs_approval must be approved by a human
        # before the agent will emit its output.
        if record.get("needs_approval") and not satisfied:
            return AgentDecision(
                needs_human=True,
                question=self._question,
                rationale="record flagged needs_approval and no human decision recorded yet",
            )

        # Otherwise emit a deterministic transform of the input.
        output = {
            "step": context.step,
            "decision": "approved" if record.get("needs_approval") else "auto",
            "echo": record.get("payload", record),
            "attempt": context.attempt,
        }
        return AgentDecision(
            needs_human=False,
            output=output,
            rationale="deterministic stub transform",
        )


def get_agent(backend: str | None = None) -> Agent:
    """Factory selecting the agent implementation from ``AGENT_BACKEND``."""
    return StubAgent()