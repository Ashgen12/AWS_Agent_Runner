# CLAUDE.md

Project context and guardrails for Claude Code (and Codex — see `AGENTS.md`).

## What this is

A **pausable agent runner on AWS**. It executes a multi-step job where one step
is an "agent" (an LLM call, or a stub behind an LLM-shaped interface) that can
decide it needs a human. The graded surface is the **runner**, not the workload.

Six operations, all durable and idempotent: **start · request human input ·
submit decision · stop · resume · status**.

## Stack (locked)

- **Language:** Python 3.13 (`src/` layout, runs on the Lambda `python3.13` runtime).
- **Orchestration:** AWS Step Functions **Standard** + the **`.waitForTaskToken`**
  callback pattern for human-in-the-loop (waits days at zero compute cost).
- **State:** a **DynamoDB single table** — the single source of truth for runs,
  steps, human-input requests, an append-only history and a side-effect ledger.
- **Compute:** AWS **Lambda** (Python 3.13).
- **IaC:** AWS **CDK v2 in Python** (`infra/`). One stack.
- **Driver:** a Python **CLI** (`cli/`) plus an optional tiny **HTTP API**.
- **Agent seam:** one `Agent.decide(context) -> AgentDecision` interface in
  `src/runner/agent.py`; `StubAgent` is the default.

## Repository layout

```
src/runner/          Library: state model, store, agent seam, pipeline, orchestration
src/runner/handlers/ Lambda entrypoints (thin adapters only)
cli/                 CLI driver (boto3, talks to AWS directly)
infra/               CDK app + stack
tests/               pytest; moto for DynamoDB, fakes for Step Functions
docs/                DESIGN.md, AI_USAGE.md, ENVIRONMENT.md, DEMO.md
.claude/             skills + slash commands (this project's own workflows)
```

## Commands

```bash
# --- setup ---
python -m venv Ash_AWS && . Ash_AWS/Scripts/activate    # Windows: Ash_AWS\Scripts\activate
pip install -r requirements.txt

# --- tests (no AWS needed) ---
pytest -q                     # all
pytest -q tests/test_store.py # one file

# --- infra ---
cd infra && cdk synth && cdk deploy --context stage=demo
cd infra && cdk destroy --context stage=demo

# --- drive it (after deploy) ---
python -m cli start examples/sample_input.json
python -m cli list
python -m cli status <run-id>
python -m cli submit <run-id> --answer approve --by alice
python -m cli stop <run-id>
python -m cli resume <run-id>
```

## Conventions

- **`src/` layout.** Library code lives in `src/runner`; handlers are thin —
  parse the event, call the library, return. No business logic in a handler.
- **Every mutating operation is idempotent.** Mutations go through `store.py`
  using **conditional writes** on an idempotency/version attribute. If you add a
  step or a side effect, add its idempotency key in the same change.
- **The state machine is data, not code.** Run states and legal transitions live
  in `state.py` (`RUN_TRANSITIONS`). Never inline a state check; call
  `assert_transition`.
- **One agent interface.** Do not call an LLM anywhere except behind
  `Agent.decide`. Orchestration must stay ignorant of the agent's implementation.
- **Type hints everywhere.** `from __future__ import annotations` at the top.
- **Tests are the spec.** A new step or operation needs a test in `tests/` that
  exercises its edge case (double submit, resume after failure, stop while waiting).
- **No secrets in the repo.** Credentials come from the ambient AWS profile/role.

## Guardrails — do not

- **Do not call a real LLM by default.** The default agent is `StubAgent`
  (`AGENT_BACKEND=stub`).
- **Do not commit `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, or `.env`** (see
  `.gitignore`). Keep credentials in `~/.aws/` or an SSO profile.
- **Do not edit `docs/DESIGN.md` numbers without saying why** — it is the
  artifact graders read; keep it truthful.
- **Do not widen an IAM policy to `*` to "make it work".** Name the action and
  resource. The stack's roles are scoped intentionally.

## Custom workflows

- Skills: `.claude/skills/add-pipeline-step/`, `.claude/skills/deploy-and-verify/`
- Slash commands: `/new-step`, `/deploy`, `/test-run`, `/new-run`
- All are documented, with real examples, in `docs/AI_USAGE.md`.