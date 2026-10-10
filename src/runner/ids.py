"""Deterministic identifier helpers.

Execution and wait identifiers are derived from ``(run_id, version)`` /
``(run_id, step, attempt)`` rather than random, so that a retried API call or a
resumed execution maps onto the same logical object. DynamoDB conditional writes
then make the effect of a repeat a no-op.
"""

from __future__ import annotations

from datetime import datetime, timezone


def execution_id(run_id: str, version: int) -> str:
    """Name of the Step Functions execution for a given run version.

    A version bump (on resume) yields a *new* execution, which is what lets a
    stopped run be restarted without touching the original.
    """
    return f"{run_id}-v{version}"


def request_id(run_id: str, step: str, attempt: int) -> str:
    """Identifier of the human-input request for one attempt of one step."""
    return f"{run_id}:{step}:{attempt}"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_run_id() -> str:
    import uuid

    return f"run-{uuid.uuid4().hex[:20]}"