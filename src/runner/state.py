"""Run/step state model and the legal transition table.

Keeping the transition table in one place means the store can enforce it with a
conditional write and the handlers/CLI never invent illegal moves.
"""

from __future__ import annotations

from enum import Enum

from .errors import InvalidTransition


class RunState(str, Enum):
    RUNNING = "RUNNING"
    WAITING_FOR_INPUT = "WAITING_FOR_INPUT"
    STOPPING = "STOPPING"          # transient: stop requested, execution winding down
    STOPPED = "STOPPED"            # terminal, resumable
    FAILED = "FAILED"              # terminal, resumable
    COMPLETED = "COMPLETED"        # terminal, not resumable


class StepState(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    WAITING_FOR_INPUT = "WAITING_FOR_INPUT"


class RequestStatus(str, Enum):
    PENDING = "PENDING"
    RESOLVED = "RESOLVED"
    STOPPED = "STOPPED"            # invalidated because the run was stopped
    EXPIRED = "EXPIRED"


TERMINAL_RUN_STATES = {
    RunState.STOPPED,
    RunState.FAILED,
    RunState.COMPLETED,
}

#: Legal run-state transitions. Anything not listed here is rejected.
RUN_TRANSITIONS: dict[RunState, set[RunState]] = {
    RunState.RUNNING: {
        RunState.WAITING_FOR_INPUT,
        RunState.STOPPING,
        RunState.COMPLETED,
        RunState.FAILED,
    },
    RunState.WAITING_FOR_INPUT: {
        RunState.RUNNING,
        RunState.STOPPING,
        RunState.FAILED,
    },
    RunState.STOPPING: {RunState.STOPPED},
    RunState.STOPPED: {RunState.RUNNING},
    RunState.FAILED: {RunState.RUNNING},
    RunState.COMPLETED: set(),
}


def can_transition(src: RunState | str, dst: RunState | str) -> bool:
    src, dst = RunState(src), RunState(dst)
    return dst in RUN_TRANSITIONS.get(src, set())


def assert_transition(src: RunState | str, dst: RunState | str) -> None:
    if not can_transition(src, dst):
        raise InvalidTransition(f"cannot move run from {src} to {dst}")


def is_terminal(state: RunState | str) -> bool:
    return RunState(state) in TERMINAL_RUN_STATES


def is_resumable(state: RunState | str) -> bool:
    return RunState(state) in (RunState.STOPPED, RunState.FAILED)