"""Create the pending human request and hold the task token.

Called by the state machine's ``waitForTaskToken`` state. The task token is what
Step Functions uses to later resume this exact execution — we persist it so that
``submit`` (or ``stop``) can find it even though the CLI is a separate process.
No compute is consumed while the task is waiting; it can wait days.
"""

from __future__ import annotations

from typing import Any

from .common import get_runner, log


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """event: {"run_id", "step", "question", "attempt"?} + injected taskToken."""
    runner = get_runner()
    run_id = event["run_id"]
    step = event["step"]
    question = event.get("question") or "Human input required to continue."
    task_token = event["taskToken"]          # injected by Step Functions
    attempt = int(event.get("attempt", 1))

    log("human_input", run_id=run_id, step=step, attempt=attempt)
    req = runner.request_human(run_id, step, question, task_token, attempt=attempt)
    log("human_input_created", run_id=run_id, request_id=req["request_id"])

    # The service integration returns the task result to the state machine, which
    # then resumes the execution with this payload after submit()/stop().
    return {"status": "pending", "request_id": req["request_id"], "question": question}