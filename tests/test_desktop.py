from __future__ import annotations

import json
from pathlib import Path

import pytest

from classmate import desktop
from classmate.config import Settings


def _settings(tmp_path: Path) -> Settings:
    return Settings(root=tmp_path, data_dir=tmp_path / "data")


def _run(settings: Settings, run_id: str, timeline: dict, *, status: str = "completed") -> Path:
    work = settings.data_dir / "videos" / run_id
    work.mkdir(parents=True)
    (work / "timeline.json").write_text(json.dumps(timeline, ensure_ascii=False), encoding="utf-8")
    (work / "run.json").write_text(json.dumps({"run_id": run_id, "status": status}, ensure_ascii=False), encoding="utf-8")
    return work


def test_parse_hotkey() -> None:
    mods, vk = desktop.parse_hotkey("ctrl+alt+c")
    assert mods == desktop.MOD_CONTROL | desktop.MOD_ALT
    assert vk == ord("C")


def test_parse_hotkey_rejects_missing_modifier() -> None:
    try:
        desktop.parse_hotkey("c")
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError")


def test_strip_browser_suffix() -> None:
    assert desktop.strip_browser_suffix("Go 数组越界 - Google Chrome") == "Go 数组越界"
    assert desktop.strip_browser_suffix("第 3 讲 - Microsoft Edge") == "第 3 讲"


def test_is_video_url() -> None:
    assert desktop.is_video_url("https://www.bilibili.com/video/BV1xx411c7mD")
    assert desktop.is_video_url("https://youtu.be/abc")
    assert not desktop.is_video_url("https://github.com/OpenCSGs/csgclaw/pull/1051")


def test_match_by_bvid(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    _run(
        settings,
        "run_bvid",
        {
            "title": "Go 数组越界",
            "source_url": "https://www.bilibili.com/video/BV1xx411c7mD?p=2",
            "bvid": "BV1xx411c7mD",
            "duration": 300,
            "sections": [{"id": "s1", "start": 0, "end": 100}],
        },
    )
    match = desktop.match_run(
        settings,
        {
            "title": "随便一个标题 - Google Chrome",
            "url": "https://www.bilibili.com/video/BV1xx411c7mD?p=2",
            "process": "chrome.exe",
        },
    )
    assert match is not None
    assert match["run_id"] == "run_bvid"
    assert match["match_reason"] == "BVID"


def test_match_by_title(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    _run(settings, "run_title", {"title": "Go 数组越界", "duration": 300, "sections": [{"id": "s1", "start": 0, "end": 100}]})
    match = desktop.match_run(
        settings,
        {"title": "Go 数组越界讲解 - Microsoft Edge", "url": "", "process": "msedge.exe"},
    )
    assert match is not None
    assert match["run_id"] == "run_title"


def test_match_by_local_filename(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    _run(
        settings,
        "run_local",
        {
            "title": "数组",
            "local_video": r"D:\course\go-array.mp4",
            "duration": 300,
            "sections": [{"id": "s1", "start": 0, "end": 100}],
        },
    )
    match = desktop.match_run(
        settings,
        {"title": "go-array.mp4 - VLC media player", "url": "", "process": "vlc.exe"},
    )
    assert match is not None
    assert match["run_id"] == "run_local"


def test_match_prefers_correct_bvid(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    base = {"title": "Go 数组", "duration": 300, "sections": [{"id": "s1", "start": 0, "end": 100}]}
    _run(settings, "run_a", dict(base, bvid="BV1aaaaaaaaa", source_url="https://www.bilibili.com/video/BV1aaaaaaaaa"))
    _run(settings, "run_b", dict(base, bvid="BV1bbbbbbbbb", source_url="https://www.bilibili.com/video/BV1bbbbbbbbb"))
    match = desktop.match_run(
        settings,
        {"title": "Go 数组", "url": "https://www.bilibili.com/video/BV1bbbbbbbbb", "process": "chrome.exe"},
    )
    assert match is not None
    assert match["run_id"] == "run_b"


def test_no_match_for_unrelated_window(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    _run(settings, "run_go", {"title": "Go 数组越界", "duration": 300, "sections": [{"id": "s1", "start": 0, "end": 100}]})
    assert desktop.match_run(settings, {"title": "微信", "url": "", "process": "wechat.exe"}) is None


def test_read_ui_t_falls_back_to_first_section(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    _run(settings, "run_ui", {"title": "Go", "duration": 300, "sections": [{"id": "s1", "start": 42, "end": 100}]})
    state = desktop.read_ui_t(settings, "run_ui")
    assert state["t"] == 42
    assert state["source"] == "section"


def test_write_ui_t_roundtrip(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    _run(settings, "run_ui", {"title": "Go", "duration": 300, "sections": [{"id": "s1", "start": 0, "end": 100}]})
    desktop.write_ui_t(settings, "run_ui", 73.5)
    state = desktop.read_ui_t(settings, "run_ui")
    assert state["t"] == 73.5
    assert state["source"] == "ui"


def test_desktop_state_roundtrip(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    desktop.write_desktop_state(settings, {"run_id": "r1", "t": 12.0})
    assert desktop.read_desktop_state(settings)["run_id"] == "r1"


def test_overlay_attaches_seeded_run(tmp_path: Path, monkeypatch, tk_root) -> None:
    settings = _settings(tmp_path)
    _run(
        settings,
        "run_overlay",
        {
            "title": "Go 数组越界",
            "duration": 300,
            "sections": [{"id": "s1", "start": 10, "end": 100, "title": "数组越界"}],
        },
    )
    desktop.write_ui_t(settings, "run_overlay", 42.0)
    monkeypatch.setattr(
        desktop,
        "capture_foreground",
        lambda **kwargs: {"title": "Go 数组越界 - Microsoft Edge", "process": "msedge.exe", "url": "", "hwnd": 1, "ts": 0},
    )
    app = desktop.FloatingAssistant(settings, hidden=True, root=tk_root, hotkey=None)
    try:
        app._refresh_once()
        assert app.run is not None
        assert app.run["run_id"] == "run_overlay"
        assert app.t == 42.0
        assert "已接入" in app.target_var.get()
    finally:
        app.destroy()


PRACTICE_NOTE = """## 练习

```go
package main

func main() {}
```

- 改这里：把输出改成 ok。
"""


def test_overlay_practice_button_follows_note_and_opens_window(tmp_path: Path, monkeypatch, tk_root) -> None:
    settings = _settings(tmp_path)
    work = _run(
        settings,
        "run_practice",
        {
            "title": "Go 结构体",
            "duration": 300,
            "sections": [{"id": "s1", "start": 0, "end": 100, "title": "结构体"}],
        },
    )
    monkeypatch.setattr(
        desktop,
        "capture_foreground",
        lambda **kwargs: {"title": "Go 结构体 - Microsoft Edge", "process": "msedge.exe", "url": "", "hwnd": 1, "ts": 0},
    )
    app = desktop.FloatingAssistant(settings, hidden=True, root=tk_root, hotkey=None)
    try:
        app._refresh_once()
        assert app.run is not None and app.run["run_id"] == "run_practice"
        # No note.md yet -> nothing to practise, the button must stay disabled.
        assert app.exercises == []
        assert str(app.practice_btn.cget("state")) == "disabled"

        (work / "note.md").write_text(PRACTICE_NOTE, encoding="utf-8")
        app._refresh_once()
        assert len(app.exercises) == 1
        assert str(app.practice_btn.cget("state")) == "normal"

        app._on_practice()
        assert app.practice_window is not None and app.practice_window.alive()
        assert app.practice_window.top.title().startswith("课伴")
        assert app.practice_window.code_text.get("1.0", "end-1c").startswith("package main")
        assert "1 道题" in app.status_var.get()

        # Focusing our own practice window must not un-match the attached run.
        monkeypatch.setattr(
            desktop,
            "capture_foreground",
            lambda **kwargs: {"title": "课伴 · 练习", "process": "python.exe", "url": "", "hwnd": 2, "ts": 0},
        )
        app._refresh_once()
        assert app.run is not None and app.run["run_id"] == "run_practice"

        app._on_practice_done({"ok": True, "verdict": "correct", "correct": True})
        assert "做对了" in app.status_var.get()
    finally:
        app.destroy()


def _walk_widgets(widget):
    yield widget
    for child in widget.winfo_children():
        yield from _walk_widgets(child)


def test_overlay_falls_back_to_recent_run_and_controls_are_real(tmp_path: Path, monkeypatch, tk_root) -> None:
    import os
    import time

    settings = _settings(tmp_path)
    old = _run(settings, "run_old", {"title": "Go 旧课", "duration": 300, "sections": [{"id": "s1", "start": 0, "end": 100}]})
    new = _run(settings, "run_new", {"title": "Go 新课", "duration": 300, "sections": [{"id": "s1", "start": 0, "end": 100}]})
    (new / "note.md").write_text(PRACTICE_NOTE, encoding="utf-8")
    now = time.time()
    os.utime(old, (now - 100, now - 100))
    os.utime(new, (now - 10, now - 10))
    monkeypatch.setattr(
        desktop,
        "capture_foreground",
        lambda **kwargs: {"title": "课件功能评估与优化建议 - 豆包", "process": "chrome.exe", "url": "", "hwnd": 1, "ts": 0},
    )
    opened: list[str] = []
    monkeypatch.setattr(desktop.webbrowser, "open", lambda url: opened.append(url))
    app = desktop.FloatingAssistant(settings, hidden=True, root=tk_root, hotkey=None)
    try:
        app._refresh_once()
        assert app.run is not None and app.run["run_id"] == "run_new"
        assert app._match_source == "recent"
        assert "先陪你上" in app.target_var.get()
        # 所有主要按钮都必须真的可按，而不是灰色壳子。
        for widget in (app.open_btn, app.switch_btn, app.help_btn, app.send_btn, app.voice_btn, app.practice_btn, *app.quick_btns):
            assert str(widget.cget("state")) == "normal"
        assert "1 题" in str(app.practice_btn.cget("text"))

        app.open_btn.invoke()
        assert opened and "run=run_new" in opened[-1]

        # 点击「这一段没懂」会真的发起提问（线程用桩替代，避免调用真实模型）。
        started: list[dict] = []

        class FakeThread:
            def __init__(self, *args, **kwargs):
                started.append(kwargs)

            def start(self):
                return None

        monkeypatch.setattr(desktop.threading, "Thread", FakeThread)
        app.help_btn.invoke()
        assert started and started[0]["args"][2]
        assert app._answer_busy is True
        assert str(app.help_btn.cget("state")) == "disabled"
        app._on_answer({"ok": True, "run_id": "run_new", "answer": "大白话解释", "segment": {"start": "00:00", "end": "00:10"}})
        assert app._answer_busy is False
        assert str(app.help_btn.cget("state")) == "normal"
        assert "大白话解释" in app.answer.get("1.0", "end")

        # 等真的切回对应的视频窗口，要自动从「最近这节」升级成「已接入」。
        monkeypatch.setattr(
            desktop,
            "capture_foreground",
            lambda **kwargs: {"title": "Go 新课 - Google Chrome", "process": "chrome.exe", "url": "", "hwnd": 1, "ts": 0},
        )
        app._refresh_once()
        assert app.run is not None and app.run["run_id"] == "run_new"
        assert app._match_source == "auto"
        assert "已接入" in app.target_var.get()
    finally:
        app.destroy()


def test_overlay_keeps_course_after_alt_tab_to_chat(tmp_path: Path, monkeypatch, tk_root) -> None:
    settings = _settings(tmp_path)
    _run(settings, "run_go", {"title": "Go 结构体", "duration": 300, "sections": [{"id": "s1", "start": 0, "end": 100}]})
    monkeypatch.setattr(
        desktop,
        "capture_foreground",
        lambda **kwargs: {"title": "Go 结构体 - Microsoft Edge", "process": "msedge.exe", "url": "", "hwnd": 1, "ts": 0},
    )
    app = desktop.FloatingAssistant(settings, hidden=True, root=tk_root, hotkey=None)
    try:
        app._refresh_once()
        assert app.run is not None and app.run["run_id"] == "run_go"
        monkeypatch.setattr(
            desktop,
            "capture_foreground",
            lambda **kwargs: {"title": "和豆包聊天", "process": "chrome.exe", "url": "", "hwnd": 1, "ts": 0},
        )
        app._refresh_once()
        assert app.run is not None and app.run["run_id"] == "run_go"
        assert "已接入" in app.target_var.get()
        assert str(app.help_btn.cget("state")) == "normal"
        assert all(str(btn.cget("state")) == "normal" for btn in app.quick_btns)
    finally:
        app.destroy()


def test_overlay_attaches_recent_when_foreground_is_empty_or_own(tmp_path: Path, monkeypatch, tk_root) -> None:
    settings = _settings(tmp_path)
    _run(settings, "run_only", {"title": "Go 网课", "duration": 300, "sections": [{"id": "s1", "start": 0, "end": 100}]})
    monkeypatch.setattr(
        desktop,
        "capture_foreground",
        lambda **kwargs: {"title": "课伴", "process": "python.exe", "url": "", "hwnd": 1, "ts": 0},
    )
    app = desktop.FloatingAssistant(settings, hidden=True, root=tk_root, hotkey=None)
    try:
        app._refresh_once()
        assert app.run is not None and app.run["run_id"] == "run_only"
        assert app._match_source == "recent"
        assert "先陪你上" in app.target_var.get()
        assert str(app.send_btn.cget("state")) == "normal"
    finally:
        app.destroy()


def test_overlay_manual_course_switch_sticks_and_menu_lists_courses(tmp_path: Path, monkeypatch, tk_root) -> None:
    settings = _settings(tmp_path)
    _run(settings, "run_a", {"title": "Go 第一讲", "duration": 300, "sections": [{"id": "s1", "start": 0, "end": 100}]})
    _run(settings, "run_b", {"title": "Go 第二讲", "duration": 300, "sections": [{"id": "s1", "start": 0, "end": 100}]})
    monkeypatch.setattr(
        desktop,
        "capture_foreground",
        lambda **kwargs: {"title": "Go 第一讲", "process": "chrome.exe", "url": "", "hwnd": 1, "ts": 0},
    )
    app = desktop.FloatingAssistant(settings, hidden=True, root=tk_root, hotkey=None)
    try:
        app._refresh_once()
        assert app.run is not None and app.run["run_id"] == "run_a"
        app._select_run(dict(app.run, run_id="run_b", title="Go 第二讲"), source="manual")
        app._refresh_once()
        assert app.run is not None and app.run["run_id"] == "run_b"
        assert "已换到" in app.target_var.get()

        labels: list[str] = []

        class FakeMenu:
            def __init__(self, *args, **kwargs):
                return None

            def add_command(self, **kwargs):
                labels.append(str(kwargs.get("label") or ""))

            def add_separator(self):
                labels.append("---")

            def tk_popup(self, *args):
                return None

            def grab_release(self):
                return None

        monkeypatch.setattr(app.tk, "Menu", FakeMenu)
        app._show_run_menu()
        assert any("自动跟随当前视频" in label for label in labels)
        assert any("Go 第一讲" in label for label in labels) and any("Go 第二讲" in label for label in labels)
        assert any("打开课伴网页" in label for label in labels)

        app._use_auto_match()
        assert app.run is not None and app.run["run_id"] == "run_a"
        assert app._match_source == "auto"
    finally:
        app.destroy()


def test_overlay_without_any_note_still_has_working_open_and_guidance(tmp_path: Path, monkeypatch, tk_root) -> None:
    settings = _settings(tmp_path)
    monkeypatch.setattr(
        desktop,
        "capture_foreground",
        lambda **kwargs: {"title": "空窗口", "process": "chrome.exe", "url": "", "hwnd": 1, "ts": 0},
    )
    opened: list[str] = []
    monkeypatch.setattr(desktop.webbrowser, "open", lambda url: opened.append(url))
    app = desktop.FloatingAssistant(settings, hidden=True, root=tk_root, hotkey=None)
    try:
        app._refresh_once()
        assert app.run is None
        assert "还没有可用的课程笔记" in app.target_var.get()
        assert str(app.open_btn.cget("state")) == "normal"
        assert str(app.help_btn.cget("state")) == "normal"
        assert all(str(btn.cget("state")) == "normal" for btn in app.quick_btns)
        assert str(app.practice_btn.cget("state")) == "disabled"
        app.open_btn.invoke()
        assert opened == ["http://127.0.0.1:8501/"]
        app.help_btn.invoke()
        assert "还没有可用的课程笔记" in app.status_var.get()
    finally:
        app.destroy()


def test_theme_has_no_black_focus_ring_or_dashed_button_border(tmp_path: Path, monkeypatch, tk_root) -> None:
    settings = _settings(tmp_path)
    _run(settings, "run_go", {"title": "Go 结构体", "duration": 300, "sections": [{"id": "s1", "start": 0, "end": 100}]})
    monkeypatch.setattr(
        desktop,
        "capture_foreground",
        lambda **kwargs: {"title": "Go 结构体", "process": "chrome.exe", "url": "", "hwnd": 1, "ts": 0},
    )
    app = desktop.FloatingAssistant(settings, hidden=True, root=tk_root, hotkey=None)
    try:
        app._refresh_once()
        for widget in _walk_widgets(app.header):
            for w in _walk_widgets(widget):
                if w.winfo_class() == "Button":
                    assert str(w.cget("highlightthickness")) == "0"
                    assert str(w.cget("takefocus")) == "0"
        for widget in _walk_widgets(app.body):
            for w in _walk_widgets(widget):
                if w.winfo_class() == "Button":
                    assert str(w.cget("highlightthickness")) == "0"
                    assert str(w.cget("takefocus")) == "0"
        assert str(app.time_entry.cget("highlightthickness")) == "0"
        assert str(app.question.cget("highlightthickness")) == "0"
        assert str(app.answer.cget("highlightthickness")) == "0"
    finally:
        app.destroy()


def test_mascot_has_multiple_animated_states_and_transparent_corners() -> None:
    from PIL import ImageChops

    from classmate import desktop_mascot

    idle_a = desktop_mascot.render_frame("idle", 0, 80)
    idle_b = desktop_mascot.render_frame("idle", 1, 80)
    assert ImageChops.difference(idle_a, idle_b).getbbox() is not None, "待机帧必须真的在动"
    for state in ("idle", "hover", "think", "listen", "happy"):
        assert desktop_mascot.frame_count(state) >= 4
        frame = desktop_mascot.render_frame(state, 0, 80)
        assert frame.size == (80, 80)
        assert frame.getpixel((0, 0)) == (1, 2, 3), "四角必须是透明键颜色，不能有黑边方块"
    think = desktop_mascot.render_frame("think", 0, 80)
    assert ImageChops.difference(idle_a, think).getbbox() is not None
    card_frame = desktop_mascot.render_frame("idle", 0, 44, background="#fffdf8")
    assert card_frame.getpixel((0, 0)) == (255, 253, 248)

