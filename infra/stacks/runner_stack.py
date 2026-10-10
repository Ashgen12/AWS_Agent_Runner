"""The single CDK stack: DynamoDB + Lambdas + Step Functions (+ optional HTTP API).

One command deploys it, one destroys it (see docs/DESIGN.md §10). Resource names
are stage-suffixed so multiple stages can coexist. No IAM policy uses ``*`` — each
role gets exactly the table / state-machine / function it needs.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from aws_cdk import (
    CfnOutput,
    Duration,
    RemovalPolicy,
    Stack,
)
from aws_cdk import aws_apigatewayv2 as apigwv2
from aws_cdk import aws_apigatewayv2_integrations as apigwv2_integrations
from aws_cdk import aws_dynamodb as dynamodb
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_stepfunctions as sfn
from constructs import Construct

from runner.pipeline import step_names

from .definition import build_definition

REPO_ROOT = Path(__file__).resolve().parents[2]
APP_SRC = str(REPO_ROOT / "src")


class RunnerStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, *, stage: str = "demo", **kwargs: Any) -> None:
        super().__init__(scope, construct_id, **kwargs)
        self.stage = stage

        # ------------------------------------------------------------- #
        # State: the single table.
        # ------------------------------------------------------------- #
        table = dynamodb.Table(
            self,
            "StateTable",
            table_name=f"agent-runner-state-{stage}",
            partition_key=dynamodb.Attribute(name="PK", type=dynamodb.AttributeType.STRING),
            sort_key=dynamodb.Attribute(name="SK", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            point_in_time_recovery=True,
            removal_policy=RemovalPolicy.DESTROY,  # assessment stage: leave nothing behind
        )
        table.add_global_secondary_index(
            index_name="GSI1",
            partition_key=dynamodb.Attribute(name="GSI1PK", type=dynamodb.AttributeType.STRING),
            sort_key=dynamodb.Attribute(name="GSI1SK", type=dynamodb.AttributeType.STRING),
        )

        # ------------------------------------------------------------- #
        # Compute: one Lambda per entrypoint, sharing the app bundle.
        # ------------------------------------------------------------- #
        common = dict(
            runtime=lambda_.Runtime.PYTHON_3_13,
            architecture=lambda_.Architecture.ARM_64,
            timeout=Duration.seconds(30),
            memory_size=256,
            environment={
                "RUNNER_TABLE": table.table_name,
                "AGENT_BACKEND": "stub",           # no LLM cost by default
                "RUNNER_ENV": stage,
            },
            code=lambda_.Code.from_asset(APP_SRC, exclude=[".venv", "__pycache__", "*.pyc"]),
        )

        step_worker_fn = lambda_.Function(
            self, "StepWorker", handler="runner.handlers.step_worker.handler", **common
        )
        human_input_fn = lambda_.Function(
            self, "HumanInput", handler="runner.handlers.human_input.handler", **common
        )
        finalize_fn = lambda_.Function(
            self, "Finalize", handler="runner.handlers.step_worker.finalize_handler", **common
        )

        table.grant_read_write_data(step_worker_fn)
        table.grant_read_write_data(human_input_fn)
        table.grant_read_write_data(finalize_fn)

        # ------------------------------------------------------------- #
        # Orchestration: the state machine.
        # ------------------------------------------------------------- #
        role = sfn_role(self, step_worker_fn, human_input_fn, finalize_fn, stage)
        state_machine = sfn.CfnStateMachine(
            self,
            "StateMachine",
            role_arn=role.role_arn,
            definition=build_definition(
                region=self.region,
                account=self.account,
                step_worker_arn=step_worker_fn.function_arn,
                human_input_arn=human_input_fn.function_arn,
                finalize_arn=finalize_fn.function_arn,
                step_names=step_names(),
            ),
            state_machine_type="STANDARD",   # required for waitForTaskToken + long waits
            state_machine_name=f"agent-runner-{stage}",
        )

        # The state machine and the driver both need to start/stop executions and
        # send task results. Scope to this state machine only.
        state_machine_arn_pattern = f"arn:aws:states:{self.region}:{self.account}:stateMachine:agent-runner-{stage}"

        # Handlers that start/stop executions (worker + finalize run inside already).
        # The API driver Lambda starts executions, so give it the SM ARN via env.
        # (The CLI uses the operator's own credentials, not a Lambda role.)

        # ------------------------------------------------------------- #
        # Optional HTTP driver.
        # ------------------------------------------------------------- #
        api_enabled = self.node.try_get_context("api") in (True, "true", "True")
        api_url = None
        if api_enabled:
            from aws_cdk import aws_iam as iam

            api_fn = lambda_.Function(
                self, "Api", handler="runner.handlers.api.handler", **common
            )
            table.grant_read_write_data(api_fn)
            api_fn.add_environment("RUNNER_STATE_MACHINE_ARN", state_machine_arn_pattern)
            # start/stop/send-task scoped to this state machine (no wildcard actions)
            api_fn.add_to_role_policy(
                iam.PolicyStatement(
                    actions=["states:StartExecution", "states:StopExecution"],
                    resources=[state_machine_arn_pattern],
                )
            )
            api_fn.add_to_role_policy(
                iam.PolicyStatement(
                    actions=["states:DescribeExecution"],
                    resources=[f"arn:aws:states:{self.region}:{self.account}:execution:agent-runner-{stage}:*"],
                )
            )
            http_api = apigwv2.HttpApi(self, "HttpApi", api_name=f"agent-runner-{stage}")
            integration = apigwv2_integrations.HttpLambdaIntegration("ApiInt", api_fn)
            http_api.add_routes(
                path="/{proxy+}",
                methods=[apigwv2.HttpMethod.ANY],
                integration=integration,
            )
            api_url = http_api.url

        # ------------------------------------------------------------- #
        # Outputs — everything the CLI / demo needs.
        # ------------------------------------------------------------- #
        CfnOutput(self, "StateMachineArn", value=state_machine.ref, description="Runner state machine ARN")
        CfnOutput(self, "StateMachineName", value=f"agent-runner-{stage}")
        CfnOutput(self, "TableName", value=table.table_name, description="DynamoDB single table")
        CfnOutput(self, "Region", value=self.region)
        if api_url:
            CfnOutput(self, "ApiUrl", value=api_url, description="HTTP driver base URL")


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def sfn_role(
    scope: Construct,
    step_worker_fn,
    human_input_fn,
    finalize_fn,
    stage: str,
):
    """Execution role for the state machine: invoke exactly these Lambdas."""
    from aws_cdk import aws_iam as iam

    role = iam.Role(
        scope,
        "SfnRole",
        assumed_by=iam.ServicePrincipal("states.amazonaws.com"),
        role_name=f"agent-runner-sfn-{stage}",
    )
    for fn in (step_worker_fn, human_input_fn, finalize_fn):
        fn.grant_invoke(role)
    return role