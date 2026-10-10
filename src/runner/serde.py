"""JSON serialisation that understands DynamoDB's ``Decimal``.

DynamoDB returns numbers as ``Decimal``; the stdlib ``json`` module refuses
those. The CLI and the HTTP API both serialise run state, so both use this
instead of ``json.dumps`` directly.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any


def json_default(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        # 4210.5 -> 4210.5 ; 3 -> 3 (not 3.0)
        return int(obj) if obj == obj.to_integral_value() else float(obj)
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def dumps(obj: Any, **kwargs: Any) -> str:
    kwargs.setdefault("default", json_default)
    return json.dumps(obj, **kwargs)