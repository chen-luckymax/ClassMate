"""P0-5 tests for the ASR worker keepalive loop and short-job polling backoff.

No Qt, no real worker, no microphone: the health probe / ensure / warmup
functions are injected, and the assertions cover the keepalive decision rules
(healthy untouched, missing or unloaded re-warmed, stop joins the thread) plus
the fast-first polling ladder and the preview default.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from classmate import asr_worker
from classmate.config import Settings
from classmate.voice_keepalive import VoiceKeepAlive


def _settings(tmp_path: Path, *, enabled: bool = True) -> SimpleNamespace:
    return SimpleNamespace(
        data_dir=tmp_path / "data",
        asr_worker_enabled=enabled,
    )


def _make_keepalive(
    settings,
    *,
    health=None,
    ensure=None,
    warmup=None,
    events: list[dict] | None = None,
    interval_s: float = 30.0,
) -> VoiceKeepAlive:
    sink = events.append if events is not None else None
    return VoiceKeepAlive(
        settings,
        interval_s=interval_s,
        health_checker=health or (lambda _s: {"ok": True, "loaded": True}),
        ensure_worker=ensure or (lambda _s: "http://127.0.0.1:8766"),
        warmup_fn=warmup or (lambda _s, _m: (True, "")),
        on_event=sink,
        stop_timeout_s=1.0,
    )


def test_healthy_worker_is_left_alone(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    ensure_calls: list[int] = []
    warmup_calls: list[int] = []
    keepalive = _make_keepalive(
        settings,
        ensure=lambda _s: ensure_calls.append(1) or "http://x",
        warmup=lambda _s, _m: warmup_calls.append(1) or (True, ""),
    )

    snap = keepalive.check_once()

    assert snap["status"] == "healthy"
    assert ensure_calls == []
    assert warmup_calls == []
    assert snap["reheats"] == 0


def test_missing_worker_is_reheated(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    ensure_calls: list[int] = []
    warmup_calls: list[int] = []
    keepalive = _make_keepalive(
        settings,
        health=lambda _s: None,
        ensure=lambda _s: ensure_calls.append(1) or "http://127.0.0.1:8766",
        warmup=lambda _s, _m: warmup_calls.append(1) or (True, ""),
    )

    snap = keepalive.check_once()

    assert snap["status"] == "healthy"
    assert ensure_calls == [1]
    assert warmup_calls == [1]
    assert snap["reheats"] == 1


def test_loaded_false_triggers_warmup(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    warmup_calls: list[int] = []
    keepalive = _make_keepalive(
        settings,
        health=lambda _s: {"ok": True, "loaded": False},
        warmup=lambda _s, _m: warmup_calls.append(1) or (True, ""),
    )

    snap = keepalive.check_once()

    assert snap["status"] == "healthy"
    assert warmup_calls == [1]


def test_failed_repair_is_recorded(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    keepalive = _make_keepalive(
        settings,
        health=lambda _s: None,
        warmup=lambda _s, _m: (False, "模型加载失败"),
    )

    snap = keepalive.check_once()

    assert snap["status"] == "failed"
    assert "模型加载失败" in snap["last_reason"]
    assert snap["reheats"] == 0


def test_ensure_failure_marks_failed(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    keepalive = _make_keepalive(
        settings,
        health=lambda _s: None,
        ensure=lambda _s: "",
        warmup=lambda _s, _m: (True, ""),
    )

    snap = keepalive.check_once()

    assert snap["status"] == "failed"


def test_disabled_worker_is_idle(tmp_path: Path) -> None:
    settings = _settings(tmp_path, enabled=False)
    ensure_calls: list[int] = []
    keepalive = _make_keepalive(
        settings,
        health=lambda _s: None,
        ensure=lambda _s: ensure_calls.append(1) or "",
    )

    snap = keepalive.check_once()

    assert snap["status"] == "idle"
    assert ensure_calls == []


def test_stop_joins_thread_and_start_is_idempotent(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    keepalive = _make_keepalive(settings, interval_s=30.0)

    keepalive.start()
    keepalive.start()  # second start must not spawn a second thread
    time.sleep(0.05)
    keepalive.stop()

    assert keepalive._thread is None


def test_ensure_alive_repairs_in_background(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    entered = threading.Event()

    def slow_warmup(_s, _m):
        entered.set()
        time.sleep(0.05)
        return True, ""

    keepalive = _make_keepalive(
        settings,
        health=lambda _s: None,
        warmup=slow_warmup,
    )
    keepalive.ensure_alive()
    assert entered.wait(timeout=1.0)

    deadline = time.time() + 1.0
    while time.time() < deadline:
        if keepalive.snapshot()["status"] == "healthy":
            break
        time.sleep(0.02)
    assert keepalive.snapshot()["status"] == "healthy"
    keepalive.stop()


def test_events_are_emitted_on_state_change(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    events: list[dict] = []
    keepalive = _make_keepalive(
        settings,
        health=lambda _s: None,
        events=events,
    )

    keepalive.check_once()

    assert events, "keepalive should emit a snapshot to the controller sink"
    assert events[-1]["status"] == "healthy"


# -- polling backoff ---------------------------------------------------------


def test_poll_ladder_is_fast_first_then_slowing() -> None:
    assert asr_worker._poll_delay(asr_worker.SHORT_POLL_LADDER, 0) == 0.03
    assert asr_worker._poll_delay(asr_worker.SHORT_POLL_LADDER, 1) == 0.05
    assert asr_worker._poll_delay(asr_worker.SHORT_POLL_LADDER, 2) == 0.10
    # Beyond the ladder the last (slowest) entry repeats.
    assert asr_worker._poll_delay(asr_worker.SHORT_POLL_LADDER, 9) == 0.20
    assert asr_worker._poll_delay(asr_worker.LONG_POLL_LADDER, 0) == 0.10


def test_short_transcribe_uses_fast_first_poll(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    monkeypatch.setattr(asr_worker, "ensure_worker", lambda _s: "http://127.0.0.1:8766")

    sleeps: list[float] = []

    def fake_sleep(seconds: float) -> None:
        sleeps.append(float(seconds))

    monkeypatch.setattr(asr_worker.time, "sleep", fake_sleep)

    calls = {"get": 0}

    def fake_request(_settings, _method, path, payload=None, *, timeout=5.0):
        if path.startswith("/jobs/"):
            calls["get"] += 1
            # First poll still queued, then done on the second poll.
            if calls["get"] == 1:
                return {"status": "queued", "text": ""}
            return {"status": "done", "text": "你好", "seconds": 0.4, "queued_s": 0.02}
        return {"job_id": "j1"}

    monkeypatch.setattr(asr_worker, "_json_request", fake_request)

    text = asr_worker.transcribe_short_via_worker(
        [0.1] * 1600, settings, sample_rate=16000
    )

    assert text == "你好"
    # First poll wakes the worker fastest; the ladder backs off after that.
    assert sleeps[0] == 0.03


def test_short_transcribe_cancel_and_error_semantics(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    monkeypatch.setattr(asr_worker, "ensure_worker", lambda _s: "http://127.0.0.1:8766")
    monkeypatch.setattr(asr_worker.time, "sleep", lambda _s: None)

    state = {"job": "cancelled"}

    def fake_request(_settings, _method, path, payload=None, *, timeout=5.0):
        if path.startswith("/jobs/"):
            return {"status": state["job"], "text": ""}
        return {"job_id": "j1"}

    monkeypatch.setattr(asr_worker, "_json_request", fake_request)

    assert asr_worker.transcribe_short_via_worker([0.1] * 1600, settings) == ""
    state["job"] = "error"
    assert asr_worker.transcribe_short_via_worker([0.1] * 1600, settings) is None


# -- configuration default ---------------------------------------------------


def test_voice_preview_defaults_off(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    assert settings.voice_preview_enabled is False
