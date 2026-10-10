# Pausable Agent Runner (AWS)

A durable, idempotent, AWS-native workflow orchestrator for human-in-the-loop agent interactions. 

Built as a take-home assessment, this project implements a resilient orchestration pipeline using **AWS Step Functions**, **AWS Lambda**, and **DynamoDB**. It allows a multi-step LLM-agent pipeline to pause execution indefinitely, request human input, gracefully stop, and resume without repeating completed steps (double-side effects).

## Demo Video
A full 2-5 minute walkthrough of the system is available in the [`demo/`](demo/) directory:
* [▶️ Watch Demo Video (`demo/AWS_Agent_Runner.mp4`)](demo/AWS_Agent_Runner.mp4)

## Architecture
- **AWS Step Functions**: The core orchestrator. Uses `.waitForTaskToken` to suspend the pipeline indefinitely for human input at zero compute cost.
- **Amazon DynamoDB**: The single source of truth. Handles idempotency (via `ConditionExpression` locks), state versioning, and stores pending human requests.
- **AWS Lambda**: The compute layer executing deterministic step logic.
- **AWS CDK**: Infrastructure as Code (Python).

## Features
- **Strict Idempotency**: Resuming a pipeline starts a new Step Function execution, but dynamically skips previously completed steps by checking the DynamoDB ledger.
- **Clean Agent Seam**: The orchestrator has no knowledge of LLMs; the agent backend sits behind an `AgentBackend` Python Protocol, defaulting to a programmatic stub.
- **Durable Suspension**: Workflows can wait days for human input.
- **Graceful Abortion**: Operators can stop runs entirely, cleanly halting pending Step Function Task Tokens.

## Project Structure
- `src/runner/`: Core domain logic, orchestration, and AWS Lambda Handlers.
- `infra/`: AWS CDK application.
- `cli/`: Rich command-line interface for human operators.
- `tests/`: 33 passing Pytest unit/integration tests validating edge cases.
- `docs/`: In-depth architecture design and AI-agent workflow documentation.

## How to Run the Demo

**1. Install Local Dependencies**
If this is your first time opening the project, install the dependencies and link the source code:
```powershell
python -m pip install -r requirements.txt
python -m pip install -e .
```

**2. Deploy Infrastructure (AWS CDK)**
Deploy the backend to your own AWS account using the CDK CLI:
```powershell
cd infra
npx cdk synth --context stage=demo
npx cdk deploy --context stage=demo --require-approval never
cd ..
```
*(After deployment, AWS CDK will print the stack outputs to your terminal. You will need these for the next step).*

**3. Set your AWS Environment Variables**
Tell the CLI where your deployed AWS resources are (replace with your actual CDK outputs):
```powershell
$env:RUNNER_TABLE="<YOUR_TABLE_NAME_HERE>"
$env:RUNNER_STATE_MACHINE_ARN="<YOUR_STATE_MACHINE_ARN_HERE>"
```

**4. Start a run**
```powershell
python -m cli start examples/sample_input.json
```
*(Copy the `run_id` returned by this command)*

**5. Check status**
```powershell
python -m cli status <run_id>
```
*(You will see it enter `WAITING_FOR_INPUT` when the agent needs a human)*

**6. Stop the run (Operator Abort)**
```powershell
python -m cli stop <run_id>
```

**7. Resume the run (Idempotency)**
```powershell
python -m cli resume <run_id>
```
*(Notice how it skips completed steps and waits for input again!)*

**8. Submit Human Decision**
```powershell
python -m cli submit <run_id> --answer "approved" --by "operator"
```

**9. Verify Completion**
```powershell
python -m cli status <run_id>
```

## Documentation
- [`docs/DESIGN.md`](docs/DESIGN.md) - Full architectural overview, state models, and trade-offs.
- [`docs/AI_USAGE.md`](docs/AI_USAGE.md) - My AI pair-programming workflow, skill usage, and lessons learned.
- `CLAUDE.md` / `.claude/` - The AI guidelines and custom skills developed for this repo.
