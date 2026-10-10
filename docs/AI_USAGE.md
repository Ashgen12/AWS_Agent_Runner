# How I Worked with AI Tools

> An honest account of using Claude Code to build the Pausable Agent Runner.

## Tools and models used
*   **Claude Code:** Primary CLI harnessing agent.
*   **Claude 3.7 Sonnet (claude-sonnet-5-5):** Handled all code generation, bug fixing, and infra logic.
*   **AWS CLI / CDK v2:** Cloud infrastructure deployment.

## Workflow
I worked iteratively using Claude Code's agentic loop:
1.  **Exploration & Planning:** First, I parsed `docs/ENVIRONMENT.md` and the initial project constraints using Claude's read tools.
2.  **Scaffolding & Core Domain:** Guided Claude to write the foundational domain code (`state.py`, `store.py`, `orchestration.py`) independent of AWS. We relied heavily on local tests (Pytest) to ensure idempotency logic was watertight before touching the cloud.
3.  **AWS Mapping:** We wrapped the orchestrator in Lambda Handlers and CDK. 
4.  **CLI / API Interface:** Built a clean `RunnerClient` to execute commands seamlessly.
5.  **Iterative Debugging:** (See "Where the tools got it wrong").

## CLAUDE.md / AGENTS.md
`CLAUDE.md` was established early. I specifically instructed Claude to explicitly document how we handle AWS credentials (we don't hardcode them), which AWS SDKs we use (boto3, aws-cdk-lib), our deployment methodology, and test architecture. I added an `AGENTS.md` as required, acting as a pointer to the Claude configuration.

## Skills

| Skill | Location | What it does | Why I created it |
| --- | --- | --- | --- |
| `add-pipeline-step` | `.claude/skills/add-pipeline-step/SKILL.md` | Documents the exact contract required to safely add a new step (idempotency, typing, handler registration). | Prevents future LLM context windows from hallucinating different pipeline architectures. |
| `deploy-and-verify` | `.claude/skills/deploy-and-verify/SKILL.md` | Automates the CDK synth/deploy process and provides the exact environment variables needed. | Deployment requires pathing gymnastics (venv vs system python) that Claude frequently tripped over; this codified the correct pathing. |

*Example usage:* In the prompt, asking `/deploy` triggered the deploy-and-verify skill which correctly navigated into `infra/`, activated the virtual environment's python executable, and executed `cdk deploy`.

## Slash commands

| Command | Location | What it does | When I used it |
| --- | --- | --- | --- |
| `/new-step` | `.claude/commands/new-step.md` | Scaffolds a new step and its unit test. | Used during initial pipeline construction to rapidly add `validate`, `agent_evaluate`, and `emit`. |
| `/deploy` | `.claude/commands/deploy.md` | Runs `cdk deploy` safely. | Used repeatedly to push CDK changes to AWS `us-east-1`. |
| `/test-run` | `.claude/commands/test-run.md` | Runs `pytest` and returns concise summary. | Executed after every module modification to maintain the 33-test passing streak. |
| `/new-run` | `.claude/commands/new-run.md` | Spins up a new end-to-end run via CLI. | Used to perform the start -> pause -> status smoke tests live against the cloud. |

## What I delegated vs did myself

| Part of the work | Delegated / Pair / Manual | Notes |
| --- | --- | --- |
| State Machine Design | Pair | I mandated `waitForTaskToken` and DynamoDB idempotency; Claude translated it into ASL (Amazon States Language). |
| DynamoDB Conditionals | Delegated | Claude wrote the `attribute_not_exists` blocks to prevent double-execution perfectly. |
| Bug Fixing `catch` blocks | Pair | I had to manually step in when the `stop` command improperly progressed the state machine. |
| IAM Policies | Delegated | Claude seamlessly handled CDK IAM grants for DynamoDB and State Machine execution. |

## Where the tools got it wrong
I encountered two major instances where the LLM stumbled and required explicit correction:

1.  **Step Functions Catch block hiding the `stop()` intent:**
    *   *The Bug:* When the operator executes `runner stop`, my logic cancels the human wait by failing the `waitForTaskToken` activity. Claude's ASL generation included a `Catch` block on the `AwaitHuman` state that caught `States.TaskFailed` and routed it to `FinishStep` (Succeed). This resulted in stopped workflows silently succeeding instead of failing!
    *   *The Fix:* I investigated the `TaskSucceeded` traces in AWS CloudWatch, spotted the `Catch` logic, and directed Claude to delete the Catch block entirely so that failures correctly crash the specific execution flow.
2.  **DynamoDB Serialization of `float`:**
    *   *The Bug:* Claude initially parsed the JSON input `{ "amount": 4210.5 }` into standard Python `float` types. However, `boto3` strictly rejects `float` types in DynamoDB `put_item` operations (requiring `Decimal`).
    *   *The Fix:* The Pytest suite immediately threw a TypeError. I had Claude write a custom `to_dynamo()` recursive converter in `serde.py` to seamlessly parse `float` to `Decimal` before pushing, and `Decimal` back to `float` / `int` upon retrieval.

## Reflection
Building serverless orchestrations is inherently complex because state bugs are difficult to reproduce. 
*   **Where AI saved time:** Writing the 33 Pytest scenarios. The tests are comprehensive, covering duplicate answers, skipping steps on resume, and edge cases. Writing these by hand would take hours; Claude did it in seconds.
*   **Where AI cost time:** Debugging the `cdk.json` pathing. Claude kept trying to execute the system `python` instead of the project virtual environment `Ash_AWS/Scripts/python.exe`, leading to endless `ModuleNotFoundError: aws_cdk` loops. We eventually had to string-replace `cdk.json` via bash to enforce the correct path. 

Next time, I will establish strict environment-pathing rules in `CLAUDE.md` from minute one to avoid toolchain friction.