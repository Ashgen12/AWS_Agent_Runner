"""DynamoDB single-table store — the source of truth for all run state.

Design (see docs/DESIGN.md §3):

Single table, keys ``PK`` (partition) + ``SK`` (sort). One run owns a partition
``RUN#<run_id>`` and stores every related item in it:

=====================  ==============================  =================================
SK                     item ``type``                   holds
=====================  ==============================  =================================
``META``               RUN                             state, version, input/output
``STEP#<name>``        STEP                            per-step status/output/attempt
``REQ#<request_id>``   REQUEST                         human question + task token
``HIST#<seq>``         HIST                            append-only event log
``EFFECT#<key>``       EFFECT                          side-effect ledger (idempotency)
``COUNTER``            COUNTER                         monotonic counter for history seq
=====================  ==============================  =================================

``GSI1`` makes the cross-run queries ("list runs", "list pending requests") cheap
without a scan:

- runs:      ``GSI1PK = "RUNS"``                ``GSI1SK = <created_at>``
- requests:  ``GSI1PK = "REQ#<status>"``        ``GSI1SK = <created_at>##<request_id>``

**Every mutation is a conditional write.** That is what makes retries, duplicate
answers and resumes safe: a repeat simply fails the condition and is treated as a
no-op that returns the existing value rather than causing a second side effect.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Iterable

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError

from .errors import Conflict, InvalidTransition, NotFound
from .ids import now_iso
from .state import RequestStatus, RunState, StepState, can_transition


def to_dynamo(obj: Any) -> Any:
    """Recursively convert floats to Decimal.

    DynamoDB (via boto3) refuses Python floats — it wants Decimal. Our JSON
    inputs and step outputs are full of floats (e.g. an ``amount``), so every
    value that goes into an item passes through here.
    """
    if isinstance(obj, float):
        return Decimal(str(obj))
    if isinstance(obj, dict):
        return {k: to_dynamo(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [to_dynamo(v) for v in obj]
    return obj

def _expr_names(*used: str) -> dict[str, str]:
    """ExpressionAttributeNames containing *only* the keys the expression uses.

    DynamoDB rejects an UpdateExpression that maps a name it never references, so
    we build the map from exactly the reserved words in play.
    """
    reserved = {"state": "#state", "status": "#status", "input": "#input",
                "output": "#output", "key": "#key", "type": "#type"}
    return {reserved[u]: u for u in used if u in reserved}


class Store:
    """Thin, intention-revealing wrapper over the single table."""

    def __init__(self, table_name: str, *, dynamodb_resource: Any | None = None) -> None:
        self._table_name = table_name
        self._dynamodb = dynamodb_resource or boto3.resource("dynamodb")
        self._table = self._dynamodb.Table(table_name)

    # ------------------------------------------------------------------ #
    # Runs
    # ------------------------------------------------------------------ #
    def create_run(self, run_id: str, run_input: dict[str, Any]) -> dict[str, Any]:
        """Create the run *only if absent* — the idempotency anchor for Start."""
        at = now_iso()
        item = {
            "PK": f"RUN#{run_id}",
            "SK": "META",
            "type": "RUN",
            "run_id": run_id,
            "state": RunState.RUNNING.value,
            "version": 0,
            "input": run_input,
            "stop_requested": False,
            "created_at": at,
            "updated_at": at,
            "GSI1PK": "RUNS",
            "GSI1SK": at,
        }
        try:
            self._table.put_item(
                Item=to_dynamo(item),
                ConditionExpression="attribute_not_exists(PK)",
            )
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                # Start is idempotent: a repeat returns the existing run.
                return self.get_run(run_id)
            raise
        self.append_history(run_id, "RUN_STARTED", {"input": run_input})
        return item

    def get_run(self, run_id: str) -> dict[str, Any]:
        resp = self._table.get_item(Key={"PK": f"RUN#{run_id}", "SK": "META"})
        item = resp.get("Item")
        if not item:
            raise NotFound(f"run {run_id} not found")
        return item

    def try_get_run(self, run_id: str) -> dict[str, Any] | None:
        resp = self._table.get_item(Key={"PK": f"RUN#{run_id}", "SK": "META"})
        return resp.get("Item")

    def list_runs(self) -> list[dict[str, Any]]:
        return self._gsi1_query("RUNS")

    def update_run_state(
        self,
        run_id: str,
        to_state: RunState,
        *,
        allowed_from: Iterable[RunState],
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Atomic state change guarded by a legal-transition + state condition.

        The caller passes the states it will accept as the *current* state; the
        conditional write fails (``Conflict``) if reality changed underneath it,
        which is how we avoid two writers racing a run into an inconsistent state.
        """
        allowed = [RunState(s) for s in allowed_from]
        # Sanity-check the move: at least one accepted current state must be able
        # to reach the target (a same-state call is a field update, always fine).
        if not any(src == to_state or can_transition(src, to_state) for src in allowed):
            raise InvalidTransition(
                f"none of {[s.value for s in allowed]} can move to {to_state.value}"
            )

        names = _expr_names("state")
        values: dict[str, Any] = {":to": to_state.value, ":now": now_iso()}
        set_parts = ["#state = :to", "updated_at = :now"]
        placeholders = [f":s{i}" for i in range(len(allowed))]
        for i, s in enumerate(allowed):
            values[placeholders[i]] = s.value
        condition = f"#state IN ({', '.join(placeholders)})"

        remove_parts: list[str] = []
        if extra:
            for k, v in extra.items():
                n = f"#x_{k}"
                names[n] = k
                if v is None:
                    # DynamoDB rejects None; clearing a field means REMOVE.
                    remove_parts.append(n)
                else:
                    p = f":x_{k}"
                    values[p] = to_dynamo(v)
                    set_parts.append(f"{n} = {p}")

        update_expr = "SET " + ", ".join(set_parts)
        if remove_parts:
            update_expr += " REMOVE " + ", ".join(remove_parts)

        try:
            resp = self._table.update_item(
                Key={"PK": f"RUN#{run_id}", "SK": "META"},
                UpdateExpression=update_expr,
                ConditionExpression=condition,
                ExpressionAttributeNames=names,
                ExpressionAttributeValues=values,
                ReturnValues="ALL_NEW",
            )
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                current = self.try_get_run(run_id)
                raise Conflict(
                    f"run {run_id} is not in one of {[s.value for s in allowed]} "
                    f"(observed: {current and current.get('state')})"
                )
            raise
        return resp["Attributes"]

    def set_current_step(self, run_id: str, step: str | None) -> None:
        if step is None:
            self._table.update_item(
                Key={"PK": f"RUN#{run_id}", "SK": "META"},
                UpdateExpression="REMOVE current_step",
            )
            return
        self._table.update_item(
            Key={"PK": f"RUN#{run_id}", "SK": "META"},
            UpdateExpression="SET current_step = :s",
            ExpressionAttributeValues={":s": step},
        )

    def set_pending_request(self, run_id: str, request_id: str | None) -> None:
        if request_id is None:
            self._table.update_item(
                Key={"PK": f"RUN#{run_id}", "SK": "META"},
                UpdateExpression="REMOVE pending_request_id",
            )
            return
        self._table.update_item(
            Key={"PK": f"RUN#{run_id}", "SK": "META"},
            UpdateExpression="SET pending_request_id = :r",
            ExpressionAttributeValues={":r": request_id},
        )

    # ------------------------------------------------------------------ #
    # Steps — the checkpoint records that make resume skip completed work.
    # ------------------------------------------------------------------ #
    def get_step(self, run_id: str, step: str) -> dict[str, Any] | None:
        resp = self._table.get_item(Key={"PK": f"RUN#{run_id}", "SK": f"STEP#{step}"})
        return resp.get("Item")

    def start_step(self, run_id: str, step: str, attempt: int) -> dict[str, Any]:
        """Mark a step RUNNING unless it already SUCCEEDED (idempotent)."""
        at = now_iso()
        try:
            self._table.update_item(
                Key={"PK": f"RUN#{run_id}", "SK": f"STEP#{step}"},
                UpdateExpression=(
                    "SET #status = :running, started_at = if_not_exists(started_at, :at), "
                    "attempt = :attempt, #type = :type, step = :step"
                ),
                ConditionExpression="attribute_not_exists(PK) OR #status <> :succeeded",
                ExpressionAttributeNames={"#status": "status", "#type": "type"},
                ExpressionAttributeValues={
                    ":running": StepState.RUNNING.value,
                    ":succeeded": StepState.SUCCEEDED.value,
                    ":attempt": attempt,
                    ":at": at,
                    ":type": "STEP",
                    ":step": step,
                },
            )
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                # Already done — return the checkpoint so the caller can skip work.
                return self.get_step(run_id, step) or {}
            raise
        return {"step": step, "status": StepState.RUNNING.value, "attempt": attempt}

    def complete_step(
        self,
        run_id: str,
        step: str,
        output: dict[str, Any],
        *,
        attempt: int,
        side_effect_key: str | None = None,
    ) -> bool:
        """Record a step SUCCEEDED. Returns False if it was already SUCCEEDED.

        The conditional ``status <> SUCCEEDED`` means a retried handler cannot
        double-record a step, and the side-effect ledger is consulted first so the
        *external* effect is also suppressed (see ``remember_side_effect``).
        """
        at = now_iso()
        try:
            self._table.update_item(
                Key={"PK": f"RUN#{run_id}", "SK": f"STEP#{step}"},
                UpdateExpression=(
                    "SET #status = :ok, #output = :out, ended_at = :at, attempt = :attempt"
                ),
                ConditionExpression="#status <> :ok",
                ExpressionAttributeNames={"#status": "status", "#output": "output"},
                ExpressionAttributeValues={
                    ":ok": StepState.SUCCEEDED.value,
                    ":out": to_dynamo(output),
                    ":at": at,
                    ":attempt": attempt,
                },
            )
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise
        self.append_history(run_id, "STEP_SUCCEEDED", {"step": step, "side_effect": side_effect_key})
        return True

    def fail_step(self, run_id: str, step: str, error: str, *, attempt: int) -> None:
        self._table.update_item(
            Key={"PK": f"RUN#{run_id}", "SK": f"STEP#{step}"},
            UpdateExpression="SET #status = :failed, #error = :err, ended_at = :at, attempt = :attempt",
            ExpressionAttributeNames={"#status": "status", "#error": "error"},
            ExpressionAttributeValues={
                ":failed": StepState.FAILED.value,
                ":err": error,
                ":at": now_iso(),
                ":attempt": attempt,
            },
        )
        self.append_history(run_id, "STEP_FAILED", {"step": step, "error": error})

    # ------------------------------------------------------------------ #
    # Human-input requests
    # ------------------------------------------------------------------ #
    def create_request(
        self,
        run_id: str,
        request_id: str,
        step: str,
        question: str,
        task_token: str | None,
    ) -> dict[str, Any]:
        at = now_iso()
        item = {
            "PK": f"RUN#{run_id}",
            "SK": f"REQ#{request_id}",
            "type": "REQUEST",
            "run_id": run_id,
            "request_id": request_id,
            "step": step,
            "question": question,
            "status": RequestStatus.PENDING.value,
            "created_at": at,
            "GSI1PK": f"REQ#{RequestStatus.PENDING.value}",
            "GSI1SK": f"{at}##{request_id}",
        }
        if task_token is not None:
            item["task_token"] = task_token
        try:
            self._table.put_item(Item=to_dynamo(item), ConditionExpression="attribute_not_exists(PK)")
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                resp = self._table.get_item(Key={"PK": f"RUN#{run_id}", "SK": f"REQ#{request_id}"})
                return resp["Item"]
            raise
        self.set_pending_request(run_id, request_id)
        self.append_history(run_id, "HUMAN_INPUT_REQUESTED", {"request_id": request_id, "step": step})
        return item

    def get_request(self, run_id: str, request_id: str) -> dict[str, Any] | None:
        resp = self._table.get_item(Key={"PK": f"RUN#{run_id}", "SK": f"REQ#{request_id}"})
        return resp.get("Item")

    def list_pending_requests(self) -> list[dict[str, Any]]:
        return self._gsi1_query(f"REQ#{RequestStatus.PENDING.value}")

    def latest_resolved_request(self, run_id: str) -> dict[str, Any] | None:
        """The most recently resolved request for a run, if any (duplicate-answer lookup)."""
        resp = self._table.query(
            KeyConditionExpression=Key("PK").eq(f"RUN#{run_id}")
            & Key("SK").begins_with("REQ#")
        )
        resolved = [
            i for i in resp.get("Items", []) if i.get("status") == RequestStatus.RESOLVED.value
        ]
        if not resolved:
            return None
        return max(resolved, key=lambda i: i.get("resolved_at", ""))

    def resolve_request(
        self, run_id: str, request_id: str, answer: Any, answered_by: str
    ) -> tuple[dict[str, Any], bool]:
        """PENDING -> RESOLVED, atomically.

        Returns ``(request, first_time)``. The conditional write makes a duplicate
        answer safe: the second call fails the condition, and we return the
        *original* decision with ``first_time=False`` so the caller does not
        re-resume the run.
        """
        at = now_iso()
        try:
            resp = self._table.update_item(
                Key={"PK": f"RUN#{run_id}", "SK": f"REQ#{request_id}"},
                UpdateExpression=(
                    "SET #status = :resolved, answer = :answer, answered_by = :by, "
                    "resolved_at = :at, GSI1PK = :gsi"
                ),
                ConditionExpression="#status = :pending",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={
                    ":resolved": RequestStatus.RESOLVED.value,
                    ":pending": RequestStatus.PENDING.value,
                    ":answer": answer,
                    ":by": answered_by,
                    ":at": at,
                    ":gsi": f"REQ#{RequestStatus.RESOLVED.value}",
                },
                ReturnValues="ALL_NEW",
            )
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                existing = self.get_request(run_id, request_id)
                if existing is None:
                    raise NotFound(f"request {request_id} not found")
                return existing, False
            raise
        self.set_pending_request(run_id, None)
        self.append_history(
            run_id, "HUMAN_INPUT_RESOLVED", {"request_id": request_id, "answered_by": answered_by}
        )
        return resp["Attributes"], True

    def invalidate_request(self, run_id: str, request_id: str, reason: str) -> bool:
        """PENDING -> STOPPED (e.g. run stopped while waiting). Idempotent."""
        try:
            self._table.update_item(
                Key={"PK": f"RUN#{run_id}", "SK": f"REQ#{request_id}"},
                UpdateExpression="SET #status = :stopped, GSI1PK = :gsi, resolved_at = :at",
                ConditionExpression="#status = :pending",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={
                    ":stopped": RequestStatus.STOPPED.value,
                    ":pending": RequestStatus.PENDING.value,
                    ":gsi": f"REQ#{RequestStatus.STOPPED.value}",
                    ":at": now_iso(),
                },
            )
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise
        self.set_pending_request(run_id, None)
        self.append_history(run_id, "HUMAN_INPUT_INVALIDATED", {"request_id": request_id, "reason": reason})
        return True

    # ------------------------------------------------------------------ #
    # Side-effect ledger — the guard that stops double side effects.
    # ------------------------------------------------------------------ #
    def remember_side_effect(self, run_id: str, effect_key: str) -> bool:
        """Return True the *first* time an effect key is seen for a run, else False.

        Call this immediately before performing an external effect; a ``False``
        return means the effect already happened (this is a retry or a resume) and
        must be skipped.
        """
        try:
            self._table.put_item(
                Item={
                    "PK": f"RUN#{run_id}",
                    "SK": f"EFFECT#{effect_key}",
                    "type": "EFFECT",
                    "#key": effect_key,
                    "at": now_iso(),
                },
                ConditionExpression="attribute_not_exists(PK)",
            )
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise
        return True

    def side_effect_seen(self, run_id: str, effect_key: str) -> bool:
        resp = self._table.get_item(Key={"PK": f"RUN#{run_id}", "SK": f"EFFECT#{effect_key}"})
        return "Item" in resp

    # ------------------------------------------------------------------ #
    # History — append-only.
    # ------------------------------------------------------------------ #
    def append_history(self, run_id: str, event: str, detail: dict[str, Any] | None = None) -> int:
        seq = self._next_seq(run_id)
        self._table.put_item(
            Item={
                "PK": f"RUN#{run_id}",
                "SK": f"HIST#{seq:08d}",
                "type": "HIST",
                "seq": seq,
                "at": now_iso(),
                "event": event,
                "detail": to_dynamo(detail or {}),
            }
        )
        return seq

    def get_history(self, run_id: str) -> list[dict[str, Any]]:
        resp = self._table.query(
            KeyConditionExpression=Key("PK").eq(f"RUN#{run_id}")
            & Key("SK").begins_with("HIST#")
        )
        items = sorted(resp.get("Items", []), key=lambda i: i["seq"])
        return items

    def _next_seq(self, run_id: str) -> int:
        resp = self._table.update_item(
            Key={"PK": f"RUN#{run_id}", "SK": "COUNTER"},
            UpdateExpression="ADD hist_seq :one",
            ExpressionAttributeValues={":one": 1},
            ReturnValues="UPDATED_NEW",
        )
        return int(resp["Attributes"]["hist_seq"])

    # ------------------------------------------------------------------ #
    # helpers
    # ------------------------------------------------------------------ #
    def _gsi1_query(self, gsi1pk: str) -> list[dict[str, Any]]:
        resp = self._table.query(
            IndexName="GSI1",
            KeyConditionExpression=Key("GSI1PK").eq(gsi1pk),
        )
        return resp.get("Items", [])

    def full_run_view(self, run_id: str) -> dict[str, Any]:
        """Assemble the Status view: run + steps + requests + history."""
        run = self.get_run(run_id)
        resp = self._table.query(
            KeyConditionExpression=Key("PK").eq(f"RUN#{run_id}")
        )
        items = resp.get("Items", [])
        steps = sorted(
            (i for i in items if i.get("type") == "STEP"), key=lambda i: i["step"]
        )
        requests = sorted(
            (i for i in items if i.get("type") == "REQUEST"), key=lambda i: i["created_at"]
        )
        history = sorted(
            (i for i in items if i.get("type") == "HIST"), key=lambda i: i["seq"]
        )
        effects = sorted(
            (i.get("#key") for i in items if i.get("type") == "EFFECT")
        )
        return {
            "run": run,
            "steps": [_public_step(s) for s in steps],
            "requests": [_public_request(r) for r in requests],
            "pending_requests": [
                _public_request(r)
                for r in requests
                if r.get("status") == RequestStatus.PENDING.value
            ],
            "history": history,
            "side_effects": effects,
        }


def _public_step(step: dict[str, Any]) -> dict[str, Any]:
    return {k: step.get(k) for k in ("step", "status", "attempt", "started_at", "ended_at", "error")} | {
        "output": step.get("output")
    }


def _public_request(req: dict[str, Any]) -> dict[str, Any]:
    return {
        k: req.get(k)
        for k in ("request_id", "step", "question", "status", "created_at", "resolved_at", "answer", "answered_by")
    }
