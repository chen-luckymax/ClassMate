"""Observable state machine for pre-warming the local voice model.

This module stays free of Qt so the progress rules are easy to unit-test and can
be read by both the controller and the card. The controller owns the thread,
the timer and the signals; the tracker only records the state and projects a
progress figure from elapsed time.

States:
* ``idle`` — nothing has been requested yet.
* ``warming`` — a background thread is loading the model; progress is capped at
  95% until the real load finishes, so the UI never pretends to be ready early.
* ``ready`` — the model loaded successfully; progress is 100%.
* ``failed`` — the load failed; a short readable reason is recorded (no secret
  material or long stack trace).
* ``skipped`` — there is no local model cache; warm-up is not attempted and no
  fake progress is shown.
"""

from __future__ import annotations

import re
import threading
import time
from typing import Any

_SENSITIVE_KEYS = {"token", "authorization", "bearer", "api_key", "apikey", "secret", "password"}
_SECRET_VALUE_RE = re.compile(r"(?i)\b([A-Za-z_]+)\s*=\s*[^\s,;]+")

# Observed cold-load baseline for the local faster-whisper model (see
# ``artifacts/self-check/latest/asr-worker-real.json``): roughly 10.5 s. The
# projection uses this as an estimate only; a still-warming load never crosses
# 95% on reputation.
EXPECTED_SECONDS = 10.0
MAX_WARM_PROGRESS = 95

STATUSES = ("idle", "warming", "ready", "failed", "skipped")


def project_progress(elapsed_s: float, expected_s: float = EXPECTED_SECONDS) -> int:
    """Project a 0–95 progress from elapsed seconds; monotonic and capped.

    The cap keeps the UI honest: until the model really reports loaded, the
    progress must not claim 100% or finish early on a long disk load.
    """
    elapsed = max(0.0, float(elapsed_s or 0.0))
    expected = max(0.1, float(expected_s))
    raw = round(elapsed / expected * 100.0)
    return max(0, min(MAX_WARM_PROGRESS, raw))


def _redact_secrets(message: str) -> str:
    """Replace sensitive ``key=value`` pairs with ``key=***``; keep the rest."""

    def _sub(match: re.Match[str]) -> str:
        key = match.group(1).lower()
        return f"{match.group(1)}=***" if key in _SENSITIVE_KEYS else match.group(0)

    return _SECRET_VALUE_RE.sub(_sub, message)


def _short_reason(exc: BaseException | str | None) -> str:
    """Compact a failure into a readable short reason without leaking secrets.

    Keeps the exception type and a trimmed message; credential values are
    redacted and oversized stack dumps are truncated.
    """
    if exc is None:
        return "语音模型加载失败"
    if isinstance(exc, str):
        message = exc.strip()
    else:
        message = str(getattr(exc, "args", None) and exc.args[0] or exc).strip()
        message = f"{type(exc).__name__}: {message}"
    message = _redact_secrets(message)
    if len(message) > 120:
        message = message[:117] + "…"
    return message or "语音模型加载失败"


class WarmupTracker:
    """Thread-safe holder for the warm-up state and progress projection."""

    def __init__(self, *, expected_seconds: float = EXPECTED_SECONDS) -> None:
        self._lock = threading.RLock()
        self.expected_seconds = float(expected_seconds)
        self.status = "idle"
        self.progress = 0
        self.message = ""
        self.elapsed_s = 0.0
        self.ready = False
        self.last_error = ""
        self._started_at: float | None = None

    def begin(self, *, has_model: bool, now: float | None = None) -> bool:
        """Enter ``warming``; return False when nothing was started.

        A second call while ``warming`` or ``ready`` does not spawn another
        thread. ``failed`` / ``skipped`` / ``idle`` may be retried. ``now``
        injects a deterministic start instant for tests; production passes None.
        """
        with self._lock:
            if self.status in {"warming", "ready"}:
                return False
            if not has_model:
                self.status = "skipped"
                self.progress = 0
                self.message = "无本地模型缓存，跳过预热"
                self.ready = False
                self.elapsed_s = 0.0
                return False
            self.status = "warming"
            self.progress = 0
            self.message = "语音模型准备中"
            self.ready = False
            self.last_error = ""
            self.elapsed_s = 0.0
            self._started_at = time.monotonic() if now is None else float(now)
            return True

    def tick(self, *, now: float | None = None) -> dict[str, Any]:
        """Refresh elapsed/projection while warming; no-op in terminal states."""
        with self._lock:
            if self.status != "warming" or self._started_at is None:
                return self.snapshot()
            moment = time.monotonic() if now is None else float(now)
            self.elapsed_s = round(max(0.0, moment - self._started_at), 3)
            self.progress = project_progress(self.elapsed_s, self.expected_seconds)
            self.message = f"语音模型准备中 {self.progress}%"
            return self.snapshot()

    def mark_ready(self, *, now: float | None = None) -> dict[str, Any]:
        """Record a successful load; progress jumps to 100%."""
        with self._lock:
            moment = time.monotonic() if now is None else float(now)
            if self._started_at is not None:
                self.elapsed_s = round(max(0.0, moment - self._started_at), 3)
            self.status = "ready"
            self.progress = 100
            self.message = "语音已就绪"
            self.ready = True
            return self.snapshot()

    def mark_failed(self, reason: BaseException | str | None) -> dict[str, Any]:
        """Record a readable failure; keep retries allowed."""
        with self._lock:
            self.status = "failed"
            self.progress = 0
            self.ready = False
            self.last_error = _short_reason(reason)
            self.message = self.last_error
            return self.snapshot()

    def snapshot(self) -> dict[str, Any]:
        """Read-only snapshot for the controller payload and UI."""
        with self._lock:
            return {
                "status": self.status,
                "progress": int(self.progress),
                "message": str(self.message or ""),
                "elapsed_s": round(float(self.elapsed_s), 3),
                "ready": bool(self.ready),
            }


def run_load(load: Any) -> tuple[bool, str]:
    """Run the model loader on the caller's thread; return ``(ok, short reason)``.

    Keeps the exception -> readable-reason conversion out of the controller so
    the worker body stays a one-liner.
    """
    try:
        return bool(load()), ""
    except Exception as exc:
        return False, _short_reason(exc)


def card_view(
    *,
    recording: bool,
    voice_busy: bool,
    busy: bool,
    state: str = "",
    warmup: dict[str, Any] | None,
) -> dict[str, Any]:
    """Pure decision for the voice button label, tooltip and status line.

    Returns ``{text, tip, status, idle}``. ``status`` is an override the card
    may show only while idle; when recording / decoding / answering / showing
    an error, the card keeps its existing partial text or controller status and
    must not be overwritten by warm-up progress.
    """
    warmup = warmup or {}
    status = str(warmup.get("status") or "idle")
    progress = int(warmup.get("progress") or 0)
    reason = str(warmup.get("message") or "语音模型没准备好")
    idle = not (recording or voice_busy or busy or state == "error")

    if recording:
        return {
            "text": "停止",
            "tip": "说完停顿 1 秒会自动发送；也可以再点一次立即发送",
            "status": "",
            "idle": idle,
        }
    if voice_busy:
        return {
            "text": "识别中…",
            "tip": "小页正在转文字",
            "status": "",
            "idle": idle,
        }
    if status == "warming":
        return {
            "text": f"{progress}%",
            "tip": f"语音模型准备中 {progress}%，预计约 10 秒；可以先打字",
            "status": f"语音模型准备中 {progress}%…",
            "idle": idle,
        }
    if status == "failed":
        return {
            "text": "语音",
            "tip": f"语音模型没准备好：{reason}",
            "status": f"语音模型：{reason}",
            "idle": idle,
        }
    if status == "ready":
        return {
            "text": "语音",
            "tip": "语音已就绪",
            "status": "",
            "idle": idle,
        }
    return {
        "text": "语音",
        "tip": "点一下开始说话，说完停顿 1 秒会自动发送",
        "status": "",
        "idle": idle,
    }
