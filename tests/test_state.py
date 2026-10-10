from runner.state import (
    RunState,
    can_transition,
    is_resumable,
    is_terminal,
)


def test_legal_transitions_allowed():
    assert can_transition(RunState.RUNNING, RunState.WAITING_FOR_INPUT)
    assert can_transition(RunState.WAITING_FOR_INPUT, RunState.RUNNING)
    assert can_transition(RunState.RUNNING, RunState.STOPPING)
    assert can_transition(RunState.STOPPING, RunState.STOPPED)
    assert can_transition(RunState.STOPPED, RunState.RUNNING)
    assert can_transition(RunState.FAILED, RunState.RUNNING)


def test_illegal_transitions_rejected():
    assert not can_transition(RunState.COMPLETED, RunState.RUNNING)
    assert not can_transition(RunState.COMPLETED, RunState.STOPPED)
    assert not can_transition(RunState.STOPPED, RunState.WAITING_FOR_INPUT)
    assert not can_transition(RunState.WAITING_FOR_INPUT, RunState.COMPLETED)


def test_terminal_and_resumable():
    assert is_terminal(RunState.STOPPED)
    assert is_terminal(RunState.FAILED)
    assert is_terminal(RunState.COMPLETED)
    assert not is_terminal(RunState.RUNNING)
    assert is_resumable(RunState.STOPPED)
    assert is_resumable(RunState.FAILED)
    assert not is_resumable(RunState.COMPLETED)
    assert not is_resumable(RunState.RUNNING)