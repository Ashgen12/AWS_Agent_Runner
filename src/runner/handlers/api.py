"""Minimal HTTP driver (optional): API Gateway -> this Lambda.

Not required — the CLI drives everything directly — but it shows the runner is
driver-agnostic and gives a second, non-CLI entry point. Routes are chosen by
``rawPath``.

  POST /runs                 {input: {...}}          -> start
  GET  /runs                                         -> list
  GET  /runs/{id}                                    -> status
  POST /runs/{id}/stop                               -> stop
  POST /runs/{id}/resume                             -> resume
  POST /runs/{id}/decision   {answer, answeredBy}    -> submit
  GET  /requests/pending                             -> pending requests
"""

from __future__ import annotations

import json
from typing import Any

from ..client import RunnerClient
from ..errors import Conflict, NotFound, RunnerError
from ..serde import dumps as json_dumps
from .common import log

_client: RunnerClient | None = None


def _get_client() -> RunnerClient:
    global _client
    if _client is None:
        _client = RunnerClient()
    return _client


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    method = event.get("requestContext", {}).get("http", {}).get("method", "GET")
    path = event.get("rawPath", "/")
    body = _body(event)
    client = _get_client()

    try:
        if method == "POST" and path == "/runs":
            run = client.start(body.get("input", body))
            return _ok(202, run)
        if method == "GET" and path == "/runs":
            return _ok(200, {"runs": client.list_runs()})
        if method == "GET" and path == "/requests/pending":
            return _ok(200, {"requests": client.list_pending()})
        if method == "POST" and path.endswith("/decision"):
            run_id = _run_id(path)
            res = client.submit(run_id, answer=body.get("answer"), answered_by=body.get("answeredBy", "http"))
            return _ok(200, res)
        if method == "POST" and path.endswith("/stop"):
            return _ok(200, client.stop(_run_id(path)))
        if method == "POST" and path.endswith("/resume"):
            return _ok(200, client.resume(_run_id(path)))
        if method == "GET" and path.startswith("/runs/"):
            return _ok(200, client.status(_run_id(path)))
        return _err(404, f"no route for {method} {path}")
    except NotFound as e:
        return _err(404, str(e))
    except Conflict as e:
        return _err(409, str(e))
    except RunnerError as e:
        return _err(422, str(e))
    except Exception as e:  # noqa: BLE001
        log("api_error", error=str(e), path=path, method=method)
        return _err(500, "internal error")


def _body(event: dict[str, Any]) -> dict[str, Any]:
    raw = event.get("body")
    if not raw:
        return {}
    if event.get("isBase64Encoded"):
        import base64

        raw = base64.b64decode(raw).decode()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {}


def _run_id(path: str) -> str:
    # /runs/{id}/stop -> id
    parts = [p for p in path.split("/") if p]
    if len(parts) >= 2 and parts[0] == "runs":
        return parts[1]
    raise NotFound(f"no run id in path {path}")


def _ok(status: int, payload: Any) -> dict[str, Any]:
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json"},
        "body": json_dumps(payload),
    }


def _err(status: int, message: str) -> dict[str, Any]:
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json"},
        "body": json_dumps({"error": message}),
    }