"""Test fixtures: a real DynamoDB (via moto) and a fake Step Functions controller.

Nothing here talks to AWS. The Step Functions controller is replaced with an
in-process fake, so the *orchestration logic* is exercised directly, which is
where all the interesting behaviour lives.
"""

from __future__ import annotations

import os

os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")

import boto3
import pytest
from moto import mock_aws

from runner.agent import get_agent
from runner.config import Config
from runner.orchestration import Runner
from runner.store import Store

TABLE = "agent-runner-state-test"


class FakeStepFunctions:
    """Records what the runner asked Step Functions to do."""

    def __init__(self) -> None:
        self.started: list[tuple[str, str]] = []   # (run_id, execution_name)
        self.stopped: list[str] = []
        self.task_success: list[tuple[str, dict]] = []
        self.task_failure: list[tuple[str, str]] = []

    def start(self, run_id: str, version: int) -> str:
        name = f"{run_id}-v{version}"
        self.started.append((run_id, name))
        return f"arn:aws:states:us-east-1:123456789012:execution:sm:{name}"

    def stop(self, execution_arn: str, reason: str = "") -> None:
        self.stopped.append(execution_arn)

    def send_success(self, task_token: str, output: dict) -> None:
        self.task_success.append((task_token, output))

    def send_failure(self, task_token: str, error: str, cause: str = "") -> None:
        self.task_failure.append((task_token, error))


@pytest.fixture
def dynamodb():
    with mock_aws():
        resource = boto3.resource("dynamodb", region_name="us-east-1")
        resource.create_table(
            TableName=TABLE,
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "PK", "AttributeType": "S"},
                {"AttributeName": "SK", "AttributeType": "S"},
                {"AttributeName": "GSI1PK", "AttributeType": "S"},
                {"AttributeName": "GSI1SK", "AttributeType": "S"},
            ],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "GSI1",
                    "KeySchema": [
                        {"AttributeName": "GSI1PK", "KeyType": "HASH"},
                        {"AttributeName": "GSI1SK", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        yield resource


@pytest.fixture
def store(dynamodb):
    return Store(TABLE, dynamodb_resource=dynamodb)


@pytest.fixture
def controller():
    return FakeStepFunctions()


@pytest.fixture
def runner(store, controller):
    cfg = Config(
        table_name=TABLE,
        state_machine_arn="arn:aws:states:us-east-1:123456789012:stateMachine:agent-runner-test",
        region="us-east-1",
        agent_backend="stub",
        environment="test",
    )
    return Runner(store, cfg, controller, get_agent("stub"))


SAMPLE = {
    "id": "rec-1001",
    "name": "  acme supplies  ",
    "amount": 4210.5,
    "tags": ["wholesale", "eu"],
    "needs_approval": True,
}
AUTO = {"id": "rec-2002", "name": "bright cafe", "amount": 99.0, "tags": ["retail"], "needs_approval": False}


def drive_to_completion(runner, run_input, *, answer="approve", answered_by="tester"):
    """Helper: start a run and submit the decision if it pauses. Returns run_id."""
    run = runner.start(run_input)
    run_id = run["run_id"]
    # Walk the steps the way the state machine would.
    for step in ["validate_input", "normalize_record", "agent_evaluate"]:
        outcome = runner.run_step(run_id, step)
        if outcome.get("action") == "wait":
            runner.request_human(run_id, step, outcome["question"], task_token="tok-1")
            runner.submit(run_id, answer=answer, answered_by=answered_by)
            runner.run_step(run_id, step, attempt=1, decision=answer)
    runner.run_step(run_id, "emit_record")
    return run_id
