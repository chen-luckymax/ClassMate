"""P3: background voice-model pre-warm state machine, controller wiring and card UI.

Runs offscreen with a short fake loader so tests stay fast and offline. The
real cold-load baseline lives in ``artifacts/self-check/latest/asr-worker-real.json``.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from classmate import desktop_voice, voice_input
from classmate.config import Settings
from classmate.pet_card import AskCard
from classmate.pet_controller import PetController
from classmate.voice_warmup import WarmupTracker, card_view, project_progress, run_load


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication(["pytest-voice-prewarm"])
    yield app


def _make_run(settings: Settings, run_id: str = "demo") -> None:
    (settings.data_dir / "models").mkdir(parents=True, exist_ok=True)
    folder = settings.data_dir / "videos" / run_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "timeline.json").write_text(
        json.dumps({"title": "Go 结构体", "source_url": ""}, ensure_ascii=False),
        encoding="utf-8",
    )
    (folder / "run.json").write_text(json.dumps({"status": "done"}), encoding="utf-8")
    (folder / "note.md").write_text("# 笔记\n结构体是自定义类型。\n", encoding="utf-8")


def _controller(tmp_path: Path) -> PetController:
    settings = Settings(data_dir=tmp_path / "data")
    _make_run(settings)
    controller = PetController(settings, hotkey_spec="")
    controller.select_manual(
        {"run_id": "demo", "title": "Go 结构体", "work_dir": str(settings.data_dir / "videos" / "demo")}
    )
    return controller


class _FakeAudio:
    size = 1234


class _FakeRecorder:
    instances: list["_FakeRecorder"] = []

    def __init__(self) -> None:
        self.started = False
        self.stopped = False
        self.error = ""
        _FakeRecorder.instances.append(self)

    def start(self) -> None:
        self.started = True

    def busy(self) -> bool:
        return False

    def stop(self):
        self.stopped = True
        return _FakeAudio(), ""


def _wait(predicate, qapp, timeout: float = 2.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        qapp.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    qapp.processEvents()
    return predicate()


# -- pure state machine ----------------------------------------------------- #


def test_project_progress_is_monotonic_and_capped():
    samples = [project_progress(el) for el in (0.0, 1.0, 3.0, 6.0, 10.0, 15.0, 30.0)]
    assert samples == sorted(samples)
    assert samples[0] == 0
    assert all(p <= 95 for p in samples)
    # A still-warming long load must not claim finished before the real load.
    assert project_progress(30.0) == 95
    assert project_progress(10.0) == 95


def test_tracker_ready_reaches_100_with_recorded_elapsed():
    tracker = WarmupTracker()
    assert tracker.begin(has_model=True) is True
    warming = tracker.tick(now=0.0)
    assert warming["status"] == "warming"
    assert warming["progress"] <= 95
    ready = tracker.mark_ready(now=0.25)
    assert ready["status"] == "ready"
    assert ready["progress"] == 100
    assert ready["ready"] is True
    assert ready["elapsed_s"] >= 0.0


def test_skipped_when_no_model_cache():
    tracker = WarmupTracker()
    assert tracker.begin(has_model=False) is False
    snapshot = tracker.snapshot()
    assert snapshot["status"] == "skipped"
    assert snapshot["progress"] == 0
    assert snapshot["ready"] is False
    assert "模型" in snapshot["message"]


def test_failed_records_short_reason_and_allows_retry():
    tracker = WarmupTracker()
    tracker.begin(has_model=True)
    failed = tracker.mark_failed(RuntimeError("boom token=abcdef secret=zzz"))
    assert failed["status"] == "failed"
    assert failed["progress"] == 0
    assert failed["ready"] is False
    assert "boom" in failed["message"]
    assert "abcdef" not in failed["message"]
    # Retry after failure must be allowed (not stuck in failed).
    assert tracker.begin(has_model=True) is True
    assert tracker.snapshot()["status"] == "warming"


def test_run_load_wraps_exceptions_into_short_reason():
    ok, reason = run_load(lambda: True)
    assert ok is True and reason == ""

    def _boom():
        raise ValueError("nope")

    ok, reason = run_load(_boom)
    assert ok is False
    assert "ValueError" in reason and "nope" in reason


# -- controller wiring ------------------------------------------------------ #


def test_prewarm_does_not_spawn_a_second_thread(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path)
    calls: list[int] = []

    def fake_warm(_settings) -> bool:
        calls.append(1)
        time.sleep(0.12)
        return True

    monkeypatch.setattr(voice_input, "warm_model", fake_warm)
    controller.prewarm_voice()
    controller.prewarm_voice()  # must be a no-op while warming/ready
    assert _wait(lambda: controller.voice_warmup()["status"] == "ready", qapp)
    assert len(calls) == 1
    assert controller.voice_warmup()["progress"] == 100


def test_warming_toggle_voice_starts_recording_without_second_warm(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path)
    warm_calls: list[int] = []
    monkeypatch.setattr(voice_input, "warm_model", lambda _s: (warm_calls.append(1), time.sleep(0.1), True)[1])
    monkeypatch.setattr(desktop_voice, "MicRecorder", _FakeRecorder)
    monkeypatch.setattr(desktop_voice, "transcribe_recording", lambda audio, settings: "测试语音")

    controller.prewarm_voice()
    controller.toggle_voice()  # first press while still warming
    qapp.processEvents()
    assert controller.recording is True
    assert _FakeRecorder.instances[-1].started is True
    assert len(warm_calls) == 1, "warming must not start a second warm thread on first press"
    assert "准备" in controller.status or "先录着" in controller.status

    controller.toggle_voice()  # stop; decode through the patched transcribe path
    assert _wait(lambda: not controller.voice_busy, qapp, timeout=2.0)


def test_failed_warmup_retries_on_next_voice_press(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path)
    warm_calls: list[int] = []
    monkeypatch.setattr(voice_input, "warm_model", lambda _s: (warm_calls.append(1), time.sleep(0.1), True)[1])
    monkeypatch.setattr(desktop_voice, "MicRecorder", _FakeRecorder)
    monkeypatch.setattr(desktop_voice, "transcribe_recording", lambda audio, settings: "测试语音")

    controller.warmup.mark_failed(RuntimeError("模型目录打不开"))
    assert controller.voice_warmup()["status"] == "failed"
    controller.toggle_voice()  # pressing voice again retries the warm-up
    qapp.processEvents()
    assert controller.recording is True
    assert len(warm_calls) == 1
    assert controller.voice_warmup()["status"] in {"warming", "ready"}
    controller.toggle_voice()
    assert _wait(lambda: not controller.voice_busy, qapp, timeout=2.0)


def test_fake_warm_transitions_warming_to_ready(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path)
    monkeypatch.setattr(voice_input, "warm_model", lambda _s: (time.sleep(0.12), True)[1])
    controller.prewarm_voice()
    warming = controller.voice_warmup()
    assert warming["status"] == "warming"
    assert _wait(lambda: controller.voice_warmup()["status"] == "ready", qapp, timeout=2.0)
    ready = controller.voice_warmup()
    assert ready["progress"] == 100
    assert ready["ready"] is True
    assert ready["elapsed_s"] >= 0.0


def test_controller_payload_carries_voice_warmup(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path)
    monkeypatch.setattr(voice_input, "warm_model", lambda _s: True)
    controller.prewarm_voice()
    assert _wait(lambda: controller.voice_warmup()["status"] == "ready", qapp)
    payload = controller.context_payload()
    assert "voice_warmup" in payload
    warm = payload["voice_warmup"]
    assert warm["status"] == "ready"
    assert warm["progress"] == 100
    assert "elapsed_s" in warm and "ready" in warm

    controller._write_state()
    state_path = controller.settings.data_dir / "desktop_state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    assert "voice_warmup" in state
    assert state["voice_warmup"]["status"] == "ready"


# -- card UI ----------------------------------------------------------------- #


def test_card_view_covers_warming_ready_failed_recording():
    warming = card_view(recording=False, voice_busy=False, busy=False, state="idle",
                        warmup={"status": "warming", "progress": 35, "message": "语音模型准备中 35%"})
    assert warming["text"] == "35%"
    assert "35%" in warming["tip"]
    assert "35%" in warming["status"]
    assert warming["idle"] is True

    busy_view = card_view(recording=False, voice_busy=False, busy=True, state="think", warmup=warming)
    assert busy_view["idle"] is False

    failed = card_view(recording=False, voice_busy=False, busy=False, state="idle",
                        warmup={"status": "failed", "progress": 0, "message": "模型文件缺失"})
    assert failed["text"] == "语音"
    assert "模型文件缺失" in failed["tip"]
    assert "模型文件缺失" in failed["status"]

    ready = card_view(recording=False, voice_busy=False, busy=False, state="idle",
                      warmup={"status": "ready", "progress": 100, "message": "语音已就绪"})
    assert ready["tip"] == "语音已就绪"
    assert ready["status"] == ""

    recording = card_view(recording=True, voice_busy=False, busy=False, state="listen", warmup=None)
    assert recording["text"] == "停止"
    assert recording["status"] == ""


def test_card_shows_warming_progress_and_respects_active_state(qapp, tmp_path):
    controller = _controller(tmp_path)
    card = AskCard(controller)

    controller.warmup.begin(has_model=True, now=0.0)
    controller.warmup.tick(now=3.0)
    card.apply_voice_state()
    assert card.voice_btn.text().endswith("%")
    assert "%" in card.voice_btn.toolTip()
    assert "准备" in card.status_label.text()

    # While an answer is showing, warm-up progress must not overwrite the line.
    controller.busy = True
    card.apply_voice_state()
    controller.busy = False

    controller.warmup.mark_ready()
    card.apply_voice_state()
    assert card.voice_btn.toolTip() == "语音已就绪"

    controller.warmup.mark_failed(RuntimeError("模型目录打不开"))
    card.apply_voice_state()
    assert "模型目录打不开" in card.voice_btn.toolTip()
    assert "模型" in card.status_label.text()


def test_card_default_state_keeps_existing_copy(qapp, tmp_path):
    controller = _controller(tmp_path)
    card = AskCard(controller)
    card.apply_voice_state()
    assert card.voice_btn.text() == "语音"
    assert card.voice_btn.isEnabled() is True
