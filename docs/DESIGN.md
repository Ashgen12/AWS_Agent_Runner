# Design Document: Pausable Agent Runner

## 1. Summary
The Pausable Agent Runner is a durable, idempotent, AWS-native workflow orchestrator for human-in-the-loop agent interactions. It uses AWS Step Functions (Standard) for state orchestration, AWS Lambda for compute, and a single DynamoDB table for durable state, history, and idempotency. The runner allows human operators to inspect, stop, answer, and resume long-running pipelines cleanly without repeating completed work.

## 2. Architecture
*   **AWS Step Functions (Standard):** Provides the durable execution loop. We use the `.waitForTaskToken` integration pattern to halt the workflow infinitely while waiting for human input, ensuring no compute is wasted during delays.
*   **AWS DynamoDB (Single Table):** Stores all state. It acts as the single source of truth for the active run status, completed steps, event history, and an append-only side-effect ledger. 
*   **AWS Lambda (Python 3.13):** Hosts the deterministic runner logic.
    *   `StepWorker`: Executes pipeline steps and commits results to DynamoDB.
    *   `HumanInputWorker`: Emits the human-input request token to the DB.
    *   `FinalizeWorker`: Synthesizes final outputs.
*   **Amazon API Gateway:** Exposes REST endpoints to query state and submit human decisions asynchronously (parallel to the CLI).
*   **Boto3 / Python CLI:** A rich local CLI to control runs without needing a frontend UI.

## 3. Run and step state model
The domain heavily relies on strict, valid transitions enforced at the DynamoDB layer using `ConditionExpression`s.

*   **Run States:** `RUNNING`, `WAITING_FOR_INPUT`, `STOPPING`, `STOPPED`, `FAILED`, `COMPLETED`
*   **Step States:** `PENDING`, `RUNNING`, `SUCCEEDED`, `FAILED`

**State Transitions:**
*   Start: `(none) -> RUNNING`
*   Agent pause: `RUNNING -> WAITING_FOR_INPUT`
*   Submit decision: `WAITING_FOR_INPUT -> RUNNING`
*   Stop (graceful abort): `RUNNING|WAITING_FOR_INPUT -> STOPPING -> STOPPED`
*   Resume (new execution version): `STOPPED|FAILED -> RUNNING`

State is stored entirely in DynamoDB. The Step Function is simply a driver; if an execution is aborted, DynamoDB retains the factual checkpointed progress.

## 4. Control operations

### 4.1 Human-in-the-loop
When a step function returns `needs_human=True`, it signals the Step Machine. The machine enters an `AwaitHuman` task using `arn:aws:states:::lambda:invoke.waitForTaskToken`. A unique task token is passed to DynamoDB and saved as a pending request. The pipeline sleeps. A human eventually submits an answer via CLI/API. The system stores the decision and calls `send_task_success(taskToken)`, which wakes the machine up and re-invokes the step with the provided answer.

### 4.2 Stop
An operator can stop a run at any point. 
1. The runner marks the state `STOPPING` -> `STOPPED` in DynamoDB. 
2. If there is a pending `taskToken`, it issues a `send_task_failure` to gracefully crash that state machine branch.
3. If no token is pending, it aborts the step function execution ARN directly.

### 4.3 Resume
When a run is resumed from `STOPPED` or `FAILED`, the runner increments the `version` (e.g. `v0` -> `v1`) and starts a *brand new* Step Functions execution. Because the step worker evaluates DynamoDB before executing, it simply skips previously `SUCCEEDED` steps.

## 5. Idempotency and failure handling
The system is deeply idempotent:
*   **Idempotent Retries:** If Step Functions retries a Lambda due to network timeout, the Lambda checks the DynamoDB ledger first.
*   **Duplicate Answers:** If a human submits an answer twice, the `submit()` function checks if the `pending_request_id` has already been resolved. If so, it returns a 200/Success with a `duplicate=True` flag without re-triggering the token.
*   **Side-effect Protection:** Non-idempotent steps (like emitting a record to a 3rd party API) supply a deterministic `side_effect_key`. Before execution, the system issues a `attribute_not_exists` conditional put to DynamoDB. If it fails, another worker already performed the side effect.

## 6. Agent step interface
The `Agent` operates behind a clean seam:
```python
@dataclass
class AgentDecision:
    needs_human: bool = False
    question: str | None = None
    side_effect: str | None = None
    output: Any | None = None

class AgentBackend(Protocol):
    def decide(self, ctx: StepContext) -> AgentDecision:
        ...
```
Currently, it uses a `StubAgent` (free, programmatic). To swap to a real LLM, we simply implement an LLM agent that conforms to `AgentBackend` and pass it into the pipeline via the `AGENT_BACKEND` environment variable. The orchestrator has no knowledge of LLMs.

## 7. Trade-offs and alternatives considered
*   **Step Functions (Standard) vs Express:** Standard was chosen specifically because Express workflows cannot pause indefinitely. Standard state transitions cost money ($0.025 per 1,000) but satisfy the "wait hours/days without burning compute" requirement.
*   **DynamoDB vs Step Function Execution History:** I chose to maintain a separate DynamoDB state table rather than relying purely on the `DescribeExecution` API. Step Functions history is eventually deleted and hard to query conditionally. DynamoDB gives us global idempotency locks and strict version control.
*   **API Gateway vs AppSync/WebSockets:** For this assessment, a simple REST API was preferred to keep IaC footprint small.

## 8. Assumptions
*   The pipeline shape is strictly sequential. Parallel steps (Map/Scatter-Gather) are possible but would require a more complex lock-handling in the idempotency ledger.
*   Human interaction takes minutes or days, so cold-starts on the Lambdas upon token resumption are an acceptable latency tradeoff.
*   AWS Free Tier / Promotional credits handle standard Step Functions state transitions effectively.

## 9. What I'd do next
1. **Authentication:** Protect the API Gateway with Amazon Cognito or an API Key.
2. **LLM Backend:** Implement the actual Claude Converse API within the `AgentBackend` protocol now that the seam is proven to work.
3. **EventBridge Subscriptions:** Publish state changes (`RUN_COMPLETED`, `WAITING_FOR_INPUT`) to EventBridge so operators can get Slack/Email notifications instead of polling via CLI.

## 10. How to run
All commands use the built-in CLI:

**1. Deploy:**
```bash
# Set up your venv and install CDK deps
cd infra
npm install -g aws-cdk
python -m pip install -r requirements.txt

# Deploy
cdk deploy --require-approval never
```

**2. Demo (Start -> Pause -> Resume -> Complete):**
```bash
# Let the agent command handle finding the stack variables:
cd ..
./Ash_AWS/Scripts/python.exe -m cli start examples/sample_input.json
# Look for the run_id in the output, e.g. run-xyz

# Check status (will eventually say WAITING_FOR_INPUT)
./Ash_AWS/Scripts/python.exe -m cli status <run_id>

# Stop it
./Ash_AWS/Scripts/python.exe -m cli stop <run_id>

# Resume it (spawns new execution, skips completed steps)
./Ash_AWS/Scripts/python.exe -m cli resume <run_id>

# Submit the decision
./Ash_AWS/Scripts/python.exe -m cli submit <run_id> --answer "approved" --by "operator"

# Verify completion
./Ash_AWS/Scripts/python.exe -m cli status <run_id>
```

**3. Teardown:**
```bash
cd infra
cdk destroy --force
```