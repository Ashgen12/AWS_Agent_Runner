---
description: Synth, deploy the CDK stack, and run the post-deploy smoke test.
argument-hint: [stage=demo]
---

Deploy the runner and verify it.

Follow the `deploy-and-verify` skill. Steps:

1. `cd infra && cdk synth --context stage=${1:-demo}` — review the template, note
   any unexpected resource or a `Resource: "*"`.
2. `cdk deploy --context stage=${1:-demo}` — capture the `StateMachineArn` and
   `TableName` outputs.
3. Export them and run the smoke test from the skill: start → status
   (`WAITING_FOR_INPUT`) → list pending → submit → status (`COMPLETED`).
4. Report what actually happened, quoting the CLI output. Do not claim success
   without the status output to back it.

If any step fails, report the error verbatim and stop — do not silently retry with
wider permissions.
