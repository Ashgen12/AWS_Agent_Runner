"""Pausable agent runner on AWS.

A durable, idempotent pipeline runner where a step can pause the run and ask a
human a question, wait for days without burning compute, and resume without
repeating side effects.

Core idea: AWS Step Functions (Standard) orchestrates; a DynamoDB single table is
the source of truth for run/step/request/history state; the human wait uses the
``.waitForTaskToken`` callback pattern.
"""

__version__ = "0.1.0"