"""Domain errors shared by handlers, the client and the CLI."""

from __future__ import annotations


class RunnerError(Exception):
    """Base class for all runner errors."""


class NotFound(RunnerError):
    """A run, step or request does not exist."""


class Conflict(RunnerError):
    """A request conflicts with current state (e.g. resume a running run)."""


class InvalidTransition(RunnerError):
    """A run state transition that the state machine does not allow."""


class DuplicateRequest(RunnerError):
    """A request was already resolved/invalidated (idempotent outcome)."""