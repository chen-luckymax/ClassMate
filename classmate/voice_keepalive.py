"""Keep the persistent ASR worker alive for the desktop pet.

The worker idles out after 30 minutes, but the desktop warm-up tracker used to
stay ``ready`` anyway. The next voice question then paid a full cold start
(observed ~17s vs ~0.67s warm). This module runs a background thread that
periodically pings ``/health`` and re-warms a missing or unloaded worker.

The module stays Qt-free on purpose: probes and repairs run on a daemon
thread, and state changes are handed back through ``on_event``. The controller
routes that callback onto the UI thread via a queued signal, so no Qt object is
touched from a worker thread.

Dependencies are injectable so the decision logic can be unit-tested with
fakes: ``health_checker`` reads ``/health``, ``ensure_worker`` spawns the child
process, ``warmup_fn`` loads the model and returns ``(ok, reason)``.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Optional

# Keepalive cadence: 60–120s per the P0-5 acceptance. The first probe runs
# right after start, then we wait one interval between ticks.
DEFAULT_INTERVAL_S = 90.0
# Stop() joins the background thread with this timeout; a daemon thread still
# dies with the process, this only avoids hanging app shutdown.
DEFAULT_STOP_TIMEOUT_S = 3.0

HealthChecker = Callable[[Any], "dict[str, Any] | None"]
EnsureWorker = Callable[[Any], str]
WarmupFn = Callable[[Any, str], "tuple[bool, str]"]
EventSink = Callable[[dict[str, Any]], None]


def _default_health(settings: Any) -> Optional[dict[str, Any]]:
    from . import asr_worker

    return asr_worker.health(settings)


def _default_ensure_worker(settings: Any) -> str:
    from . import asr_worker

    return asr_worker.ensure_worker(settings)


def _default_warmup(settings: Any, _model: str = "") -> "tuple[bool, str]":
    from .voice_input import warm_model

    try:
        return bool(warm_model(settings)), ""
    except Exception as exc:  # never raise out of the keepalive tick
        return False, f"{type(exc).__name__}: {exc}"


class VoiceKeepAlive:
    """Background probe/repair loop for the ASR worker.

    States in ``snapshot()``:

    * ``idle`` — not probed yet (or worker disabled);
    * ``healthy`` — worker answers and its model is loaded;
    * ``missing`` — worker process did not answer this tick;
    * ``warming`` — repair in progress after a missing/unloaded worker;
    * ``failed`` — repair ran but the model did not load.
    """

    def __init__(
        self,
        settings: Any,
        *,
        interval_s: float = DEFAULT_INTERVAL_S,
        stop_timeout_s: float = DEFAULT_STOP_TIMEOUT_S,
        health_checker: Optional[HealthChecker] = None,
        ensure_worker: Optional[EnsureWorker] = None,
        warmup_fn: Optional[WarmupFn] = None,
        on_event: Optional[EventSink] = None,
    ) -> None:
        self.settings = settings
        self.interval_s = max(15.0, float(interval_s))
        self.stop_timeout_s = max(0.1, float(stop_timeout_s))
        self._health = health_checker or _default_health
        self._ensure = ensure_worker or _default_ensure_worker
        self._warmup = warmup_fn or _default_warmup
        self._on_event = on_event
        self._lock = threading.RLock()
        # Serializes probes/repairs: the periodic loop and recording-start
        # ensure_alive() thread must not warm or spawn the worker at once.
        self._check_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._ensure_inflight = False
        self.status = "idle"
        self.last_checked: Optional[float] = None
        self.last_reason = ""
        # How many times this keepalive instance had to re-warm a worker.
        self.reheats = 0

    # -- public API -------------------------------------------------------

    def start(self) -> None:
        """Start the probe thread; idempotent."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="classmate-voice-keepalive", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        """Signal the loop to exit and join with the configured timeout."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=self.stop_timeout_s)
        self._thread = None

    def ensure_alive(self) -> None:
        """Recording-start path: probe/repair on a background thread, non-blocking.

        The recording may already be underway when the worker is still missing;
        the repair runs in parallel and the final transcription falls back or
        waits for the worker to come up.
        """
        if self._stop.is_set():
            return
        with self._lock:
            if self._ensure_inflight:
                return
            self._ensure_inflight = True

        def _run_once() -> None:
            try:
                self._check_guarded()
            finally:
                with self._lock:
                    self._ensure_inflight = False

        threading.Thread(
            target=_run_once,
            name="classmate-voice-keepalive-check",
            daemon=True,
        ).start()

    def check_once(self) -> dict[str, Any]:
        """Run one synchronous probe + repair cycle; returns the snapshot."""
        with self._check_lock:
            return self._check_once_locked()

    def _check_once_locked(self) -> dict[str, Any]:
        if not getattr(self.settings, "asr_worker_enabled", True):
            self._set_status("idle", reason="asr worker disabled")
            return self.snapshot()

        health = self._safe_health()
        if health is None:
            self._set_status("missing", reason="worker 未响应，尝试拉起")
            base = self._safe_ensure()
            if not base:
                self._set_status("failed", reason="语音 worker 未能启动")
                return self.snapshot()
            health = self._safe_health()

        loaded = bool(health and health.get("loaded"))
        if loaded:
            self._set_status("healthy", reason="语音已就绪")
            return self.snapshot()

        self._set_status("warming", reason="worker 模型未加载，重新预热")
        ok, reason = self._safe_warmup()
        if ok:
            with self._lock:
                self.reheats += 1
            self._set_status("healthy", reason="语音已就绪")
        else:
            self._set_status("failed", reason=reason or "语音模型没准备好")
        return self.snapshot()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "status": self.status,
                "last_checked": self.last_checked,
                "last_reason": self.last_reason,
                "reheats": int(self.reheats),
            }

    # -- internals --------------------------------------------------------

    def _run(self) -> None:
        while not self._stop.is_set():
            self._check_guarded()
            self._stop.wait(self.interval_s)

    def _check_guarded(self) -> None:
        try:
            self.check_once()
        except Exception:
            # A keepalive tick must never kill the app thread; record the
            # failure as a failed repair so the UI can surface it.
            self._set_status("failed", reason="保活检查异常")

    def _safe_health(self) -> Optional[dict[str, Any]]:
        try:
            return self._health(self.settings)
        except Exception:
            return None

    def _safe_ensure(self) -> str:
        try:
            return self._ensure(self.settings)
        except Exception:
            return ""

    def _safe_warmup(self) -> "tuple[bool, str]":
        try:
            return self._warmup(self.settings, "")
        except Exception as exc:
            return False, f"{type(exc).__name__}: {exc}"

    def _set_status(self, status: str, *, reason: str) -> None:
        with self._lock:
            self.status = status
            self.last_reason = reason
            self.last_checked = time.monotonic()
        if self._on_event is not None:
            try:
                self._on_event(self.snapshot())
            except Exception:
                # The sink is controller-side marshaling; never let it break the
                # probe loop.
                pass
