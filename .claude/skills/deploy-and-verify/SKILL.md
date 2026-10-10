---
name: deploy-and-verify
description: >-
  How to deploy the stack with CDK and verify it actually works, then tear it
  down. Use for "deploy", "ship it", "is it live", "check the stack", or before
  recording the demo. Includes the exact commands, the smoke test, and the
  things that commonly go wrong.
---

# Deploy and verify

One command deploys; one command tears down. Always verify after deploy — a
`CREATE_COMPLETE` stack that returns the wrong `status` is still a failure.

## Deploy

```bash
cd infra
cdk synth --context stage=demo            # review the template first
cdk deploy --context stage=demo           # ~2 min
```

The deploy prints two stack outputs you need:

- `StateMachineArn` — the runner.
- `TableName` — the DynamoDB single table.

## Smoke test (must pass before you call it done)

```bash
export RUNNER_STATE_MACHINE_ARN=<StateMachineArn>
export RUNNER_TABLE=<TableName>

python -m cli start examples/sample_input.json          # -> run-xxxx
python -m cli status run-xxxx                           # expect state WAITING_FOR_INPUT
python -m cli list --pending                            # the request is discoverable
python -m cli submit run-xxxx --answer approve --by you # -> resumes
python -m cli status run-xxxx                           # expect COMPLETED, steps all SUCCEEDED
```

Then verify the two hard cases by hand:

```bash
# stop while waiting
python -m cli start examples/sample_input.json
python -m cli stop run-yyyy        # expect STOPPED, pending request invalidated
python -m cli resume run-yyyy      # expect it continues, does not repeat steps

# duplicate answer
python -m cli submit run-xxxx --answer approve --by you   # second time -> "already resolved"
```

## Common failures

| Symptom | Cause | Fix |
| --- | --- | --- |
| `cdk deploy` fails on bootstrap | CDK not bootstrapped in this account/region | `cdk bootstrap aws://<acct>/us-east-1` |
| CLI: `Could not connect to the endpoint` | wrong `AWS_REGION` / expired creds | `aws sts get-caller-identity` |
| Run stuck `RUNNING`, no logs | Lambda role missing a permission | check the function's role in `infra/stacks/runner_stack.py`; never widen to `*` |
| `submit` says "already resolved" | idempotency working as designed | confirm it returned the *original* decision |

## Teardown

```bash
cd infra && cdk destroy --context stage=demo
```

DynamoDB is created with `RemovalPolicy.DESTROY` for this assessment stage so
teardown leaves nothing behind — call this out in `docs/DESIGN.md` §8.

## Reporting

State plainly what you ran and what you saw. If the smoke test fails, paste the
failing output rather than summarising it.