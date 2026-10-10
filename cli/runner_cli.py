"""Command-line driver for the runner.

This is the primary way to drive the system. It talks to AWS directly (boto3 via
``RunnerClient``); it does not go through API Gateway. Every command maps to one
of the six operations and prints what actually happened.

    python -m cli start examples/sample_input.json
    python -m cli status run-xxxx
    python -m cli list --pending
    python -m cli submit run-xxxx --answer approve --by alice
    python -m cli stop run-xxxx
    python -m cli resume run-xxxx

Environment (or edit nothing and rely on stack outputs):
    RUNNER_TABLE              DynamoDB table name
    RUNNER_STATE_MACHINE_ARN  state machine ARN
    AWS_REGION                e.g. us-east-1
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from runner.client import RunnerClient
from runner.config import Config
from runner.errors import Conflict, NotFound, RunnerError
from runner.serde import dumps as json_dumps

OK = "\033[32m"
DIM = "\033[2m"
BOLD = "\033[1m"
RESET = "\033[0m"


def _color(s: str, c: str) -> str:
    return f"{c}{s}{RESET}" if sys.stdout.isatty() else s


def _print_json(obj: Any) -> None:
    print(json_dumps(obj, indent=2))


def cmd_start(client: RunnerClient, args: argparse.Namespace) -> int:
    run_input = json.loads(sys.stdin.read()) if args.input == "-" else json.loads(
        open(args.input, encoding="utf-8").read()
    )
    run = client.start(run_input)
    print(f"{_color('started', OK)} {_color(run['run_id'], BOLD)}")
    print(f"  state: {run['state']}")
    print(f"  next:  python -m cli status {run['run_id']}")
    if args.json:
        _print_json(run)
    return 0


def cmd_status(client: RunnerClient, args: argparse.Namespace) -> int:
    view = client.status(args.run_id)
    if args.json:
        _print_json(view)
        return 0
    run = view["run"]
    print(f"{_color(run['run_id'], BOLD)}  {_color(run['state'], OK if run['state'] == 'COMPLETED' else DIM)}")
    print(f"  version:   {run['version']}")
    print(f"  step:      {run.get('current_step')}")
    print(f"  input:     {json_dumps(run['input'])}")
    print(f"  output:    {json_dumps(run.get('output'))}")
    print("  steps:")
    for s in view["steps"]:
        tail = "" if s.get("status") == "SUCCEEDED" else f"  ({s.get('error') or ''})"
        print(f"    - {s['step']:<18} {s['status']}{tail}")
    if view["pending_requests"]:
        print(f"  {_color('pending human input:', BOLD)}")
        for r in view["pending_requests"]:
            print(f"    ? {r['question']}")
            print(f"      answer with: python -m cli submit {run['run_id']} --answer <answer> --by <name>")
    print("  history:")
    for h in view["history"]:
        print(f"    {h['seq']:>3}  {h['at']}  {h['event']}")
    return 0


def cmd_list(client: RunnerClient, args: argparse.Namespace) -> int:
    if args.pending:
        items = client.list_pending()
        if args.json:
            _print_json(items)
            return 0
        if not items:
            print("no pending requests")
            return 0
        for r in items:
            print(f"{r['request_id']}  run={r['run_id']}  step={r['step']}  ? {r['question']}")
        return 0
    runs = client.list_runs()
    if args.json:
        _print_json(runs)
        return 0
    if not runs:
        print("no runs")
        return 0
    for r in sorted(runs, key=lambda x: x.get("created_at", "")):
        print(f"{r['run_id']}  {r['state']:<20} step={r.get('current_step')}")
    return 0


def cmd_submit(client: RunnerClient, args: argparse.Namespace) -> int:
    answer = _parse_answer(args.answer)
    res = client.submit(args.run_id, answer=answer, answered_by=args.by)
    if res.get("duplicate"):
        print(_color("already resolved — no change (idempotent)", DIM))
        print(f"  original answer: {json.dumps(res['request'].get('answer'))}")
        return 0
    print(f"{_color('decision recorded', OK)} for {res['request']['request_id']}")
    print(f"  resume: python -m cli status {args.run_id}")
    return 0


def cmd_stop(client: RunnerClient, args: argparse.Namespace) -> int:
    run = client.stop(args.run_id, reason=args.reason)
    print(f"{_color('stopped', OK)} {run['run_id']}  state={run['state']}")
    return 0


def cmd_resume(client: RunnerClient, args: argparse.Namespace) -> int:
    run = client.resume(args.run_id)
    print(f"{_color('resumed', OK)} {run['run_id']}  state={run['state']}  version={run['version']}")
    print(f"  completed steps are skipped; effect ledger prevents double side effects")
    return 0


def _parse_answer(raw: str) -> Any:
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return raw


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="runner", description="Pausable agent runner CLI")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("start", help="Start a run from a JSON input file ('-' for stdin)")
    s.add_argument("input", help="path to input JSON")
    s.set_defaults(func=cmd_start)

    s = sub.add_parser("status", help="Show a run's state, steps, pending requests and history")
    s.add_argument("run_id")
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("list", help="List runs, or pending human requests")
    s.add_argument("--pending", action="store_true", help="list pending human-input requests")
    s.set_defaults(func=cmd_list)

    s = sub.add_parser("submit", help="Submit a human decision for a waiting run")
    s.add_argument("run_id")
    s.add_argument("--answer", required=True, help="the decision (JSON or plain string)")
    s.add_argument("--by", default="cli-user", help="who answered")
    s.set_defaults(func=cmd_submit)

    s = sub.add_parser("stop", help="Stop a run (works while waiting for a human)")
    s.add_argument("run_id")
    s.add_argument("--reason", default="Stopped by operator")
    s.set_defaults(func=cmd_stop)

    s = sub.add_parser("resume", help="Resume a stopped or failed run")
    s.add_argument("run_id")
    s.set_defaults(func=cmd_resume)

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        client = RunnerClient(Config.from_env())
        return args.func(client, args)
    except NotFound as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except Conflict as e:
        print(f"error: {e}", file=sys.stderr)
        return 3
    except RunnerError as e:
        print(f"error: {e}", file=sys.stderr)
        return 4


if __name__ == "__main__":
    raise SystemExit(main())