"""Append-only event envelopes stored in the ``events`` outbox table."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from .clock import now_iso
from .errors import ValidationError


def _decode_payload(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {"value": value}


def row_to_event(row: Any) -> dict[str, Any]:
    data = dict(row)
    event_type = data.get("type") or data.get("kind") or ""
    event_id = int(data.get("id") or 0)
    payload = _decode_payload(data.get("payload"))
    return {
        "id": event_id,
        "seq": event_id,
        "type": event_type,
        "aggregate_type": data.get("aggregate_type") or data.get("ref_type") or "",
        "aggregate_id": data.get("aggregate_id") or data.get("ref_id") or "",
        "payload": payload,
        "source": data.get("source") or "legacy",
        "schema_version": int(data.get("schema_version") or 1),
        "created_at": data.get("created_at") or "",
    }


def append_event(
    conn: sqlite3.Connection,
    type: str,
    aggregate_type: str,
    aggregate_id: str,
    payload: dict[str, Any] | None = None,
    *,
    source: str = "system",
    schema_version: int = 1,
    request_id: str = "",
    created_at: str | None = None,
) -> dict[str, Any]:
    """Insert one event using the caller's transaction (never commits itself)."""
    event_type = str(type or "").strip()
    if not event_type:
        raise ValueError("event type 不能为空")
    body = payload if isinstance(payload, dict) else {"value": payload}
    now = created_at or now_iso()
    try:
        body_json = json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValidationError("事件 payload 不是合法的 JSON 数据") from exc
    cur = conn.execute(
        """
        INSERT INTO events
          (kind, ref_type, ref_id, payload, created_at,
           type, aggregate_type, aggregate_id, source, schema_version, request_id)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            event_type,
            str(aggregate_type or ""),
            str(aggregate_id or ""),
            body_json,
            now,
            event_type,
            str(aggregate_type or ""),
            str(aggregate_id or ""),
            str(source or "system"),
            int(schema_version or 1),
            str(request_id or ""),
        ),
    )
    event_id = int(cur.lastrowid)
    return {
        "id": event_id,
        "seq": event_id,
        "type": event_type,
        "aggregate_type": str(aggregate_type or ""),
        "aggregate_id": str(aggregate_id or ""),
        "payload": body,
        "source": str(source or "system"),
        "schema_version": int(schema_version or 1),
        "created_at": now,
    }


def list_events(conn: sqlite3.Connection, *, after: int = 0, limit: int = 100) -> list[dict[str, Any]]:
    """Return events with ``id > after`` ordered by ascending id (no gaps)."""
    after = max(0, int(after or 0))
    limit = max(1, min(int(limit or 100), 1000))
    rows = conn.execute(
        "SELECT * FROM events WHERE id > ? ORDER BY id ASC LIMIT ?",
        (after, limit),
    ).fetchall()
    return [row_to_event(row) for row in rows]


def latest_event_id(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT COALESCE(MAX(id), 0) FROM events").fetchone()
    return int(row[0] or 0)