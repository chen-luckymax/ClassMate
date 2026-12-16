"""HTTP client for the stable ClassMate API.

A future frontend should depend on this file, not on ``ui/app.py`` or on
``Orchestrator``. The client has no Streamlit import and no filesystem knowledge
beyond the local token file.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from .config import Settings
from .http_utils import make_client as _make_client


def token_path(settings: Settings) -> Path:
    return Path(settings.data_dir) / "api.token"


def _load_token(settings: Settings) -> str:
    import os

    explicit = os.environ.get("CLASSMATE_API_TOKEN", "").strip()
    if explicit:
        return explicit
    path = token_path(settings)
    try:
        value = path.read_text(encoding="utf-8").strip()
    except OSError:
        value = ""
    if not value:
        raise RuntimeError("本地 API 还没有启动：缺少 data/api.token")
    return value


class ClassMateClient:
    def __init__(self, base_url: str, token: str, *, timeout: float = 30.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self._client = _make_client(local=True, timeout=timeout)

    @classmethod
    def from_settings(cls, settings: Settings, *, timeout: float = 30.0) -> "ClassMateClient":
        base = f"http://{settings.api_host}:{settings.api_port}"
        return cls(base, _load_token(settings), timeout=timeout)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "ClassMateClient":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def _headers(self) -> dict[str, str]:
        return {"X-ClassMate-Token": self.token}

    def _get(self, path: str, *, timeout: float | None = None) -> dict[str, Any]:
        response = self._client.get(self.base_url + path, headers=self._headers(), timeout=timeout)
        response.raise_for_status()
        data = response.json()
        return data if isinstance(data, dict) else {}

    def _post(self, path: str, payload: dict[str, Any] | None = None, *, timeout: float | None = None) -> dict[str, Any]:
        response = self._client.post(self.base_url + path, headers=self._headers(), json=payload or {}, timeout=timeout)
        response.raise_for_status()
        data = response.json()
        return data if isinstance(data, dict) else {}

    def health(self) -> dict[str, Any]:
        return self._get("/health", timeout=3.0)

    def list_runs(self) -> list[dict[str, Any]]:
        data = self._get("/runs")
        runs = data.get("runs")
        return runs if isinstance(runs, list) else []

    def start_run(
        self,
        source: str,
        *,
        subtitle: str | None = None,
        cookies: str | None = None,
        cookies_from_browser: str | None = None,
        run_id: str | None = None,
        background: bool = True,
    ) -> dict[str, Any]:
        payload = {
            "source": source,
            "subtitle": subtitle,
            "cookies": cookies,
            "cookies_from_browser": cookies_from_browser,
            "run_id": run_id,
            "background": background,
        }
        return self._post("/runs", payload, timeout=60.0)

    def start_quick(self, source: str, *, start: str = "00:00", minutes: int = 3, background: bool = True) -> dict[str, Any]:
        return self._post(
            "/runs",
            {"source": source, "quick": {"start": start, "minutes": int(minutes)}, "background": background},
            timeout=60.0,
        )

    def get_status(self, run_id: str) -> dict[str, Any]:
        return self._get(f"/runs/{run_id}")

    def get_note(self, run_id: str) -> dict[str, Any]:
        return self._get(f"/runs/{run_id}/note", timeout=30.0)

    def get_timeline(self, run_id: str) -> dict[str, Any]:
        return self._get(f"/runs/{run_id}/timeline")

    def explain_segment(self, run_id: str, t: float, *, question: str = "", video_title: str = "") -> dict[str, Any]:
        return self._post(
            f"/runs/{run_id}/explain",
            {"t": float(t), "question": question, "video_title": video_title},
            timeout=180.0,
        )

    def get_playhead(self, run_id: str) -> dict[str, Any]:
        return self._get(f"/runs/{run_id}/playhead", timeout=5.0)

    def set_playhead(self, run_id: str, t: float, *, source: str = "player", playing: bool = False) -> dict[str, Any]:
        return self._post(
            f"/runs/{run_id}/playhead",
            {"t": float(t), "source": source, "playing": bool(playing)},
            timeout=5.0,
        )

    def cancel(self, run_id: str) -> dict[str, Any]:
        return self._post(f"/runs/{run_id}/cancel", timeout=10.0)

    def submit_exercise(
        self,
        *,
        code: str,
        question: str = "",
        language: str = "go",
        run_id: str = "",
        use_llm: bool = True,
    ) -> dict[str, Any]:
        return self._post(
            "/practice/submit",
            {
                "code": code,
                "question": question,
                "language": language,
                "run_id": run_id,
                "use_llm": use_llm,
            },
            timeout=180.0,
        )

    def exercise_history(self, exercise_key: str) -> list[dict[str, Any]]:
        data = self._get(
            f"/practice/history?exercise_key={quote(exercise_key, safe='')}", timeout=10.0
        )
        rows = data.get("submissions")
        return rows if isinstance(rows, list) else []

