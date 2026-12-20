"""Controller/card wiring for policy=ask auto-ingest prompt and live presence."""

from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timedelta

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from classmate import desktop_ingest, pet_controller
from classmate.config import Settings
from classmate.desktop_runs import write_watching
from classmate.pet_card import AskCard
from classmate.pet_controller import PetController


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication(["pytest-ingest-prompt"])
    yield app


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setattr(pet_controller, "capture_foreground", lambda: {})
    return Settings(data_dir=tmp_path / "data")


def _controller(settings):
    return PetController(settings, hotkey_spec="")


def _snap(url: str, title: str = "Go 短视频") -> dict:
    return {"title": title, "process": "chrome.exe", "url": url}


def test_ask_policy_prompt_has_real_buttons_and_confirm_submits_same_url(qapp, settings, monkeypatch):
    monkeypatch.setattr(desktop_ingest, "allowed_by_preferences", lambda _s, _u: (False, "ask", "需要你点一下接入"))
    controller = _controller(settings)
    url = "https://www.bilibili.com/video/BV14Cetz4E43?p=17"
    card = AskCard(controller)
    card.actionConfirmRequested.connect(controller.confirm_action)
    card.actionCancelRequested.connect(controller.cancel_action)
    seen: list[str] = []
    done = threading.Event()

    def fake_worker(target: str) -> None:
        seen.append(target)
        done.set()

    controller._auto_ingest_worker = fake_worker
    controller._maybe_auto_ingest(_snap(url))
    qapp.processEvents()
    assert controller.pending_action and controller.pending_action["kind"] == "ingest_video"
    action = controller.focus_ui_state()["action"]
    assert action["confirm_label"] == "整理" and action["cancel_label"] == "不用"
    card.refresh_focus_ui()
    qapp.processEvents()
    assert not card.action_bar.isHidden()
    assert card.action_confirm.text() == "整理"
    assert card.action_cancel.text() == "不用"
    assert any("要现在整理吗" in str(m.get("content") or "") for m in controller._chat("") if m.get("role") == "assistant")
    card.action_confirm.click()
    qapp.processEvents()
    assert done.wait(2.0)
    assert seen and seen[0] == desktop_ingest.canonical_url(url)
    assert controller.pending_action is None
    assert "开始整理" in controller.status


def test_ask_policy_cancel_dismisses_page_without_prompting_again(qapp, settings, monkeypatch):
    monkeypatch.setattr(desktop_ingest, "allowed_by_preferences", lambda _s, _u: (False, "ask", "需要你点一下接入"))
    controller = _controller(settings)
    url = "https://www.bilibili.com/video/BV14Cetz4E43?p=17"
    controller._maybe_auto_ingest(_snap(url))
    card = AskCard(controller)
    card.actionCancelRequested.connect(controller.cancel_action)
    card.refresh_focus_ui()
    card.action_cancel.click()
    qapp.processEvents()
    assert controller.pending_action is None
    assert controller._ingest_dismissed_url == desktop_ingest.canonical_url(url)
    assert "不再提示" in controller.status
    controller._maybe_auto_ingest(_snap(url))
    assert controller.pending_action is None
    # A different video page is a new prompt.
    other = "https://www.bilibili.com/video/BV1xx411c7mD?p=1"
    controller._maybe_auto_ingest(_snap(other, "另一节"))
    assert controller.pending_action and controller.pending_action["url"] == desktop_ingest.canonical_url(other)


def test_non_video_homepage_does_not_prompt(settings, monkeypatch):
    controller = _controller(settings)
    controller._maybe_auto_ingest(_snap("https://www.xiaohongshu.com/explore"))
    controller._maybe_auto_ingest(_snap("https://www.xiaohongshu.com/search_result?keyword=go"))
    assert controller.pending_action is None


def test_ingest_detection_error_is_readable_and_cools_down(settings, monkeypatch):
    controller = _controller(settings)
    url = "https://www.bilibili.com/video/BV14Cetz4E43?p=17"

    def boom(_settings, _url):
        raise RuntimeError("prefs unavailable")

    monkeypatch.setattr(desktop_ingest, "allowed_by_preferences", boom)
    controller._maybe_auto_ingest(_snap(url))
    assert controller.pending_action is None
    assert "识别新视频失败" in controller.status and "prefs unavailable" in controller.status
    canonical = desktop_ingest.canonical_url(url)
    assert controller._ingest_cooldown.get(canonical, 0) > time.monotonic() + 30


# --------------------------------------------------------------------------- #
# Xiaohongshu watching gate: a fresh, matching video frame is required before
# any auto/ask ingest; text notes / missing / stale / mismatched stay quiet.
# --------------------------------------------------------------------------- #

_XHS_URL = "https://www.xiaohongshu.com/explore/65a1b2c3d4e5f607080912345"
_XHS_OTHER = "https://www.xiaohongshu.com/explore/aaaaaaaaaaaaaaaaaaaaaaaa"


def _xhs_snap() -> dict:
    return {"title": "小红书视频", "process": "chrome.exe", "url": _XHS_URL}


def _allow_auto(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        desktop_ingest,
        "allowed_by_preferences",
        lambda _s, _u: (True, "whitelist_auto", "白名单自动接入"),
    )


def test_xhs_without_watching_does_not_prompt(qapp, settings, monkeypatch):
    _allow_auto(monkeypatch)
    controller = _controller(settings)
    controller._maybe_auto_ingest(_xhs_snap())
    assert controller.pending_action is None
    assert controller._auto_ingest_active is None


def test_xhs_has_video_false_does_not_trigger(qapp, settings, monkeypatch):
    _allow_auto(monkeypatch)
    write_watching(settings, url=_XHS_URL, title="图文笔记", current_time=0.0,
                   playing=False, has_video=False)
    controller = _controller(settings)
    controller._maybe_auto_ingest(_xhs_snap())
    assert controller.pending_action is None
    assert controller._auto_ingest_active is None


def test_xhs_fresh_matching_video_triggers_ingest(qapp, settings, monkeypatch):
    _allow_auto(monkeypatch)
    write_watching(settings, url=_XHS_URL, title="小红书视频", current_time=12.0,
                   playing=True, has_video=True)
    controller = _controller(settings)
    seen: list[str] = []
    controller._auto_ingest_worker = lambda url: seen.append(url)
    controller._maybe_auto_ingest(_xhs_snap())
    qapp.processEvents()
    assert seen == [desktop_ingest.canonical_url(_XHS_URL)]
    assert controller.pending_action is None


def test_xhs_stale_watching_does_not_trigger(qapp, settings, monkeypatch):
    _allow_auto(monkeypatch)
    stale = (datetime.now() - timedelta(seconds=30)).isoformat(timespec="seconds")
    write_watching(settings, url=_XHS_URL, title="小红书视频", current_time=12.0,
                   playing=True, has_video=True, received_at=stale)
    controller = _controller(settings)
    seen: list[str] = []
    controller._auto_ingest_worker = lambda url: seen.append(url)
    controller._maybe_auto_ingest(_xhs_snap())
    assert controller.pending_action is None
    assert seen == []


def test_xhs_url_mismatch_does_not_trigger(qapp, settings, monkeypatch):
    _allow_auto(monkeypatch)
    write_watching(settings, url=_XHS_OTHER, title="别的笔记", current_time=5.0,
                   playing=True, has_video=True)
    controller = _controller(settings)
    seen: list[str] = []
    controller._auto_ingest_worker = lambda url: seen.append(url)
    controller._maybe_auto_ingest(_xhs_snap())
    assert controller.pending_action is None
    assert seen == []
