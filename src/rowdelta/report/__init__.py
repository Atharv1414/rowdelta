"""Renderers for a DiffResult: terminal (rich), Markdown, HTML and JSON."""

from __future__ import annotations

import datetime as _dt
import decimal
import json
from typing import Any

from rowdelta.model import DiffResult

MAX_CELL = 80


def show(value: Any, null: str = "NULL") -> str:
    """A value as a short, unambiguous string. Text with edge spaces or empty text is quoted."""
    if value is None:
        return null
    if isinstance(value, str):
        s = value if value.strip() == value and value else repr(value)
    elif isinstance(value, float):
        s = repr(value)
    else:
        s = str(value)
    s = s.replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
    return s if len(s) <= MAX_CELL else s[: MAX_CELL - 1] + "…"


def key_text(key: dict[str, Any]) -> str:
    return ", ".join(f"{k}={show(v)}" for k, v in key.items())


def _json_default(o: Any) -> Any:
    if isinstance(o, (_dt.date, _dt.datetime, _dt.time)):
        return o.isoformat()
    if isinstance(o, decimal.Decimal):
        return str(o)
    if isinstance(o, (bytes, bytearray)):
        return o.hex()
    if isinstance(o, tuple):
        return list(o)
    return str(o)


def to_json(result: DiffResult, indent: int | None = 2) -> str:
    return json.dumps(result.to_dict(), default=_json_default, indent=indent, ensure_ascii=False)


def pct(n: int, total: int) -> str:
    if total <= 0:
        return ""
    p = 100 * n / total
    if n and p < 0.1:
        return "<0.1%"
    return f"{p:.1f}%"
