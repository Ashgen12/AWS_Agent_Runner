"""Shared construction for handlers (they all need a Runner with a Store)."""

from __future__ import annotations

from typing import Any

from ..agent import get_agent
from ..config import Config
from ..orchestration import Runner, StepFunctionsController
from ..store import Store

_runner: Runner | None = None


def get_runner() -> Runner:
    """Build (once per warm container) a Runner from the Lambda environment."""
    global _runner
    if _runner is None:
        cfg = Config.from_env()
        store = Store(cfg.table_name)
        controller = StepFunctionsController(cfg.state_machine_arn, region=cfg.region)
        _runner = Runner(store, cfg, controller, get_agent(cfg.agent_backend))
    return _runner


def log(message: str, **fields: Any) -> None:
    import json
    import sys

    print(json.dumps({"msg": message, **fields}), file=sys.stderr, flush=True)