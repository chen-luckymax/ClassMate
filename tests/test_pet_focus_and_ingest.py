"""Regression tests for desktop focus questions, auto-ingest and speech VAD."""

from __future__ import annotations

import json
import os
import sys
import time
import types

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from classmate import desktop_ingest, pet_controller, tutor, voice_input
from classmate.config import Settings
from classmate.desktop_voice import MicRecorder
from classmate.pet_controller import PetController


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication(["pytest-phase"])
    yield app


def _run(settings: Settings, run_id: str, title: str, source_url: str = "") -> None:
    folder = settings.data_dir / "videos" / run_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "timeline.json").write_text(
        json.dumps({"title": title, "source_url": source_url}, ensure_ascii=False),
        encoding="utf-8",
    )
    (folder / "run.json").write_text(json.dumps({"status": "done"}), encoding="utf-8")
    (folder / "note.md").write_text("# 笔记\n结构体是自定义类型。\n", encoding="utf-8")


def test_canonical_url_and_run_matching_are_share_and_tracking_free():
    url = "https://www.bilibili.com/video/BV14Cetz4E43?vd_source=x&p=17&t=92"
    assert desktop_ingest.canonical_url(url) == "https://www.bilibili.com/video/BV14Cetz4E43?p=17"
    assert desktop_ingest.source_key(url) == desktop_ingest.source_key(
        "https://m.bilibili.com/video/BV14Cetz4E43?p=17"
    )
    run = {"run_id": "r1", "source_url": "https://www.bilibili.com/video/BV14Cetz4E43?p=17", "bvid": "BV14Cetz4E43"}
    assert desktop_ingest.run_matches_url(run, url) is True
    assert desktop_ingest.find_run_for_url([run], url) is run


def test_allowed_by_preferences_obeys_ask_and_off(monkeypatch):
    def prefs(policy, whitelist=None):
        return {
            "auto_ingest_policy": policy,
            "auto_ingest_whitelist": whitelist or ["bilibili.com", "b23.tv", "youtube.com"],
        }

    monkeypatch.setattr("classmate.library.service.get_preferences", lambda _s: prefs("off"))
    assert desktop_ingest.allowed_by_preferences(object(), "https://www.bilibili.com/video/BV14Cetz4E43")[0] is False
    monkeypatch.setattr("classmate.library.service.get_preferences", lambda _s: prefs("ask"))
    assert desktop_ingest.allowed_by_preferences(object(), "https://www.bilibili.com/video/BV14Cetz4E43")[0] is False
    monkeypatch.setattr("classmate.library.service.get_preferences", lambda _s: prefs("whitelist_auto"))
    assert desktop_ingest.allowed_by_preferences(object(), "https://www.bilibili.com/video/BV14Cetz4E43")[0] is True
    assert desktop_ingest.allowed_by_preferences(object(), "https://example.com/video/1")[0] is False


def test_present_focus_waits_for_strategy_without_tutor_call(qapp, tmp_path, monkeypatch):
    settings = Settings(data_dir=tmp_path / "data")
    _run(settings, "demo", "结构体", "https://www.bilibili.com/video/BV14Cetz4E43?p=17")
    calls: list[dict] = []

    def fake_answer(_settings, **kwargs):
        calls.append(kwargs)
        return "这一行在给字段贴 json 标签。"

    monkeypatch.setattr(tutor, "answer_question", fake_answer)
    monkeypatch.setattr(tutor, "note_markdown", lambda _dir: "# 笔记\n结构体")
    monkeypatch.setattr(pet_controller, "capture_foreground", lambda: {})
    controller = PetController(settings, hotkey_spec="")
    controller.select_manual(
        {"run_id": "demo", "title": "结构体", "work_dir": str(settings.data_dir / "videos" / "demo")}
    )

    controller._on_focus_ocr('Name string `json:"name"`', "")
    assert controller.pending_focus is not None
    state = controller.focus_ui_state()
    assert state["pending"] is not None
    assert len(state["pending"]["options"]) == 4
    assert calls == []  # no tutor call until a strategy is picked

    assert controller.ask_strategy("what") is True
    deadline = time.time() + 4.0
    while not calls and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.02)
    qapp.processEvents()
    assert calls and calls[0]["focus_context"] is not None
    assert calls[0]["level"] == "L1"
    assert calls[0]["source_kind"] == "screen"
    assert controller._chat("demo")[-2]["content"].startswith("【指这里】")


def test_ask_focus_compat_runs_present_and_strategy(qapp, tmp_path, monkeypatch):
    settings = Settings(data_dir=tmp_path / "data")
    _run(settings, "demo", "结构体", "")
    calls: list[dict] = []

    def fake_answer(_settings, **kwargs):
        calls.append(kwargs)
        return "讲清楚了。"

    monkeypatch.setattr(tutor, "answer_question", fake_answer)
    monkeypatch.setattr(tutor, "note_markdown", lambda _dir: "# 笔记\n结构体")
    monkeypatch.setattr(pet_controller, "capture_foreground", lambda: {})
    controller = PetController(settings, hotkey_spec="")
    controller.select_manual(
        {"run_id": "demo", "title": "结构体", "work_dir": str(settings.data_dir / "videos" / "demo")}
    )
    assert controller.ask_focus('Name string `json:"name"`') is True
    deadline = time.time() + 4.0
    while not calls and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.02)
    qapp.processEvents()
    assert calls and calls[0]["focus_text"] == 'Name string `json:"name"`'
    assert controller._chat("demo")[-2]["content"].startswith("【指这里】")


def test_controller_auto_ingests_whitelisted_foreground_video(qapp, tmp_path, monkeypatch):
    settings = Settings(data_dir=tmp_path / "data")
    url = "https://www.bilibili.com/video/BV14Cetz4E43?p=17&t=12"
    _run(settings, "old", "旧课", "")
    monkeypatch.setattr("classmate.library.service.get_preferences", lambda _s: {
        "auto_ingest_policy": "whitelist_auto",
        "auto_ingest_whitelist": ["bilibili.com", "b23.tv", "youtube.com", "youtu.be"],
    })
    monkeypatch.setattr(pet_controller, "capture_foreground", lambda: {
        "title": "Go 结构体 - 哔哩哔哩", "process": "chrome.exe", "url": url,
    })

    def fake_watch(_settings, _base, _job_id, target_url, timeout=0):
        _run(settings, "auto1", "新视频标题", desktop_ingest.canonical_url(target_url))
        return {"ok": True, "run_id": "auto1", "job_id": "j1", "url": target_url}

    monkeypatch.setattr(desktop_ingest, "submit_auto_ingest", lambda _s, _u: {"job_id": "j1", "base": "http://127.0.0.1:9"})
    monkeypatch.setattr(desktop_ingest, "watch_ingest", fake_watch)
    controller = PetController(settings, hotkey_spec="")
    loop = QEventLoop()
    arrived: list[dict] = []

    def _on_arrived(payload: dict) -> None:
        arrived.append(payload)
        loop.quit()

    # Wait on the worker thread's completion signal instead of a short wall
    # clock poll; the 15s timer is only a wide fallback for stalled workers.
    controller._ingestArrived.connect(_on_arrived)
    controller.refresh()
    QTimer.singleShot(15_000, loop.quit)
    loop.exec()
    qapp.processEvents()
    controller._refresh_pending()
    qapp.processEvents()
    assert (controller.run or {}).get("run_id") == "auto1"
    assert "已自动接入" in controller.status


def test_mic_recorder_auto_stops_after_speech_then_silence(monkeypatch):
    class FakeRecorder:
        def __init__(self):
            self.n = 0

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def record(self, numframes: int):
            # 0.4s speech at 16k = 40 chunks of 160 samples, then silence.
            self.n += 1
            value = 0.2 if self.n <= 40 else 0.001
            time.sleep(0.002)
            return np.full((numframes, 1), value, dtype=np.float32)

    class FakeMic:
        def recorder(self, **_kwargs):
            return FakeRecorder()

    monkeypatch.setitem(sys.modules, "soundcard", types.SimpleNamespace(default_microphone=lambda: FakeMic()))
    recorder = MicRecorder(frames_per_read=160, silence_seconds=0.2, min_speech_seconds=0.05)
    recorder.start()
    deadline = time.time() + 5.0
    while not recorder.should_auto_stop() and time.time() < deadline:
        time.sleep(0.01)
    assert recorder.speech_started is True
    assert recorder.should_auto_stop() is True
    audio, error = recorder.stop()
    assert error == ""
    assert audio.size > 0


def test_trim_silence_keeps_only_spoken_region():
    rate = 16000
    silence = np.zeros(int(rate * 0.5), dtype=np.float32)
    speech = np.full(int(rate * 0.3), 0.08, dtype=np.float32)
    trimmed = voice_input.trim_silence(np.concatenate([silence, speech, silence]), sample_rate=rate)
    assert trimmed.size < int(rate * 0.7)
    assert trimmed.size >= speech.size
    # All-silent input is passed through so callers keep their empty-result path.
    blank = np.zeros(rate, dtype=np.float32)
    assert voice_input.trim_silence(blank, sample_rate=rate).size == blank.size