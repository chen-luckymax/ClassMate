"""Controller consumes fresh player presence (extension -> ui_state -> meta_answer)."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from classmate import pet_controller
from classmate.config import Settings
from classmate.desktop_runs import ui_state_path, read_watching, write_ui_t, write_watching
from classmate.pet_controller import PetController


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication(["pytest-presence-live"])
    yield app


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setattr(pet_controller, "capture_foreground", lambda: {})
    settings = Settings(data_dir=tmp_path / "data")
    folder = settings.data_dir / "videos" / "presence_run"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "timeline.json").write_text(
        json.dumps({"title": "Go 结构体", "source_url": "https://www.bilibili.com/video/BV14Cetz4E43?p=17",
                    "duration": 600, "sections": [{"start": 0, "end": 600, "title": "结构体"}]}),
        encoding="utf-8",
    )
    (folder / "run.json").write_text('{"status":"done"}', encoding="utf-8")
    (folder / "note.md").write_text("# 笔记\n结构体是自定义类型。\n", encoding="utf-8")
    return settings


def _controller(settings):
    controller = PetController(settings, hotkey_spec="")
    controller.select_manual({
        "run_id": "presence_run", "title": "Go 结构体",
        "work_dir": str(settings.data_dir / "videos" / "presence_run"),
    })
    return controller


def test_fresh_playing_presence_moves_playhead_and_marks_live(qapp, settings):
    controller = _controller(settings)
    write_ui_t(settings, "presence_run", 42.0, source="player", playing=True)
    controller._refresh_playhead()
    assert controller.t == pytest.approx(42.0)
    assert controller._live is True
    assert controller.ask("现在讲到哪了") is True
    answer = controller._chat("presence_run")[-1]["content"]
    assert "正在跟播" in answer and "00:42" in answer


def test_paused_fresh_presence_moves_playhead_but_does_not_claim_following(qapp, settings):
    controller = _controller(settings)
    write_ui_t(settings, "presence_run", 55.0, source="player", playing=False)
    controller._refresh_playhead()
    assert controller.t == pytest.approx(55.0)
    assert controller._live is False
    assert controller.ask("现在讲到哪了") is True
    answer = controller._chat("presence_run")[-1]["content"]
    assert "正在跟播" not in answer and "00:55" in answer


def test_stale_presence_is_not_live_and_non_extension_state_stays_fallback(qapp, settings):
    controller = _controller(settings)
    path = ui_state_path(settings, "presence_run")
    path.write_text(
        json.dumps({
            "run_id": "presence_run", "t": 90.0,
            "updated_at": (datetime.now() - timedelta(seconds=60)).isoformat(timespec="seconds"),
            "source": "player", "playing": True,
        }),
        encoding="utf-8",
    )
    controller._refresh_playhead()
    assert controller._live is False
    write_ui_t(settings, "presence_run", 12.0, source="ui", playing=False)
    controller._refresh_playhead()
    assert controller.t == pytest.approx(12.0)
    assert controller._live is False
    assert controller._meta_context()["has_run"] is True


def test_no_run_fresh_watching_answers_title_time_and_state(qapp, settings):
    controller = PetController(settings, hotkey_spec="")
    write_watching(
        settings,
        url="https://www.xiaohongshu.com/explore/65a1b2c3d4e5f607080912345",
        title="海风里的图腾",
        current_time=60.0,
        playing=True,
        has_video=True,
    )
    assert controller.run is None
    assert controller.ask("我在看什么") is True
    answer = controller._chat("")[-1]["content"]
    assert "《海风里的图腾》" in answer
    assert "01:00" in answer
    assert "正在播放" in answer
    payload = controller.context_payload()
    assert payload["has_run"] is False
    assert "正在看" in payload["meta"]


def test_run_state_takes_priority_over_watching(qapp, settings):
    controller = _controller(settings)
    # A watching frame for a different page must not override the attached run.
    write_watching(
        settings,
        url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        title="另一个陌生视频",
        current_time=30.0,
        playing=True,
        has_video=True,
    )
    write_ui_t(settings, "presence_run", 18.0, source="player", playing=True)
    controller._refresh_playhead()
    assert controller.ask("现在讲到哪了") is True
    answer = controller._chat("presence_run")[-1]["content"]
    assert "《Go 结构体》" in answer
    assert "另一个陌生视频" not in answer
    assert "00:18" in answer


def test_stale_or_missing_watching_gives_honest_prompt(qapp, settings):
    # No watching at all: honest prompt that keeps the "网页" wording.
    controller = PetController(settings, hotkey_spec="")
    assert controller.ask("我在看什么") is True
    answer = controller._chat("")[-1]["content"]
    assert "网页" in answer
    assert "扩展" in answer

    # Stale watching (past the 20s window) must also fall back to the prompt.
    stale = (datetime.now() - timedelta(seconds=30)).isoformat(timespec="seconds")
    write_watching(
        settings,
        url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        title="过期视频",
        current_time=10.0,
        playing=True,
        has_video=True,
        received_at=stale,
    )
    assert read_watching(settings)["fresh"] is False
    assert controller.ask("这是什么视频") is True
    stale_answer = controller._chat("")[-1]["content"]
    assert "网页" in stale_answer
    assert "过期视频" not in stale_answer
