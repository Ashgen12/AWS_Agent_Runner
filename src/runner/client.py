"""The driver API — one object both the CLI and the HTTP handler call.

The client is what a user/tool actually talks to. It owns a ``Runner`` and
exposes the six operations. Keeping it separate from the CLI means the same
behaviour is available over HTTP (see ``handlers/api.py``) for free, and the CLI
inherits every guarantee (idempotency, state transitions) automatically.
"""

from __future__ import annotations

from typing import Any

from .agent import get_agent
from .config import Config
from .orchestration import Runner, StepFunctionsController
from .store import Store


class RunnerClient:
    def __init__(self, config: Config | None = None, *, store=None, controller=None, agent=None):
        self.config = config or Config.from_env()
        self.store = store or Store(self.config.table_name)
        self.controller = controller or StepFunctionsController(
            self.config.state_machine_arn, region=self.config.region
        )
        self.agent = agent or get_agent(self.config.agent_backend)
        self.runner = Runner(self.store, self.config, self.controller, self.agent)

    # convenience wrappers so callers import one thing
    def start(self, run_input: dict[str, Any], **kw):
        return self.runner.start(run_input, **kw)

    def status(self, run_id: str):
        return self.runner.status(run_id)

    def stop(self, run_id: str, **kw):
        return self.runner.stop(run_id, **kw)

    def resume(self, run_id: str):
        return self.runner.resume(run_id)

    def submit(self, run_id: str, *, answer: Any, answered_by: str = "unknown"):
        return self.runner.submit(run_id, answer=answer, answered_by=answered_by)

    def list_runs(self):
        return self.store.list_runs()

    def list_pending(self):
        return self.store.list_pending_requests()