"""Shared singletons and run lookups for every view.

Views must not build their own ``Settings``/``TaskService``: two services in one
process means two caches and two ideas of which run is current. ``settings()``
and ``service()`` hand out exactly one instance per environment snapshot, so a
rerun never rebuilds them, while a changed ``CLASSMATE_*`` environment (tests,
a second data root) is not served an object built at import time.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

from classmate.config import Settings  # noqa: E402
from classmate.profile import ProfileStore  # noqa: E402
from classmate.service import TaskService  # noqa: E402

_ENV_PREFIXES = ("CLASSMATE_", "OPENAI_", "CSGCLAW_")
_PAIRS: dict[tuple[tuple[str, str], ...], tuple[Settings, TaskService]] = {}


def _env_key() -> tuple[tuple[str, str], ...]:
    return tuple(sorted((k, v) for k, v in os.environ.items() if k.startswith(_ENV_PREFIXES)))


def _pair() -> tuple[Settings, TaskService]:
    key = _env_key()
    pair = _PAIRS.get(key)
    if pair is None:
        settings = Settings.from_env()
        pair = (settings, TaskService(settings))
        _PAIRS[key] = pair
    return pair


def settings() -> Settings:
    return _pair()[0]


def service() -> TaskService:
    return _pair()[1]


@st.cache_data(ttl=5, show_spinner=False)
def _profile_health(url: str, key: tuple[tuple[str, str], ...]) -> bool:
    store = ProfileStore(settings())
    try:
        return store.health()
    finally:
        store.close()


def profile_health(url: str) -> bool:
    return _profile_health(url, _env_key())


def list_runs() -> list[dict[str, Any]]:
    return service().list_runs()


def find_run(run_id: str) -> dict[str, Any] | None:
    for run in list_runs():
        if run["run_id"] == run_id:
            return run
    return None


def active_run_id() -> str:
    """Query param wins, then the session, then the newest run."""
    query_run = str(st.query_params.get("run", "") or "")
    if query_run:
        st.session_state["run_id"] = query_run
    runs = list_runs()
    run_id = str(st.session_state.get("run_id") or (runs[0]["run_id"] if runs else ""))
    st.session_state["run_id"] = run_id
    return run_id


def select_run(run_id: str) -> None:
    st.session_state["run_id"] = run_id
    st.query_params["run"] = run_id
    st.rerun()


def run_label(run: dict[str, Any]) -> str:
    """Readable picker label: status mark + video title + last-touched date."""
    status = run.get("status")
    mark = "✓" if status == "completed" else "…" if status in {"running", "starting"} else "!"
    title = str(run.get("title") or "").strip() or str(run.get("run_id") or "")
    if len(title) > 32:
        title = title[:31] + "…"
    modified = run.get("modified")
    stamp = ""
    if isinstance(modified, (int, float)) and modified > 0:
        try:
            stamp = datetime.fromtimestamp(float(modified)).strftime("%m-%d %H:%M")
        except (OverflowError, OSError, ValueError):
            stamp = ""
    return f"{mark} {title}" + (f" · {stamp}" if stamp else "")
