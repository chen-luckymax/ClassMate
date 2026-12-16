import json
import os
from pathlib import Path

from classmate import runner
from classmate.config import Settings


def test_desktop_status_sees_pid_written_by_start_script(tmp_path: Path):
    settings = Settings(data_dir=tmp_path)
    run_dir = tmp_path / "run"
    run_dir.mkdir(parents=True)
    (run_dir / "desktop.pid").write_text(str(os.getpid()), encoding="utf-8")
    (tmp_path / "desktop_state.json").write_text(
        json.dumps({"pid": 999999999, "hotkey": "ctrl+alt+c", "orb": True}), encoding="utf-8"
    )
    status = runner.desktop_assistant_status(settings)
    assert status["alive"] is True
    assert status["job"]["pid"] == os.getpid()
    assert status["job"]["hotkey"] == "ctrl+alt+c"


def test_desktop_status_false_when_no_live_pid(tmp_path: Path, monkeypatch):
    settings = Settings(data_dir=tmp_path)
    (tmp_path / "desktop_state.json").write_text(
        json.dumps({"pid": 4321, "hotkey": "ctrl+alt+c"}), encoding="utf-8"
    )
    monkeypatch.setattr(runner, "_pid_alive", lambda pid: False)
    status = runner.desktop_assistant_status(settings)
    assert status["alive"] is False
    assert runner.stop_desktop_assistant(settings) is False