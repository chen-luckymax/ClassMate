"""SQLite-backed chat transcript shared by the web classroom and desktop pet.

Both surfaces used to keep messages only in memory (React state / controller
dict).  Persisting the transcript to ``classmate.db`` makes refresh and restart
lossless and lets the web page and the desktop card read the same conversation
for a run.  Every method is best-effort at the call site: a locked or missing
database must never break answering a question.
"""

from __future__ import annotations

import json
import re
from typing import Any

from .core import Database, now_iso
from .core.migrations import LATEST_VERSION

_MAX_META_JSON = 16_000
_RUN_ID_RE = re.compile(r"^[\w.:/@-]{0,160}$", re.UNICODE)
_SKIP_META_KEYS = {"streaming"}
_BULKY_META_KEYS = ("anchors", "focus_context", "excerpts")


def _clean_run_id(run_id: Any) -> str:
    value = str(run_id or "").strip()
    if len(value) > 160 or not _RUN_ID_RE.fullmatch(value):
        return value[:160]
    return value


def _clean_role(role: Any) -> str:
    text = str(role or "").strip().lower()
    return "user" if text == "user" else "assistant"


def _sanitize_meta(meta: Any) -> dict[str, Any]:
    """Keep lightweight, JSON-safe metadata; never persist base64 screenshots."""
    if not isinstance(meta, dict):
        return {}
    out: dict[str, Any] = {}
    for key, value in meta.items():
        name = str(key)
        if not name or name.startswith("_") or name in _SKIP_META_KEYS:
            continue
        if name == "image":
            # Desktop stores a small local thumbnail path; web sends a data URL
            # that would bloat every row and cannot be rendered from DB anyway.
            if isinstance(value, str) and value.strip() and not value.startswith("data:"):
                out[name] = value.strip()[:1000]
            continue
        try:
            encoded = json.dumps(value, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError, OverflowError, RecursionError):
            continue
        if len(encoded) > 4000:
            continue
        out[name] = value
    if len(json.dumps(out, ensure_ascii=False)) <= _MAX_META_JSON:
        return out
    for key in _BULKY_META_KEYS:
        out.pop(key, None)
        if len(json.dumps(out, ensure_ascii=False)) <= _MAX_META_JSON:
            return out
    return {"truncated": True}


def _row_to_record(row: Any) -> dict[str, Any]:
    try:
        meta = json.loads(row["meta_json"] or "{}")
    except (TypeError, ValueError):
        meta = {}
    if not isinstance(meta, dict):
        meta = {}
    meta.pop("streaming", None)
    return {
        "id": int(row["id"]),
        "run_id": str(row["run_id"] or ""),
        "role": _clean_role(row["role"]),
        "content": str(row["content"] or ""),
        "source": str(row["source"] or ""),
        "meta": meta,
        "created_at": str(row["created_at"] or ""),
        "updated_at": str(row["updated_at"] or ""),
    }


class ChatStore:
    def __init__(self, settings_or_db: Any):
        if isinstance(settings_or_db, Database):
            self.settings = None
            self.db = settings_or_db
        else:
            self.settings = settings_or_db
            self.db = Database.from_settings(settings_or_db)
        self._ready = False

    def _ensure(self) -> bool:
        if self._ready:
            return True
        parent = self.db.path.parent
        if not parent.is_dir():
            # Never create a data directory just because a chat message was
            # appended (tests / preview controllers may use a placeholder path).
            return False
        try:
            version = int(self.db.version()) if self.db.path.is_file() else 0
        except Exception:
            version = 0
        if version < LATEST_VERSION or not self.db.path.is_file():
            self.db.initialize()
        self._ready = True
        return True

    def messages(
        self,
        run_id: str,
        *,
        limit: int = 200,
        after_id: int = 0,
    ) -> list[dict[str, Any]]:
        if not self.db.path.is_file():
            return []
        if not self._ensure():
            return []
        safe_run = _clean_run_id(run_id)
        safe_limit = max(1, min(int(limit or 200), 500))
        try:
            with self.db.read() as conn:
                if after_id and int(after_id) > 0:
                    rows = conn.execute(
                        "SELECT id, run_id, role, content, source, meta_json, created_at, updated_at "
                        "FROM chat_messages WHERE run_id = ? AND id > ? ORDER BY id ASC LIMIT ?",
                        (safe_run, int(after_id), safe_limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM ("
                        "SELECT id, run_id, role, content, source, meta_json, created_at, updated_at "
                        "FROM chat_messages WHERE run_id = ? ORDER BY id DESC LIMIT ?"
                        ") ORDER BY id ASC",
                        (safe_run, safe_limit),
                    ).fetchall()
        except Exception:
            return []
        return [_row_to_record(row) for row in rows]

    def append(
        self,
        run_id: str,
        role: str,
        content: str,
        *,
        source: str = "",
        meta: dict[str, Any] | None = None,
    ) -> int:
        if not self._ensure():
            return 0
        now = now_iso()
        safe_run = _clean_run_id(run_id)
        safe_role = _clean_role(role)
        safe_meta = json.dumps(_sanitize_meta(meta), ensure_ascii=False)
        with self.db.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO chat_messages (run_id, role, content, source, meta_json, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (
                    safe_run,
                    safe_role,
                    str(content or "")[:60_000],
                    str(source or "")[:200],
                    safe_meta,
                    now,
                    now,
                ),
            )
            return int(cur.lastrowid)

    def update(
        self,
        message_id: int,
        *,
        content: str | None = None,
        source: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> bool:
        if not message_id or not self.db.path.is_file() or not self._ensure():
            return False
        now = now_iso()
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT content, source, meta_json FROM chat_messages WHERE id = ?",
                (int(message_id),),
            ).fetchone()
            if row is None:
                return False
            new_content = str(row["content"] or "") if content is None else str(content)[:60_000]
            new_source = str(row["source"] or "") if source is None else str(source)[:200]
            if meta is None:
                new_meta = str(row["meta_json"] or "{}")
            else:
                try:
                    existing = json.loads(row["meta_json"] or "{}")
                except (TypeError, ValueError):
                    existing = {}
                if not isinstance(existing, dict):
                    existing = {}
                existing.update(_sanitize_meta(meta))
                new_meta = json.dumps(existing, ensure_ascii=False)
            conn.execute(
                "UPDATE chat_messages SET content=?, source=?, meta_json=?, updated_at=? WHERE id=?",
                (new_content, new_source, new_meta, now, int(message_id)),
            )
            return True

    def last_id(self, run_id: str) -> int:
        if not self.db.path.is_file() or not self._ensure():
            return 0
        safe_run = _clean_run_id(run_id)
        try:
            with self.db.read() as conn:
                row = conn.execute(
                    "SELECT COALESCE(MAX(id), 0) AS max_id FROM chat_messages WHERE run_id = ?",
                    (safe_run,),
                ).fetchone()
            return int(row["max_id"] or 0) if row is not None else 0
        except Exception:
            return 0


def ensure_chat_schema(db: Database) -> None:
    """Migrate a core database so chat_messages exists (used by API boot)."""
    if not db.path.is_file() or db.version() < LATEST_VERSION:
        db.initialize()