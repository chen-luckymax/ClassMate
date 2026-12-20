"""Tests for the pet-first single-entry startup path."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from classmate import cli, launcher, pet_controller
from classmate.config import Settings
from classmate.single_instance import acquire_single_instance

ROOT = Path(__file__).resolve().parent.parent


def test_start_script_is_pet_first_and_does_not_start_legacy_services():
    start = (ROOT / "start.ps1").read_text(encoding="utf-8")
    assert '"classmate", "desktop", "--hidden"' in start
    assert "api_fast" not in start
    assert "-m streamlit" not in start.lower()
    assert "profile_service" not in start
    assert "desktop_state.json" in start
    assert "Test-DesktopProcess" in start
    stop = (ROOT / "stop.ps1").read_text(encoding="utf-8")
    assert '"api_fast"' in stop and '"desktop"' in stop


def test_single_instance_blocks_second_owner_and_releases(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    first = acquire_single_instance(settings, purpose="desktop")
    assert first is not None
    try:
        assert acquire_single_instance(settings, purpose="desktop") is None
        other = acquire_single_instance(
            Settings(root=tmp_path, data_dir=tmp_path / "other-data"),
            purpose="desktop",
        )
        assert other is not None
        other.release()
    finally:
        first.release()
    again = acquire_single_instance(settings, purpose="desktop")
    assert again is not None
    again.release()


def test_desktop_second_launch_signals_existing_pet_and_exits(tmp_path: Path, monkeypatch):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    monkeypatch.setattr(cli.Settings, "from_env", classmethod(lambda cls, *a, **k: settings))
    guard = acquire_single_instance(settings, purpose="desktop")
    assert guard is not None
    try:
        code = cli.cmd_desktop(argparse.Namespace(hotkey="", hidden=True))
    finally:
        guard.release()
    assert code == 0
    command_path = settings.data_dir / "desktop_command.json"
    payload = json.loads(command_path.read_text(encoding="utf-8"))
    assert payload["action"] == "show"


def test_desktop_cli_reports_unavailable_pet_without_legacy_fallback(tmp_path: Path, monkeypatch, capsys):
    import sys

    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    monkeypatch.setattr(cli.Settings, "from_env", classmethod(lambda cls, *a, **k: settings))
    # Simulate PySide6 / pet_app failing to import: the CLI must fail clearly
    # instead of falling back to the retired Tk floating window.
    monkeypatch.setitem(sys.modules, "classmate.pet_app", None)
    code = cli.cmd_desktop(argparse.Namespace(hotkey="", hidden=True))
    captured = capsys.readouterr()
    assert code == 1
    assert "桌面课伴" in captured.err and "PySide6" in captured.err
    assert "回退旧悬浮窗" not in captured.err
    assert not (settings.data_dir / "desktop_command.json").exists()
    assert not hasattr(cli, "desktop")


def test_open_web_cli_surfaces_failure_without_console(monkeypatch):
    seen: list[tuple[str, str]] = []
    monkeypatch.setattr(cli.Settings, "from_env", classmethod(lambda cls, *a, **k: object()))
    monkeypatch.setattr(
        launcher,
        "open_web_result",
        lambda *_a, **_k: launcher.WebOpenResult(False, "", "前端还没构建"),
    )
    monkeypatch.setattr(cli, "_show_launch_error", lambda title, message: seen.append((title, message)))
    code = cli.cmd_open_web(argparse.Namespace(run_id=None, t=None))
    assert code == 1
    assert seen == [("课伴网页", "前端还没构建")]


def test_open_web_parser_is_wired_to_cli():
    args = cli.build_parser().parse_args(["open-web"])
    assert args.func is cli.cmd_open_web


def test_spawn_api_uses_no_window_flags_on_windows(tmp_path: Path, monkeypatch):
    if os.name != "nt":
        pytest.skip("Windows-only creation flags")
    captured: dict[str, object] = {}

    class _DummyProc:
        pass

    def fake_popen(*_a, **kwargs):
        captured.update(kwargs)
        return _DummyProc()

    monkeypatch.setattr(launcher.subprocess, "Popen", fake_popen)
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    launcher._spawn_api(settings, 8788)
    flags = int(captured.get("creationflags") or 0)
    assert flags & getattr(launcher.subprocess, "CREATE_NO_WINDOW", 0x08000000)


def test_controller_blocks_repeated_open_click_and_reports_message(tmp_path: Path, qapp):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    controller = pet_controller.PetController(settings, hotkey_spec="")
    controller._opening_web = True
    controller.open_site()
    assert controller._opening_web is True
    assert "正在启动" in controller.status

    controller._on_web_ready(False, "本地服务启动超时：查看日志")
    assert controller._opening_web is False
    assert "网页没打开" in controller.status
    assert "本地服务启动超时" in controller.status
    assert "旧网页" not in controller.status


def test_controller_open_worker_surfaces_launcher_error(tmp_path: Path, qapp, monkeypatch):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    controller = pet_controller.PetController(settings, hotkey_spec="")
    seen: list[tuple[bool, str]] = []
    monkeypatch.setattr(launcher, "ensure_api_running", lambda *_a, **_k: (False, "http://127.0.0.1:8788"))
    monkeypatch.setattr(launcher, "last_api_error", lambda _base: "本地服务没有启动")
    controller._webReady.connect(lambda ok, msg: seen.append((ok, msg)))
    controller._open_web_worker()
    assert seen == [(False, "本地服务没有启动")]


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(["pytest-startup"])
    yield app