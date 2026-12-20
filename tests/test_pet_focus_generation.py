"""P6.2 focus-entry backend contract: generation tokens, cancel, late-result
drop, auto-focus, and the neutral ``/today`` web landing address.

These tests stay on the controller; the AskCard real widget is built by the
desktop UI worker and is exercised through the app-level quiz/practice suites.
"""

from __future__ import annotations

import json
import os
import webbrowser
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from classmate import segment_help, tutor
from classmate.config import Settings
from classmate.desktop_runs import write_ui_t
from classmate.pet_controller import PetController


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication(["pytest-focus-generation"])
    yield app


def _controller(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> PetController:
    settings = Settings(data_dir=tmp_path / "data")
    folder = settings.data_dir / "videos" / "demo"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "timeline.json").write_text(
        json.dumps({"title": "Go 函数", "source_url": ""}, ensure_ascii=False),
        encoding="utf-8",
    )
    (folder / "run.json").write_text(json.dumps({"status": "done"}), encoding="utf-8")
    (folder / "note.md").write_text("# 笔记\n函数封装行为。\n", encoding="utf-8")
    monkeypatch.setattr(tutor, "answer_question", lambda *a, **k: "ok")
    monkeypatch.setattr(tutor, "note_markdown", lambda _dir: "# 笔记\n函数")
    monkeypatch.setattr(tutor, "record_explanation_verdict", lambda *a, **k: True)
    controller = PetController(settings, hotkey_spec="")
    controller.select_manual({"run_id": "demo", "title": "Go 函数", "work_dir": str(folder)})
    return controller


def test_begin_focus_loading_sets_loading_state_and_token(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)

    token1 = controller.begin_focus_loading("region")
    pending = controller.focus_ui_state()["pending"]
    assert pending["status"] == "loading"
    assert pending["loading_text"]
    assert pending["source_kind"] == "region"

    token2 = controller.begin_focus_loading("text")
    assert token2 > token1
    assert controller.focus_ui_state()["pending"]["source_kind"] == "text"


def test_cancel_clears_pending_and_invalidates_late_result(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)

    token = controller.begin_focus_loading("region")
    assert controller.cancel_focus() is True
    assert controller.pending_focus is None

    # A late OCR result after cancel must be dropped, not repainted.
    controller._on_focus_ocr("func add(l, r int) int { return l + r }", "", token)
    assert controller.pending_focus is None

    # Cancelling with no pending focus reports False and stays quiet.
    assert controller.cancel_focus() is False


def test_fresh_finish_ocr_presents_ready_pending(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)

    token = controller.begin_focus_loading("region")
    controller._on_focus_ocr("func add(l, r int) int { return l + r }", "", token)
    pending = controller.pending_focus
    assert pending["status"] == "ready"
    assert pending["source_kind"] == "screen"
    assert "add" in pending["context"]["content"]

    text_token = controller.begin_focus_loading("text")
    controller._on_focus_ocr("划选到的一行文字", "", text_token)
    assert controller.pending_focus["source_kind"] == "area_text"


def test_finish_ocr_records_error_state(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)

    token = controller.begin_focus_loading("region")
    controller._on_focus_ocr("", "截图花了，没看清", token)
    pending = controller.pending_focus
    assert pending["status"] == "error"
    assert "截图花了" in pending["focus_error"]
    assert pending["context"] is None


def test_stale_finish_ocr_after_repick_is_dropped(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)

    first = controller.begin_focus_loading("region")
    second = controller.begin_focus_loading("region")  # re-pick bumps generation

    # Worker from the first pick returns late: its old token must not win.
    controller._on_focus_ocr("第一次圈到的内容", "", first)
    assert controller.pending_focus is not None
    assert controller.pending_focus["context"] == {}

    controller._on_focus_ocr("第二次圈到的内容", "", second)
    assert controller.pending_focus["status"] == "ready"
    assert "第二次" in controller.pending_focus["context"]["content"]


def test_auto_focus_current_prefers_note_sentence_over_subtitle(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    write_ui_t(controller.settings, "demo", 1.0, source="player", playing=True)
    monkeypatch.setattr(
        segment_help,
        "segment_window",
        lambda _dir, _t: {
            "ok": True,
            "text": "切片是引用底层数组的视图",
            "title": "切片",
            "start": 1.0,
            "end": 4.0,
            "cues": [{"start": 1.0, "end": 4.0, "text": "切片是引用底层数组的视图"}],
        },
    )

    assert controller.auto_focus_current() is True
    pending = controller.pending_focus
    assert pending["status"] == "ready"
    assert pending["source_kind"] == "auto"
    assert "函数" in pending["context"]["content"]
    assert pending["source_label"].startswith("来自：当前播放位置 ")


def test_auto_focus_current_errors_without_usable_content(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    write_ui_t(controller.settings, "demo", 1.0, source="player", playing=True)
    monkeypatch.setattr(segment_help, "segment_window", lambda _dir, _t: {"ok": False})
    monkeypatch.setattr(tutor, "note_markdown", lambda _dir: "")

    assert controller.auto_focus_current() is False
    pending = controller.pending_focus
    assert pending["status"] == "error"
    assert pending["focus_error"]


def test_auto_focus_current_refuses_stale_playhead(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)

    assert controller.auto_focus_current() is False
    pending = controller.pending_focus
    assert pending["status"] == "error"
    assert "不能假装知道你看到哪" in pending["focus_error"]
    assert pending["context"] is None


def test_auto_focus_current_never_falls_back_to_first_note_paragraph(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    write_ui_t(controller.settings, "demo", 1.0, source="player", playing=True)
    monkeypatch.setattr(controller, "_current_note_section_snippet", lambda: None)
    monkeypatch.setattr(controller, "_current_subtitle_snippet", lambda: None)
    monkeypatch.setattr(tutor, "note_markdown", lambda _dir: "# 笔记\n切片是底层数组的视图。\n")

    assert controller.auto_focus_current() is False
    pending = controller.pending_focus
    assert pending["status"] == "error"
    assert "不会拿别的段落冒充" in pending["focus_error"]
    assert pending["context"] is None


def test_open_site_lands_on_today_without_run_query(qapp, tmp_path, monkeypatch):
    from classmate import launcher

    controller = _controller(tmp_path, monkeypatch)
    opened: list[str] = []
    monkeypatch.setattr(launcher, "ensure_api_running", lambda *_a, **_k: (True, "http://127.0.0.1:8788"))
    monkeypatch.setattr(webbrowser, "open", lambda url: opened.append(url) or True)

    controller._open_web_worker()
    qapp.processEvents()

    assert len(opened) == 1
    url = opened[0]
    assert url.endswith("/today")
    assert "run=" not in url
    assert "classroom" not in url
    assert "t=" not in url


def test_controller_stays_within_line_budget():
    controller_path = Path(__file__).resolve().parent.parent / "classmate" / "pet_controller.py"
    line_count = len(controller_path.read_text(encoding="utf-8").splitlines())
    assert line_count <= 1499
