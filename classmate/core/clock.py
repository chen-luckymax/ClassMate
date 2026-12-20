"""Small pure helpers shared by the local backend foundation."""

from __future__ import annotations

import uuid
from datetime import datetime


def now_iso() -> str:
    """Local naive ISO timestamp matching the existing ClassMate data files."""
    return datetime.now().isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    """Short, URL-safe id with a readable prefix."""
    clean = "".join(ch for ch in str(prefix or "id").lower() if ch.isalnum() or ch in "_-") or "id"
    return f"{clean}_{uuid.uuid4().hex[:12]}"