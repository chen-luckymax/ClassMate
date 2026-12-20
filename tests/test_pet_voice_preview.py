"""Offscreen tests for the recording preview (partial text while listening).

No real microphone, no real ASR model: the recorder is a fake, and the preview
transcription is injected. Timers are shrunk via controller instance attributes
so tests do not depend on wall-clock sleeps.
"""

from __future__ import annotations

import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from classmate import desktop_voice, pet_voice_mixin, voice_input
from classmate.config import Settings
from classmate.pet_app import PetApp


def _make_run(settings: Settings, run_id: str = "demo") -> None:
    folder = settings.data_dir / "videos" / run_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "timeline.json").write_text(
        json.dumps({"title": "结构体", "duration": 600, "source_url": ""}, ensure_ascii=False),
        encoding="utf-8",
    )
    (folder / "run.json").write_text(
        json.dumps({"status": "done", "source": run_id}, ensure_ascii=False), encoding="utf-8"
    )
    (folder / "note.md").write_text("# 笔记\n结构体是自定义类型。\n", encoding="utf-8")


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication(["pytest-pet-preview"])
    yield app


@pytest.fixture
def settings(tmp_path):
    data = Settings(data_dir=tmp_path / "data")
    # Preview defaults off (P0-5); these cases exercise the preview path, so
    # enable it explicitly here.
    data.voice_preview_enabled = True
    _make_run(data)
    return data


@pytest.fixture
def pa(qapp, settings):
    app = PetApp(settings, hotkey_spec="", hidden=True)
    app.controller.refresh()
    yield app
    app.shutdown()
    qapp.processEvents()


class FakeRecorder:
    """Stand-in for MicRecorder: elapsed/speech already past the preview gate."""

    def __init__(self) -> None:
        self.error = ""
        self.started = False
        self.stopped = False
        self.elapsed = 2.0
        self.speech_started = True
        self._chunks = [np.full(1600, 0.1, dtype=np.float32)]

    def start(self) -> None:
        self.started = True

    def busy(self) -> bool:
        return False

    def should_auto_stop(self) -> bool:
        return False

    def snapshot(self) -> np.ndarray:
        return np.concatenate(self._chunks)

    def stop(self):
        self.stopped = True
        return np.concatenate(self._chunks), self.error


class FakeRecorderNoSnapshot:
    """Older fake without ``snapshot``: the controller must guard and not crash."""

    def __init__(self) -> None:
        self.error = ""
        self.started = False
        self.stopped = False
        self.elapsed = 2.0
        self.speech_started = True

    def start(self) -> None:
        self.started = True

    def busy(self) -> bool:
        return False

    def should_auto_stop(self) -> bool:
        return False

    def stop(self):
        self.stopped = True
        return np.zeros(1600, dtype=np.float32), self.error


def _start_recording(pa, monkeypatch, recorder_cls=FakeRecorder):
    monkeypatch.setattr(desktop_voice, "MicRecorder", recorder_cls)
    partials: list[str] = []
    pa.controller.voicePartial.connect(lambda text: partials.append(text))
    # Shrink the preview timer and drop the first-preview delay for the test.
    pa.controller._preview_timer.setInterval(20)
    monkeypatch.setattr(pet_voice_mixin, "_VOICE_PREVIEW_DELAY_S", 0.0)
    QTest.mouseClick(pa.card.voice_btn, Qt.LeftButton)
    QApplication.processEvents()
    assert pa.controller.recording is True
    return partials


def _wait(predicate, timeout_ms: int = 1000) -> bool:
    import time

    deadline = time.time() + timeout_ms / 1000.0
    while time.time() < deadline:
        QApplication.processEvents()
        if predicate():
            return True
        QTest.qWait(20)
    return bool(predicate())


def test_preview_emits_partial_while_recording(pa, monkeypatch):
    monkeypatch.setattr(voice_input, "transcribe_preview", lambda audio, settings: "预览文字")
    partials = _start_recording(pa, monkeypatch)

    assert _wait(lambda: bool(partials) and partials[-1] == "预览文字")
    assert pa.controller.voice_partial == "预览文字"
    assert "预览文字" in pa.card.status_label.text()
    # The final transcription path is untouched; no chat message from preview.
    assert pa.controller.current_chat() == []


def test_preview_stale_seq_result_is_dropped(pa, monkeypatch):
    monkeypatch.setattr(voice_input, "transcribe_preview", lambda audio, settings: "预览文字")
    partials = _start_recording(pa, monkeypatch)
    assert _wait(lambda: bool(partials) and partials[-1] == "预览文字")

    # Freeze timer refreshes and let any in-flight worker finish, then a worker
    # answering for an old sequence must be discarded without a new emit.
    pa.controller._preview_timer.stop()
    assert _wait(lambda: not pa.controller._preview_running)
    # Drain any already-queued partial from the worker that just finished before
    # taking the baseline; otherwise it can arrive on the next processEvents().
    QApplication.processEvents()
    before = len(partials)
    pa.controller._preview_worker(np.zeros(16000, dtype=np.float32), seq=999)
    QApplication.processEvents()
    assert pa.controller.voice_partial == "预览文字"
    assert len(partials) == before


def test_partial_cleared_after_final_result(pa, monkeypatch):
    from classmate import tutor

    monkeypatch.setattr(tutor, "answer_question", lambda settings, **kw: "回答")
    monkeypatch.setattr(tutor, "note_markdown", lambda work_dir: "笔记")
    monkeypatch.setattr(voice_input, "transcribe_preview", lambda audio, settings: "预览文字")
    partials = _start_recording(pa, monkeypatch)
    assert _wait(lambda: bool(partials) and partials[-1] == "预览文字")

    pa.controller._on_voice_result(
        {"ok": True, "run_id": pa.controller.run["run_id"], "t": 0.0, "text": "最终问题"}
    )
    QApplication.processEvents()
    assert pa.controller.voice_partial == ""
    assert pa.controller.recording is False
    assert not pa.controller._preview_timer.isActive()


def test_cancel_voice_stops_preview(pa, monkeypatch):
    monkeypatch.setattr(voice_input, "transcribe_preview", lambda audio, settings: "预览文字")
    partials = _start_recording(pa, monkeypatch)
    assert _wait(lambda: bool(partials) and partials[-1] == "预览文字")

    pa.controller.cancel_voice()
    QApplication.processEvents()
    assert pa.controller.recording is False
    assert pa.controller.voice_partial == ""
    assert not pa.controller._preview_timer.isActive()
    # Let an already-emitted queued partial (decided before cancel) drain first;
    # after cancellation no new preview may be produced.
    QTest.qWait(60)
    QApplication.processEvents()
    before = len(partials)
    QTest.qWait(60)
    QApplication.processEvents()
    assert len(partials) == before


def test_preview_trims_long_snapshot_to_tail(pa, monkeypatch):
    captured: list[np.ndarray] = []

    def fake_preview(audio, settings):
        captured.append(audio)
        return "预览文字"

    monkeypatch.setattr(voice_input, "transcribe_preview", fake_preview)
    recorder = FakeRecorder()
    recorder._chunks = [np.full(int(16000 * 30), 0.1, dtype=np.float32)]
    monkeypatch.setattr(desktop_voice, "MicRecorder", lambda: recorder)
    pa.controller._preview_timer.setInterval(20)
    monkeypatch.setattr(pet_voice_mixin, "_VOICE_PREVIEW_DELAY_S", 0.0)
    QTest.mouseClick(pa.card.voice_btn, Qt.LeftButton)
    QApplication.processEvents()

    assert _wait(lambda: bool(captured))
    audio = captured[-1]
    cap = int(16000 * pet_voice_mixin._VOICE_PREVIEW_MAX_S)
    expected = np.concatenate(recorder._chunks)[-cap:]
    assert audio.size <= cap
    assert np.array_equal(audio, expected)


def test_reset_while_decode_drops_stale_partial(pa, monkeypatch):
    import threading
    import time

    worker_entered = threading.Event()
    release = threading.Event()

    def fake_preview(audio, settings):
        worker_entered.set()
        release.wait(timeout=5)
        return "旧文本"

    monkeypatch.setattr(voice_input, "transcribe_preview", fake_preview)
    partials = _start_recording(pa, monkeypatch)

    # Pump events so the preview tick can start the worker; the worker then
    # holds the decode until the main thread resets the preview.
    deadline = time.time() + 2.0
    while not worker_entered.is_set() and time.time() < deadline:
        QApplication.processEvents()
        QTest.qWait(20)
    assert worker_entered.is_set()

    pa.controller._reset_voice_preview()
    release.set()

    assert _wait(lambda: not pa.controller._preview_running, timeout_ms=2000)
    # Stale result must not write back the old text or emit a partial.
    assert pa.controller.voice_partial == ""
    assert partials == []


def test_old_fake_recorder_without_snapshot_does_not_crash(pa, monkeypatch):
    monkeypatch.setattr(voice_input, "transcribe_preview", lambda audio, settings: "预览文字")
    partials = _start_recording(pa, monkeypatch, recorder_cls=FakeRecorderNoSnapshot)

    # No snapshot method on the recorder: preview ticks skip cleanly.
    pa.controller._poll_voice_preview()
    QApplication.processEvents()
    assert pa.controller.recording is True
    assert pa.controller.voice_partial == ""
    assert partials == []
