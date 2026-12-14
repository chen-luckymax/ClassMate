import json
import os
from pathlib import Path

import pytest

if not __import__("importlib").util.find_spec("streamlit"):
    pytest.skip("streamlit not installed in this interpreter", allow_module_level=True)

from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parent.parent / "ui" / "app.py")


def _seed_running_job(data_dir: Path, run_id: str, log_line: str):
    work = data_dir / "videos" / run_id
    work.mkdir(parents=True)
    (work / "run.json").write_text(json.dumps({"status": "running", "run_id": run_id}), encoding="utf-8")
    jobs = data_dir / "jobs"
    jobs.mkdir(parents=True)
    logs = data_dir / "logs"
    logs.mkdir(parents=True)
    log = logs / f"{run_id}.log"
    log.write_text(log_line, encoding="utf-8")
    (jobs / f"{run_id}.json").write_text(
        json.dumps({"run_id": run_id, "pid": 99999999, "log": str(log), "mode": "full"}),
        encoding="utf-8",
    )


def test_running_job_renders_progress_panel(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setenv("CLASSMATE_DATA_DIR", str(data_dir))
    monkeypatch.setenv("CLASSMATE_ENABLE_OCR", "false")
    monkeypatch.setenv("CLASSMATE_LLM_BASE_URL", "http://127.0.0.1:1/v1")
    monkeypatch.setenv("CLASSMATE_LLM_API_KEY", "test-key")
    run_id = "20260101_000000_background_job"
    _seed_running_job(data_dir, run_id, "[ 28.0%] 抽到 12 张候选帧\n")

    app = AppTest.from_file(APP, default_timeout=30)
    app.query_params["run"] = run_id
    app.run()
    assert not app.exception
    text = " ".join(str(x.value) for x in app.markdown)
    assert "正在处理" in text
    assert any("抽到 12 张候选帧" in str(block.value) for block in app.code)


def test_missing_run_without_job_falls_back_to_hero(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setenv("CLASSMATE_DATA_DIR", str(data_dir))
    monkeypatch.setenv("CLASSMATE_ENABLE_OCR", "false")
    app = AppTest.from_file(APP, default_timeout=30)
    app.run()
    assert not app.exception
    text = " ".join(str(x.value) for x in app.markdown)
    assert "ClassMate" in text


def test_live_mode_renders_start_form_without_crashing(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setenv("CLASSMATE_DATA_DIR", str(data_dir))
    monkeypatch.setenv("CLASSMATE_ENABLE_OCR", "false")
    app = AppTest.from_file(APP, default_timeout=30)
    app.run()
    assert app.sidebar.radio, "sidebar should expose the mode switch"
    app.sidebar.radio[0].set_value("旁听").run()
    assert not app.exception
    text = " ".join(str(x.value) for x in app.markdown)
    assert "旁听模式" in text
    assert any("开始旁听" in str(button.label) for button in app.button)


def _seed_completed_run(data_dir: Path, run_id: str = "demo_lesson") -> None:
    work = data_dir / "videos" / run_id
    work.mkdir(parents=True)
    (work / "run.json").write_text(json.dumps({"status": "completed", "run_id": run_id}), encoding="utf-8")
    (work / "timeline.json").write_text(
        json.dumps(
            {
                "title": "Go 数组",
                "duration": 120,
                "sections": [{"id": "s1", "start": 0, "end": 60, "title": "数组越界"}],
                "approved": [],
                "dropped": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (work / "sections.json").write_text(
        json.dumps(
            [
                {
                    "id": "s1",
                    "start": 0,
                    "end": 60,
                    "title_hint": "数组越界",
                    "cues": [
                        {"start": 0, "end": 8, "text": "先看一个长度为三的数组"},
                        {"start": 8, "end": 16, "text": "访问下标三会越界"},
                        {"start": 16, "end": 24, "text": "运行时会 panic: index out of range"},
                    ],
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (work / "note.md").write_text("# Go 数组\n\n## 1. 数组越界\n\n长度 3 的数组只有 0/1/2。\n", encoding="utf-8")
    (work / "ui_state.json").write_text(
        json.dumps({"run_id": run_id, "t": 42.0, "source": "player", "playing": True}, ensure_ascii=False),
        encoding="utf-8",
    )


def test_segment_help_panel_opens_with_current_segment(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setenv("CLASSMATE_DATA_DIR", str(data_dir))
    monkeypatch.setenv("CLASSMATE_ENABLE_OCR", "false")
    _seed_completed_run(data_dir)

    app = AppTest.from_file(APP, default_timeout=30)
    app.query_params["run"] = "demo_lesson"
    app.query_params["t"] = "5"
    app.run()
    assert not app.exception
    assert any("这段没懂" in str(button.label) for button in app.button)
    # Loading the page must not overwrite a live player position with the
    # stale ?t=5 query value.
    ui_state = json.loads((data_dir / "videos" / "demo_lesson" / "ui_state.json").read_text(encoding="utf-8"))
    assert ui_state["t"] == 42.0
    assert ui_state["source"] == "player"

    next(button for button in app.button if "这段没懂" in str(button.label)).click().run()
    assert not app.exception
    text = " ".join(str(x.value) for x in app.markdown)
    captions = " ".join(str(x.value) for x in getattr(app, "caption", []))
    assert "这一段没懂" in text
    # The button reads the live playhead (42s), not the stale query string.
    ui_state = json.loads((data_dir / "videos" / "demo_lesson" / "ui_state.json").read_text(encoding="utf-8"))
    assert ui_state["t"] == 42.0
    assert any("让助教看这一段" in str(button.label) for button in app.button)


def test_desktop_panel_shows_running_state(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setenv("CLASSMATE_DATA_DIR", str(data_dir))
    monkeypatch.setenv("CLASSMATE_ENABLE_OCR", "false")
    jobs = data_dir / "jobs"
    jobs.mkdir(parents=True)
    (jobs / "desktop.json").write_text(
        json.dumps({"run_id": "desktop", "pid": os.getpid(), "mode": "desktop", "log": "desktop.log", "hotkey": "ctrl+alt+c"}),
        encoding="utf-8",
    )
    (data_dir / "desktop_state.json").write_text(
        json.dumps(
            {
                "run_id": "demo_lesson",
                "run_title": "Go 数组越界",
                "t": 75,
                "foreground": {"title": "Go 数组越界 - Microsoft Edge", "process": "msedge.exe", "url": ""},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    app = AppTest.from_file(APP, default_timeout=30)
    app.run()
    assert not app.exception
    assert any("停止桌面助手" in str(button.label) for button in app.sidebar.button)
    text = " ".join(str(x.value) for x in app.sidebar.caption) + " " + " ".join(str(x.value) for x in app.sidebar.success)
    assert "运行中" in text
    assert "Go 数组越界" in text


