# AGENTS.md

Guidance for Codex / other agentic tools. The authoritative project context is
[`CLAUDE.md`](CLAUDE.md) — read it first. This file only notes the few
Codex-specific differences.

## Same rules apply

All conventions and guardrails in `CLAUDE.md` apply unchanged: `src/` layout,
idempotent mutations via `store.py`, state transitions via `state.py`, one agent
interface in `agent.py`, no LLM calls outside `Agent.decide`, no secrets in the repo.

## Commands

Identical to `CLAUDE.md` ("Commands" section). `pytest -q` runs the suite with no
AWS access; `cdk deploy` / `cdk destroy` manage infra from `infra/`.

## Reusable know-how

The workflows under `.claude/skills/` and `.claude/commands/` are plain Markdown
and not Claude-specific — a Codex session can follow them the same way:

- `.claude/skills/add-pipeline-step/SKILL.md` — how to add a pipeline step safely.
- `.claude/skills/deploy-and-verify/SKILL.md` — deploy and confirm it worked.
- `.claude/commands/new-step.md`, `deploy.md`, `test-run.md`, `new-run.md`.

## Guardrails

Do not enable an LLM backend by default, and do not commit credentials.