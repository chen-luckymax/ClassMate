"""P6.3 desktop backend: note-first focus, real text select, preview cleanup,
auto-focus session, judge cache and hidden child-process flags.

No real mouse, keyboard injection, OCR, ASR model or LLM is used. UIA selection
and the judge model are injected through the module seams.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from classmate import desktop_text_select, tutor
from classmate.config import Settings
from classmate.desktop_runs import write_ui_t
from classmate.pet_controller import PetController
from classmate.practice import PracticeGrader
from classmate.winproc import hidden_subprocess_kwargs


# -- controller fixture -------------------------------------------------------


def _make_run(settings: Settings, run_id: str = "demo") -> Path:
    folder = settings.data_dir / "videos" / run_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "timeline.json").write_text(
        json.dumps({"title": "Go 结构体", "duration": 300, "source_url": ""}, ensure_ascii=False),
        encoding="utf-8",
    )
    (folder / "run.json").write_text(json.dumps({"status": "done"}), encoding="utf-8")
    return folder


def _controller(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, note_md: str) -> PetController:
    settings = Settings(data_dir=tmp_path / "data")
    folder = _make_run(settings)
    (folder / "note.md").write_text(note_md, encoding="utf-8")
    monkeypatch.setattr(tutor, "note_markdown", lambda _dir: note_md)
    controller = PetController(settings, hotkey_spec="")
    controller.select_manual({"run_id": "demo", "title": "Go 结构体", "work_dir": str(folder)})
    controller.t = 10.0
    write_ui_t(settings, "demo", 10.0, source="player", playing=True)
    return controller


NOTE_MD = (
    "# 17.结构体tag\n\n"
    "## 1. 把结构体转成 JSON\n\n"
    "用 `json.Marshal` 序列化字段，标签写在反引号里。\n\n"
    "## 2. 用 tag 改字段名\n\n"
    "把 Name 写成 json:\"name\"。\n"
)


# -- A2: note-first recognition ---------------------------------------------


def test_auto_focus_prefers_section_note_sentence_over_subtitle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    controller = _controller(tmp_path, monkeypatch, NOTE_MD)

    assert controller.auto_focus_current() is True
    pending = controller.pending_focus
    assert pending is not None
    ctx = pending["context"]
    # The visible content is the note sentence, not an ASR subtitle line.
    assert "json.Marshal" in ctx["content"]
    assert "标签写在反引号里" in ctx["content"]
    assert ctx["section"] == "1. 把结构体转成 JSON"
    assert pending["source_label"] == "来自：当前播放位置 00:10 · 第 1 节 · 1. 把结构体转成 JSON（00:00–02:30）"
    assert pending["source_kind"] == "auto"


def test_subtitle_fallback_labels_honestly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from classmate import segment_help

    settings = Settings(data_dir=tmp_path / "data")
    folder = _make_run(settings)
    (folder / "note.md").write_text("# 笔记\n只有一句梗概。\n", encoding="utf-8")
    monkeypatch.setattr(tutor, "note_markdown", lambda _dir: "# 笔记\n只有一句梗概。")
    monkeypatch.setattr(
        segment_help,
        "segment_window",
        lambda _dir, _t: {
            "ok": True,
            "text": "好 那么他有这三个参数",
            "title": "",
            "start": 9.0,
            "cues": [{"start": 8.0, "end": 11.0, "text": "好 那么他有这三个参数"}],
        },
    )
    controller = PetController(settings, hotkey_spec="")
    controller.select_manual({"run_id": "demo", "title": "Go 结构体", "work_dir": str(folder)})
    controller.t = 10.0

    snippet = controller._current_subtitle_snippet()
    assert snippet is not None
    assert snippet["source_label"].startswith("来自：当前播放位置 ") and "字幕" in snippet["source_label"]
    assert snippet["text"] == "好 那么他有这三个参数"


# -- A3: preview path persisted and released --------------------------------


def test_preview_path_survives_ocr_and_is_released_on_cancel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    controller = _controller(tmp_path, monkeypatch, NOTE_MD)
    preview = tmp_path / "preview.png"
    preview.write_bytes(b"\x89PNG\r\n\x1a\nfake")

    token = controller.begin_focus_loading("screen")
    controller.pending_focus["preview_path"] = str(preview)

    state = controller.focus_ui_state()
    assert state["pending"]["preview_path"] == str(preview)

    # present_focus overwrites a pending focus and releases the old preview.
    controller.present_focus("另一段", source_kind="screen")
    assert not preview.exists()
    assert controller.pending_focus["preview_path"] == ""

    # Re-pick then cancel also releases the file.
    token2 = controller.begin_focus_loading("screen")
    controller.pending_focus["preview_path"] = str(preview)
    controller.cancel_focus()
    assert not preview.exists()
    assert controller.pending_focus is None


# -- A4: real UIA selection --------------------------------------------------


class _FakeRange:
    def __init__(self, text: str) -> None:
        self._text = text

    def GetText(self) -> str:
        return self._text


class _FakeTextPattern:
    def __init__(self, ranges: list[_FakeRange]) -> None:
        self._ranges = ranges

    def GetSelection(self) -> list[_FakeRange]:
        return self._ranges


class _FakeValuePattern:
    def __init__(self, value: str) -> None:
        self._value = value

    @property
    def Value(self) -> str:
        return self._value


class _FakeControl:
    def __init__(self, text: str = "", value: str = "") -> None:
        self._ranges = [_FakeRange(text)] if text else []
        self._value = value

    def GetTextPattern(self) -> _FakeTextPattern:
        return _FakeTextPattern(self._ranges)

    def GetValuePattern(self) -> _FakeValuePattern:
        return _FakeValuePattern(self._value)


def test_read_selected_text_reads_uia_selection(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        desktop_text_select, "_focused_control", lambda: _FakeControl(text="结构体 tag 序列化")
    )
    result = desktop_text_select.read_selected_text()
    assert result.has_text
    assert result.text == "结构体 tag 序列化"
    assert result.source == desktop_text_select.SOURCE_UIA_SELECTION


def test_read_selected_text_empty_returns_honest_hint(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(desktop_text_select, "_focused_control", lambda: _FakeControl())
    result = desktop_text_select.read_selected_text()
    assert not result.has_text
    assert "选中文字" in result.note


def test_read_selected_text_never_returns_whole_value_as_selection(
    monkeypatch: pytest.MonkeyPatch,
):
    # Chrome/Edge expose the page URL or the whole document through
    # ValuePattern even when nothing is selected; that must not be reported
    # as "the words you selected".
    monkeypatch.setattr(
        desktop_text_select,
        "_focused_control",
        lambda: _FakeControl(value="chrome://doubao-chat/chat/38457923742070530"),
    )
    result = desktop_text_select.read_selected_text()
    assert not result.has_text
    assert "chrome://" not in result.text
    assert "选中文字" in result.note


def test_focus_area_text_presents_selected_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    controller = _controller(tmp_path, monkeypatch, NOTE_MD)
    monkeypatch.setattr(
        desktop_text_select, "_focused_control", lambda: _FakeControl(text="把 Name 改成 json:\"name\"")
    )
    assert controller.focus_area_text() is True
    pending = controller.pending_focus
    assert pending["context"]["content"] == "把 Name 改成 json:\"name\""
    assert pending["source_kind"] == "area_text"
    assert pending["source_label"] == "来自：划字 · 选中的文字"


def test_focus_area_text_without_selection_records_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    controller = _controller(tmp_path, monkeypatch, NOTE_MD)
    monkeypatch.setattr(desktop_text_select, "_focused_control", lambda: _FakeControl())
    assert controller.focus_area_text() is False
    pending = controller.pending_focus
    assert pending["status"] == "error"
    assert "选中文字" in pending["focus_error"]


# -- G2: auto-focus tracker --------------------------------------------------


def test_auto_focus_enters_after_watching_and_exits_after_stale():
    from classmate.pet_auto_focus import AutoFocusTracker

    tracker = AutoFocusTracker(enter_after=25.0, exit_after=150.0)
    watching = {"fresh": True, "playing": True, "has_video": True}

    # First 25s of watching must not enter yet.
    assert tracker.observe(watching=watching, matched_run_id="run_a", now=10.0)["event"] == "none"
    assert tracker.observe(watching=watching, matched_run_id="run_a", now=30.0)["event"] == "none"
    assert tracker.observe(watching=watching, matched_run_id="run_a", now=40.0)["event"] == "enter"
    assert tracker.active is True
    assert tracker.session_run_ids == ["run_a"]

    # Still watching: another run id accumulates, no second enter.
    assert tracker.observe(watching=watching, matched_run_id="run_b", now=60.0)["event"] == "none"
    assert set(tracker.session_run_ids) == {"run_a", "run_b"}

    # Watching goes stale; exit only after the exit threshold.
    stale = {"fresh": False, "playing": False, "has_video": True}
    assert tracker.observe(watching=stale, now=70.0)["event"] == "none"
    exit_event = tracker.observe(watching=stale, now=230.0)
    assert exit_event["event"] == "exit"
    summary = exit_event["summary"]
    assert summary is not None
    assert summary.run_count == 2
    assert "专注学习" in summary.message
    assert tracker.active is False


def test_auto_focus_toggle_disables_session():
    from classmate.pet_auto_focus import AutoFocusTracker

    tracker = AutoFocusTracker()
    tracker.set_enabled(False)
    watching = {"fresh": True, "playing": True, "has_video": True}
    assert tracker.observe(watching=watching, now=1.0)["event"] == "none"
    assert tracker.active is False


def test_controller_exposes_auto_focus_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    controller = _controller(tmp_path, monkeypatch, NOTE_MD)
    assert controller.auto_focus_active is False
    assert controller.auto_focus_enabled() is True

    controller.set_auto_focus_enabled(False)
    assert controller.auto_focus_enabled() is False
    state = controller.context_payload()
    assert state["auto_focus_active"] is False
    assert state["auto_focus_enabled"] is False


# -- B3: judge short-term cache ---------------------------------------------


def _ok_run(stdout: str = "42"):
    def _run(_code: str, timeout: float | None = None):
        return SimpleNamespace(status="ok", returncode=0, stdout=stdout, stderr="", reason="")

    return _run


class _CountingTeacher:
    def __init__(self) -> None:
        self.calls = 0

    def grade_exercise(self, **_kwargs) -> str:
        self.calls += 1
        return '{"verdict": "correct", "feedback": "输出正确", "error_kind": "", "cause": ""}'


def test_repeat_submission_reuses_judge_cache():
    teacher = _CountingTeacher()
    grader = PracticeGrader(teacher=teacher, executor=_ok_run())
    first = grader.submit(code="package main\nfunc main(){}\n", question="求和", use_llm=True)
    second = grader.submit(code="package main\nfunc main(){}\n", question="求和", use_llm=True)
    assert teacher.calls == 1, "second identical submission must hit the judge cache"
    assert first["verdict"] == "correct"
    assert second["verdict"] == "correct"
    assert "judge_cache_hit" in second["warnings"]


# -- B2: hidden child-process flags -----------------------------------------


def test_hidden_subprocess_kwargs_hide_window_on_windows():
    kwargs = hidden_subprocess_kwargs()
    if os.name != "nt":
        assert kwargs == {}
        return
    assert "creationflags" in kwargs
    assert "startupinfo" in kwargs
    assert int(kwargs["creationflags"]) & 0x0800_0000


# -- G2/F: shared study stats bridges ---------------------------------------


def test_auto_session_records_total_seconds_once_across_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from classmate import study_stats

    controller = _controller(tmp_path, monkeypatch, NOTE_MD)
    captured: list[dict[str, Any]] = []

    monkeypatch.setattr(controller, "_open_stats_db", lambda: object())
    monkeypatch.setattr(
        study_stats,
        "record_study",
        lambda db, seconds, source, **kw: captured.append(
            {"seconds": seconds, "source": source, **kw}
        ),
    )
    controller._record_auto_session(
        SimpleNamespace(seconds=120.0, run_ids=["run_a", "run_b"], run_count=2)
    )
    assert len(captured) == 1, "multiple runs in one session must not multiply seconds"
    assert captured[0]["seconds"] == 120.0
    assert captured[0]["source"] == "auto"
    assert "run_a" in captured[0]["run_id"] and "run_b" in captured[0]["run_id"]


def test_desktop_manual_focus_also_writes_shared_stats(tmp_path: Path):
    from classmate.core import Database
    from classmate.pet_app import PetApp
    from classmate.study_stats import get_study_stats

    settings = Settings(data_dir=tmp_path / "data")
    db = Database(settings.data_dir / "classmate.db")
    db.initialize()

    class _Card:
        shown = ""

        def show_focus_summary(self, text: str) -> None:
            self.shown = text

    app = object.__new__(PetApp)
    app.settings = settings
    app.card = _Card()
    app._record_focus_session("focus", 60, 45, completed=True)
    stats = get_study_stats(db)
    assert stats["breakdown"]["by_source"]["focus"] == pytest.approx(0.8, abs=0.05)
    assert stats["breakdown"]["manual_minutes"] == pytest.approx(0.8, abs=0.05)
    # Break sessions must not be counted as study time.
    app._record_focus_session("break", 300, 300, completed=True)
    stats2 = get_study_stats(db)
    assert stats2["breakdown"]["by_source"]["focus"] == pytest.approx(0.8, abs=0.05)
