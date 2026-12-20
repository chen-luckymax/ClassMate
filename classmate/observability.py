"""Structured JSON-line logging for the local API and worker.

Console output stays human-readable; the JSONL file under ``data/logs`` is the
stable machine-readable stream used by soak checks and error drills.  Each line
carries ``ts``, ``level``, ``logger``, ``message`` and any structured ``extra``
fields (for example ``request_id`` / ``method`` / ``path`` / ``status``).
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

_STANDARD_ATTRS = frozenset(logging.makeLogRecord({}).__dict__) | {"message", "asctime"}


class JsonLineFormatter(logging.Formatter):
    """Format one log record as a single JSON object per line."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key in _STANDARD_ATTRS or key.startswith("_"):
                continue
            payload[key] = value if isinstance(value, (str, int, float, bool, type(None))) else str(value)
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        try:
            return json.dumps(payload, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError):
            payload["extra_repr"] = repr(payload)
            return json.dumps(
                {key: value for key, value in payload.items() if key != "extra_repr"},
                ensure_ascii=False,
                default=str,
            )


def configure_file_logging(
    log_path: str | Path,
    *,
    level: int = logging.INFO,
    max_bytes: int = 2_000_000,
    backup_count: int = 3,
) -> Path:
    """Attach an idempotent rotating JSONL handler to the root logger."""
    path = Path(log_path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(min(root.level or level, level) if root.level else level)
    for handler in root.handlers:
        existing = getattr(handler, "_classmate_json_path", None)
        if existing == str(path):
            return path
    handler = RotatingFileHandler(path, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8")
    handler.setLevel(level)
    handler.setFormatter(JsonLineFormatter())
    handler._classmate_json_path = str(path)  # type: ignore[attr-defined]
    root.addHandler(handler)
    return path