"""Shared chat history endpoints (SQLite-backed, used by web and desktop)."""

from __future__ import annotations

from fastapi import FastAPI, Query

from ...chat_store import ChatStore
from ..http import PROTECTED_RESPONSES
from ..schemas import ChatHistoryOut, ChatMessageOut


def register_chat_routes(app: FastAPI, resolve_runtime) -> None:
    @app.get("/api/v1/chat", response_model=ChatHistoryOut, responses=PROTECTED_RESPONSES)
    def chat_history(
        run_id: str = Query(default="", max_length=160),
        limit: int = Query(default=200, ge=1, le=500),
    ):
        _, active_db, _ = resolve_runtime()
        records = ChatStore(active_db).messages(run_id, limit=limit)
        return {
            "run_id": run_id,
            "messages": [ChatMessageOut(**record) for record in records],
        }