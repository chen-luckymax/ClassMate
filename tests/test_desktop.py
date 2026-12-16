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
        assert "判定：正确" in app.status_var.get()
    finally:
        app.destroy()

