from __future__ import annotations

import json
import os
from typing import Callable

PREFIX = "@@progress "


def _number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number.is_integer():
        return int(number)
    return round(number, 2)


def enabled() -> bool:
    return os.environ.get("MUSESHEET_JOB_PROGRESS") == "1"


def emit(stage: str, message: str, *, percent: float | None = None,
         completed: int | None = None, total: int | None = None,
         active: bool = True, **extra) -> None:
    if not enabled():
        return
    payload: dict = {"stage": str(stage), "message": str(message), "active": bool(active)}
    if percent is not None:
        try:
            payload["percent"] = round(max(0.0, min(100.0, float(percent))), 1)
        except (TypeError, ValueError):
            pass
    if completed is not None:
        value = _number(completed)
        if value is not None:
            payload["completed"] = value
    if total is not None:
        value = _number(total)
        if value is not None:
            payload["total"] = value
    payload.update({key: value for key, value in extra.items() if value is not None})
    print(PREFIX + json.dumps(payload, ensure_ascii=False, separators=(",", ":")), flush=True)


def emitter(base: float = 0.0, span: float = 100.0, *, prefix: str = "",
            stage: str | None = None) -> Callable:
    base, span = float(base), float(span)

    def emit_mapped(name: str, message: str, *, percent: float | None = None,
                    **kwargs) -> None:
        mapped = None
        if percent is not None:
            try:
                mapped = base + max(0.0, min(100.0, float(percent))) * span / 100.0
            except (TypeError, ValueError):
                mapped = None
        text = f"{prefix}{message}" if prefix else str(message)
        emit(stage or name, text, percent=mapped, **kwargs)

    return emit_mapped


def parse_line(line: str) -> dict | None:
    if not isinstance(line, str) or not line.startswith(PREFIX):
        return None
    try:
        payload = json.loads(line[len(PREFIX):])
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None
