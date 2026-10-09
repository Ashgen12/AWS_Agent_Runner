# Report — Pausable Agent Runner (AWS): Environment & Credentials

**Date:** 9 Oct 2026
**Assessment time budget:** 4–6 h focused, 7 days to submit
**Decision locked:** Python (not TypeScript)

---

## 1. What the assignment actually is

A **greenfield** build (no starter code). You must build an **agent-runner pipeline on AWS** that executes a multi-step job where one step is an LLM-shaped "agent" that can *decide it needs a human*. The graded surface is the **runner**, not the workload — the workload should be 3–4 trivial JSON-transform steps.

Six operations must exist: **Start · Request human input · Submit decision · Stop · Resume · Status**, with strong **durability** (wait hours/days without burning compute), **idempotency** (no double side effects on retry / duplicate answers / resume), a **clean orchestration↔agent seam**, **IaC in 1–2 commands + teardown**, **tests**, and a **CLI/HTTP driver**.

**Non-obvious graded items** (easy to miss, they explicitly cost marks):

- `CLAUDE.md` (and/or `AGENTS.md`)
- **≥1 custom skill** at `.claude/skills/<name>/SKILL.md`
- **≥2 custom slash commands** at `.claude/commands/`
- `docs/AI_USAGE.md` documenting all of the above **with examples of real use**, plus **≥2 concrete cases where the AI tools got it wrong and how you caught it**
- **Git history kept intact** — "We read it"
- A **2–5 min demo** showing start → pause → stop → resume → submit → completed
- **Private GitHub repo**, shared with them

Heavy use of Claude Code is *expected and encouraged*. The `.claude/` folders in the repo are currently placeholders ("Put your skills here") — nothing built yet.

**Key latitude:** the agent step may be a **stub behind an LLM-shaped interface** (explicitly allowed). That is the single biggest cost/complexity lever — see §6.

---

## 2. The credentials you actually need

The direct answer to "what creds do I need to fetch first." Ranked by whether they're required.

| # | Credential | Required? | Where / what | Notes |
|---|---|---|---|---|
| 1 | **AWS account** | ✅ Required | You have it ($100 credit) | Everything deploys here |
| 2 | **AWS deploy identity** — Access Key ID + Secret Access Key *(IAM user)* **or** SSO profile *(IAM Identity Center)* | ✅ Required | IAM console → create user/keys; or `aws configure sso` | This is "the AWS creds" you asked about. Prefer SSO; access keys are fine for an assessment |
| 3 | **AWS Region** | ✅ Required | You choose, e.g. `us-east-1` | Must be one where the services you pick exist |
| 4 | **Bedrock model access + Anthropic First-Time-Use (FTU) form** | ⚠️ Only if you call a *real* Claude on Bedrock | Bedrock console → Model access, or `PutUseCaseForModelAccess` API | See §4 — **has a real gotcha** |
| 5 | **Anthropic API key** (`sk-ant-...`) | ❌ Not needed if you use Bedrock or a stub | console.anthropic.com | Separate billing — **your AWS $100 does NOT pay for this** |
| 6 | **GitHub account + private repo** | ✅ Required (submission) | github.com | Privacy + share access |
| 7 | **LocalStack token** | ❌ Not needed for free Community edition | localstack.cloud | Only if you go Pro; Community needs no token |
| 8 | **Docker** | Optional | Already installed (28.4.0) | Only for a local LocalStack path |

So: the **mandatory** set is **#1–#3 + #6**. The four **AWS service-level "credentials"** people forget are: the **deploy identity (IAM)**, the **region choice**, the **CDK bootstrap roles**, and **Bedrock model access** — those last two aren't pasted secrets but do have to be *provisioned* before code runs.

---

## 3. Local machine — actual state (checked)

| Tool | Found | Verdict |
|---|---|---|
| Python | **3.12.7** on PATH; **pip 25.0.1 → Python 3.13** (`C:\Python313`) | ✅ Present, but two installs — pin one |
| Node.js | **v22.23.3** | ✅ Required by CDK CLI even for Python CDK |
| npm | **10.9.9** | ✅ |
| git | **2.49.0** | ✅ |
| Docker | **28.4.0** | ✅ Optional (LocalStack) |
| **AWS CLI v2** | **❌ NOT installed** (`aws: command not found`) | **Must install first** |
| **AWS CDK CLI** | **❌ NOT installed** (`cdk: command not found`) | **Must install** (`npm i -g aws-cdk`) |

**Gaps to fix before anything else:**

```bash
# AWS CLI v2  (Windows installer — MSI)
# then authenticate:
aws configure                    # or: aws configure sso   (preferred)
# CDK CLI (Node-based, needed even though your app is Python)
npm install -g aws-cdk
cdk --version
```

Also fix the PATH confusion: `python` resolves to 3.12.7 while `pip` targets 3.13. Use `py -3.13` (the Windows launcher) or a project `.venv` consistently so local Python matches your Lambda runtime.

---

## 4. AWS account setup, in order (with the $100 credit)

**Step 0 — confirm your account *plan type* first.** Accounts created under the newer AWS model choose a **Free plan** (6-month, limited service set) or **Paid plan** (pay-as-you-go). ⚠️ *Some services are Paid-plan-only, and the terms around promotional credits differ by plan.* If you're on the Free plan, **verify Step Functions / DynamoDB / Bedrock are available to you** — if not, switch to Paid (your credit still applies). This is the one thing that can silently block the whole build, so check it before writing code.

**Step 1 — deploy identity.** Create an IAM user (or better, Identity Center user) with permission to deploy. Simplest for an assessment: `AdministratorAccess`. Least-privilege alternative: a policy covering CloudFormation, IAM (roles/policies/PassRole — bootstrap needs this), Lambda, Step Functions, DynamoDB, S3, CloudWatch Logs, SNS/SQS, EventBridge, SSM/ECR (bootstrap), STS, and `bedrock:*`. Generate an access key → `aws configure` (or an SSO profile).

**Step 2 — use `us-east-1`** (or `us-west-2`). Broadest service + Claude model availability; cheapest.

**Step 3 — bootstrap CDK** (one-time per account/region):

```bash
cdk bootstrap aws://<ACCOUNT_ID>/us-east-1
```

This creates the CDK staging S3 bucket and the IAM roles CDK assumes to deploy. **Requires IAM-create + CloudFormation permissions** — a common first-deploy failure if your identity is locked down.

**Step 4 — Bedrock model access (only if using real Claude).** This is the gotcha worth reading twice (verified from AWS docs):

- **Anthropic requires a one-time First-Time-Use (FTU) form** — account use-case + a **website URL**. With no company site, AWS explicitly allows a **GitHub profile / personal project URL**. Submit it once per account/org.
- Your IAM identity also needs **AWS Marketplace** permissions: `aws-marketplace:Subscribe`, `Unsubscribe`, `ViewSubscriptions` to enable the model.
- After submitting, status goes **`PENDING`** and invocations **still throw `AccessDeniedException`** until it flips to `AVAILABLE` (can take ~15 min, sometimes longer). Check with `aws bedrock get-foundation-model-availability`.
- On Bedrock, Claude is invoked with **your normal AWS credentials (SigV4)** — **no separate Anthropic API key**. That's the key point for the question: *using Claude via Bedrock consumes your AWS $100, not a separate Anthropic key.*

**Step 5 — confirm the credit is visible:** Billing & Cost Management → **Credits** ($100). ⚠️ Verify in Billing that **Bedrock token usage draws from the credit** — promotional-credit rules can exclude some Marketplace-tied charges; confirm before relying on it.

---

## 5. Cost strategy with $100

The stack is inherently near-free at assessment scale: Lambda (generous always-free), DynamoDB (25 GB / 25 RCU·WCU, near-always-free at low usage), Step Functions (large monthly state-transition allowance), CloudWatch/SQS/SNS negligible. The only real meter is **Bedrock tokens** — and a 3–4 step demo with occasional agent calls costs **cents**, not dollars. **$100 is far more than enough** for this assessment; treat the credit as a safety cushion, not a constraint.

Two ways to spend *nothing* on the LLM:

- **Stub the agent** behind the LLM-shaped interface (explicitly permitted) → $0, no FTU form, no model-access wait. **Recommended default**, with a guarded real-LLM path behind a flag for the demo.
- **LocalStack** (free Community, Docker installed) → fully local, but note it **doesn't faithfully emulate Bedrock or all Step Functions callback semantics**, so it's better for unit/integration tests than for the full pause/resume demo. If you go local, the assignment asks you to *explain why* in DESIGN.md.

---

## 6. Recommended Python stack (mapped to the rubric)

- **Orchestration:** **AWS Step Functions (Standard)** + **`.waitForTaskToken` callback pattern** — the canonical, correct answer for *durable human-in-the-loop*, and directly satisfies Start/Stop/Resume/Status and "wait days without burning compute." (`.sync` for job-style calls.)
- **Compute:** **AWS Lambda (Python 3.13 runtime)** — match your local interpreter. 3.14 is also current; 3.12/3.13/3.14 all supported.
- **State:** **DynamoDB** with conditional writes / optimistic concurrency + an idempotency key to nail "duplicate answers / resume" edge cases.
- **IaC:** **AWS CDK v2 in Python** (`aws-cdk-lib` from PyPI) — needs Node for the CLI but the app code is pure Python. Alternative: SAM / CloudFormation / Terraform.
- **Driver:** a small CLI (or API Gateway + Lambda) — no UI needed.
- **Seam:** one `Agent.decide(context) -> decision` interface with a *stub* impl now and a *Bedrock impl* (boto3 `bedrock-runtime` `InvokeModel`/`Converse`) behind it.

---

## 7. Security guardrails (and one hard reminder)

- Never commit `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, or `.env`. The `.gitignore` already lists `.env` (good) — keep keys in `~/.aws/credentials` or SSO, never in the repo.
- Prefer **SSO** over long-lived access keys if possible; if using keys, consider a dedicated low-privilege deploy user.
- Scope the Bedrock IAM policy to specific `anthropic.claude-*` model ARNs and the region you use.
- Set a **budget alarm** in AWS Billing as a backstop, even with credits.

---

## 8. Open items to verify (flagged honestly, not guessed)

1. **Account plan type** (Free vs Paid) and whether Step Functions/DynamoDB/Bedrock are unlocked on it — *blocking, check first.*
2. That **Bedrock usage draws down the $100** (not treated as an excluded Marketplace charge).
3. Live **2026 Bedrock Claude model IDs / regions** — the docs page has moved to a "models at a glance" layout; confirm exact IDs (e.g. `anthropic.claude-*`) in-console at build time. Live searches returned several empty results, so the newest 2026 model IDs and current AWS CDK / Python-runtime patch versions could not be verified from primary sources — treat those as "check in console/docs on day 1."
4. **LocalStack Community's** current coverage of the Step Functions callback pattern if taking the local route.

---

### TL;DR

Fetch, in this order: **(1) an AWS deploy identity** (access key or SSO) → **(2) pick `us-east-1`** → **(3) install AWS CLI + CDK CLI** (both missing on this box) → **(4) `cdk bootstrap`** → **(5) if using real Claude, submit the Anthropic FTU form + enable model access** (needs Marketplace perms; expect a `PENDING` wait). You do **not** need an Anthropic API key if you use Bedrock or stub the agent. $100 is comfortably sufficient; the real risk isn't cost, it's the free-vs-paid plan gate and the git history / `.claude/` skills+commands artifacts the graders explicitly read.