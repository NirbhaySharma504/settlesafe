"""Structured JSON-lines logging to stdout (PLAN §3.3).

Every record has ``@timestamp, service, level, message, event.dataset`` plus build
metadata. Filebeat ships stdout to Logstash, which routes by ``event.dataset``.
"""

from __future__ import annotations

import json
import sys
import threading
from datetime import UTC, datetime
from typing import Any

from app.common import config

_lock = threading.Lock()


def _default(obj: Any) -> Any:
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, set | frozenset | tuple):
        return list(obj)
    return str(obj)


def utc_iso(ts: datetime | None = None) -> str:
    ts = ts or datetime.now(UTC)
    return ts.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def build_record(dataset: str, message: str, level: str = "info", **fields: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "@timestamp": utc_iso(),
        "service": config.service_name(),
        "level": level,
        "message": message,
        "event": {"dataset": dataset},
        "git_sha": config.git_sha(),
        "build_number": config.build_number(),
    }
    for key, value in fields.items():
        if key in {"@timestamp", "event"}:
            continue
        record[key] = value
    return record


def log(dataset: str, message: str, level: str = "info", stream=None, **fields: Any) -> dict[str, Any]:
    """Write one JSON line and return the record (handy for tests)."""
    record = build_record(dataset, message, level, **fields)
    line = json.dumps(record, default=_default, separators=(",", ":"))
    out = stream or sys.stdout
    with _lock:
        out.write(line + "\n")
        out.flush()
    return record
