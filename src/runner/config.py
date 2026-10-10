"""Runtime configuration, read from environment variables.

Handlers get these from the Lambda environment (set by CDK); the CLI sets them
from the stack outputs or the shell. Nothing here reads secrets.
"""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    table_name: str
    state_machine_arn: str
    region: str
    agent_backend: str
    environment: str

    @classmethod
    def from_env(cls) -> "Config":
        region = (
            os.environ.get("RUNNER_REGION")
            or os.environ.get("AWS_REGION")
            or os.environ.get("AWS_DEFAULT_REGION")
            or "us-east-1"
        )
        return cls(
            table_name=os.environ.get("RUNNER_TABLE", "agent-runner-state"),
            state_machine_arn=os.environ.get("RUNNER_STATE_MACHINE_ARN", ""),
            region=region,
            agent_backend=os.environ.get("AGENT_BACKEND", "stub"),
            environment=os.environ.get("RUNNER_ENV", "demo"),
        )
