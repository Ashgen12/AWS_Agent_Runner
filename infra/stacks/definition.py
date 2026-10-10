"""Builds the Amazon States Language definition for the runner state machine.

The step *list* is imported from the application itself (``runner.pipeline``) so
the state machine can never drift from the code that implements the steps — a
single source of truth across the orchestration/agent seam.

Shape:

    Prepare  ->  RunSteps (Map, sequential)
                     each item:
                        RunStep (Task: step_worker)
                          -> needs_human?  no  -> FinishStep (Succeed)
                                           yes -> AwaitHuman
                                                    (lambda:invoke.waitForTaskToken)
                                                    -> FinishStep (Succeed)
              ->  Finalize (Task: finalize)

Standard workflow + ``waitForTaskToken`` is what makes the human wait durable:
the execution is suspended between states and consumes no compute until the
task token is returned (days later, if need be).
"""

from __future__ import annotations

from typing import Any


def build_definition(
    *,
    region: str,
    account: str,
    step_worker_arn: str,
    human_input_arn: str,
    finalize_arn: str,
    step_names: list[str],
) -> dict[str, Any]:
    steps = [{"name": name} for name in step_names]

    return {
        "Comment": "Pausable agent runner — checkpointed steps with durable human-in-the-loop.",
        "StartAt": "Prepare",
        "TimeoutSeconds": 31536000,  # 1 year: a run may wait for a human for a long time
        "States": {
            "Prepare": {
                "Type": "Pass",
                "Comment": "Inject the ordered step list (single-sourced from runner.pipeline).",
                "Result": steps,
                "ResultPath": "$.steps",
                "Next": "RunSteps",
            },
            "RunSteps": {
                "Type": "Map",
                "Comment": "Execute steps sequentially; each is a resumable checkpoint.",
                "ItemsPath": "$.steps",
                "MaxConcurrency": 1,
                "ItemSelector": {
                    "run_id.$": "$.run_id",
                    "step.$": "$$.Map.Item.Value.name",
                    "attempt.$": "$$.Map.Item.Index",
                },
                "ItemProcessor": {
                    "ProcessorConfig": {"Mode": "INLINE"},
                    "StartAt": "RunStep",
                    "States": {
                        "RunStep": {
                            "Type": "Task",
                            "Resource": f"arn:aws:states:::lambda:invoke",
                            "Parameters": {
                                "FunctionName": step_worker_arn,
                                "Payload": {
                                    "run_id.$": "$.run_id",
                                    "step.$": "$.step",
                                    "attempt.$": "$.attempt",
                                },
                            },
                            "ResultSelector": {"result.$": "$.Payload"},
                            "ResultPath": "$.step_outcome",
                            "Retry": [
                                {
                                    "ErrorEquals": [
                                        "Lambda.ServiceException",
                                        "Lambda.AWSLambdaException",
                                        "Lambda.SdkClientException",
                                        "Lambda.TooManyRequestsException",
                                    ],
                                    "IntervalSeconds": 2,
                                    "MaxAttempts": 3,
                                    "BackoffRate": 2.0,
                                }
                            ],
                            "Next": "StepDecision",
                        },
                        "StepDecision": {
                            "Type": "Choice",
                            "Choices": [
                                {
                                    "Variable": "$.step_outcome.result.action",
                                    "StringEquals": "wait",
                                    "Next": "AwaitHuman",
                                }
                            ],
                            "Default": "FinishStep",
                        },
                        "AwaitHuman": {
                            "Type": "Task",
                            "Comment": (
                                "Hold the task token. Zero compute while waiting; "
                                "submit() or stop() returns it to resume/finish."
                            ),
                            "Resource": "arn:aws:states:::lambda:invoke.waitForTaskToken",
                            "Parameters": {
                                "FunctionName": human_input_arn,
                                "Payload": {
                                    "run_id.$": "$.run_id",
                                    "step.$": "$.step",
                                    "attempt.$": "$.attempt",
                                    "question.$": "$.step_outcome.result.question",
                                    "taskToken.$": "$$.Task.Token",
                                },
                            },
                            "ResultPath": "$.human",
                            "Next": "ApplyDecision",
                        },
                        "ApplyDecision": {
                            "Type": "Task",
                            "Comment": (
                                "Re-run the agent step with the human's answer so the "
                                "decision is actually used before moving on."
                            ),
                            "Resource": f"arn:aws:states:::lambda:invoke",
                            "Parameters": {
                                "FunctionName": step_worker_arn,
                                "Payload": {
                                    "run_id.$": "$.run_id",
                                    "step.$": "$.step",
                                    "attempt.$": "$.attempt",
                                    "decision.$": "$.human.decision",
                                },
                            },
                            "ResultSelector": {"result.$": "$.Payload"},
                            "ResultPath": "$.step_outcome",
                            "Next": "FinishStep",
                        },
                        "FinishStep": {"Type": "Succeed"},
                    },
                },
                "ResultPath": "$.map_result",
                "Next": "Finalize",
            },
            "Finalize": {
                "Type": "Task",
                "Resource": f"arn:aws:states:::lambda:invoke",
                "Parameters": {
                    "FunctionName": finalize_arn,
                    "Payload": {"run_id.$": "$.run_id"},
                },
                "ResultSelector": {"result.$": "$.Payload"},
                "ResultPath": "$.final",
                "Next": "Done",
            },
            "Done": {"Type": "Succeed"},
        },
    }