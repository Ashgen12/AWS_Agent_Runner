"""CDK app entrypoint.

    cd infra && cdk deploy --context stage=demo
    cd infra && cdk deploy --context stage=demo --context api=true   # + HTTP driver

Adds ../src to sys.path so the app imports the *same* package the Lambdas run,
which is how the state machine's step list stays in sync with the code.
"""

from __future__ import annotations

import sys
from pathlib import Path

import aws_cdk as cdk

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from stacks.runner_stack import RunnerStack  # noqa: E402

app = cdk.App()
stage = app.node.try_get_context("stage") or "demo"

RunnerStack(
    app,
    f"AgentRunner-{stage}",
    stage=stage,
    env=cdk.Environment(
        account=app.node.try_get_context("account") or None,
        region=app.node.try_get_context("region") or "us-east-1",
    ),
    description="Pausable agent runner: Step Functions + DynamoDB + Lambda.",
)

app.synth()