"""SQLite-backed chat transcript helpers for the desktop pet controller."""

from __future__ import annotations

import logging
import time
from typing import Any

from .chat_store import ChatStore

LOGGER = logging.getLogger(__name__)
MAX_HISTORY_MESSAGES = 40


class PetChatStoreMixin:
    def _get_chat_store(self) -> ChatStore:
        if self._chat_store is None:
            self._chat_store = ChatStore(self.settings)
        return self._chat_store

    @staticmethod
    def _chat_row_to_message(record: dict[str, Any]) -> dict[str, Any]:
        meta = record.get("meta") if isinstance(record.get("meta"), dict) else {}
        message: dict[str, Any] = {
            "role": str(record.get("role") or "assistant"),
            "content": str(record.get("content") or ""),
            "source": str(record.get("source") or ""),
        }
        for key, value in meta.items():
            if key in {"role", "content", "source", "_db_id"} or str(key).startswith("_"):
                continue
            message[key] = value
        message["_db_id"] = int(record.get("id") or 0)
        return message

    def _load_chat(self, run_id: str) -> list[dict[str, Any]]:
        if run_id in self._chat_loaded:
            return self.conversations.setdefault(run_id, [])
        self._chat_loaded.add(run_id)
        messages: list[dict[str, Any]] = []
        last_id = 0
        try:
            records = self._get_chat_store().messages(run_id, limit=MAX_HISTORY_MESSAGES)
            for record in records:
                last_id = max(last_id, int(record.get("id") or 0))
                messages.append(self._chat_row_to_message(record))
        except Exception:
            messages = []
        self.conversations[run_id] = messages[-MAX_HISTORY_MESSAGES:]
        self._chat_last_id[run_id] = last_id
        self._chat_synced_at[run_id] = time.monotonic()
        return self.conversations[run_id]

    def _sync_chat(self, run_id: str, *, force: bool = False) -> None:
        """Pull new messages written by the web page (shared SQLite transcript)."""
        if run_id not in self._chat_loaded:
            self._load_chat(run_id)
            return
        now = time.monotonic()
        if not force and now - self._chat_synced_at.get(run_id, 0.0) < 1.0:
            return
        self._chat_synced_at[run_id] = now
        try:
            records = self._get_chat_store().messages(
                run_id, after_id=self._chat_last_id.get(run_id, 0), limit=MAX_HISTORY_MESSAGES
            )
        except Exception:
            return
        if not records:
            return
        history = self._chat(run_id)
        existing = {m.get("_db_id") for m in history if m.get("_db_id")}
        last_id = self._chat_last_id.get(run_id, 0)
        for record in records:
            row_id = int(record.get("id") or 0)
            last_id = max(last_id, row_id)
            if row_id in existing:
                continue
            message = self._chat_row_to_message(record)
            message.pop("streaming", None)
            history.append(message)
            existing.add(row_id)
        overflow = len(history) - MAX_HISTORY_MESSAGES
        if overflow > 0:
            del history[:overflow]
        self._chat_last_id[run_id] = last_id

    def _persist_chat_message(self, run_id: str, message: dict[str, Any]) -> None:
        try:
            meta = {
                key: value
                for key, value in message.items()
                if key not in {"role", "content", "source", "streaming"} and not str(key).startswith("_")
            }
            row_id = self._get_chat_store().append(
                run_id,
                str(message.get("role") or "assistant"),
                str(message.get("content") or ""),
                source=str(message.get("source") or ""),
                meta=meta,
            )
            if row_id:
                message["_db_id"] = row_id
                self._chat_last_id[run_id] = max(self._chat_last_id.get(run_id, 0), row_id)
        except Exception:
            LOGGER.debug("persist desktop chat message failed", exc_info=True)

    def _update_chat_message(self, run_id: str, message: dict[str, Any]) -> None:
        row_id = message.get("_db_id")
        if not row_id:
            return
        try:
            meta = {
                key: value
                for key, value in message.items()
                if key not in {"role", "content", "source", "streaming"} and not str(key).startswith("_")
            }
            self._get_chat_store().update(
                int(row_id),
                content=str(message.get("content") or ""),
                source=str(message.get("source") or ""),
                meta=meta,
            )
        except Exception:
            LOGGER.debug("update desktop chat message failed", exc_info=True)

    def _chat(self, run_id: str) -> list[dict[str, Any]]:
        if run_id not in self._chat_loaded:
            return self._load_chat(run_id)
        return self.conversations.setdefault(run_id, [])

    def _append_chat(self, run_id: str, message: dict[str, Any]) -> None:
        history = self._chat(run_id)
        self._persist_chat_message(run_id, message)
        history.append(message)
        overflow = len(history) - MAX_HISTORY_MESSAGES
        if overflow > 0:
            del history[:overflow]

    def current_chat(self) -> list[dict[str, Any]]:
        if not self.run:
            return []
        run_id = str(self.run["run_id"])
        self._sync_chat(run_id)
        return self._chat(run_id)