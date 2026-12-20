"""Tests for the single-entry web launcher and SPA static serving."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from fastapi.testclient import TestClient

from classmate import launcher
from classmate.api_fast.app import create_app
from classmate.config import Settings
from classmate.core import Database


class _HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - stdlib hook name
        body = json.dumps({"status": "ok"}).encode("utf-8") if self.path == "/api/v1/health" else b"{}"
        self.send_response(200 if self.path == "/api/v1/health" else 404)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        return


def test_is_api_healthy_reads_health_probe():
    server = HTTPServer(("127.0.0.1", 0), _HealthHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        assert launcher.is_api_healthy(base) is True
        assert launcher.is_api_healthy(base + "/missing") is False
    finally:
        server.shutdown()
        server.server_close()


def test_build_web_url_encodes_run_and_time():
    assert launcher.build_web_url("http://127.0.0.1:8788") == "http://127.0.0.1:8788/"
    url = launcher.build_web_url("http://127.0.0.1:8788/", run_id="run 1", t=12.9)
    assert url == "http://127.0.0.1:8788/?run=run+1&t=12"
    assert launcher.build_web_url("http://127.0.0.1:8788", run_id="r", t=-5).endswith("?run=r&t=0")


def test_service_python_prefers_project_venv(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    exe = tmp_path / ".venv" / "Scripts" / "python.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("", encoding="utf-8")
    assert launcher._service_python(settings) == str(exe)


def test_ensure_api_reuses_healthy_process(monkeypatch):
    calls: list[int] = []
    monkeypatch.setattr(launcher, "is_api_healthy", lambda *_a, **_k: True)
    monkeypatch.setattr(launcher, "_spawn_api", lambda *_a, **_k: calls.append(1))
    ready, base = launcher.ensure_api_running(object(), port=9999)
    assert ready is True and base == "http://127.0.0.1:9999" and calls == []


def test_ensure_api_spawns_once_when_unhealthy(tmp_path: Path, monkeypatch):
    checks = iter([False, False, True])
    spawned: list[int] = []

    class _Proc:
        def poll(self):
            return None

    def fake_spawn(settings, port):
        spawned.append(port)
        return _Proc()

    monkeypatch.setattr(launcher, "is_api_healthy", lambda *_a, **_k: next(checks, True))
    monkeypatch.setattr(launcher, "_spawn_api", fake_spawn)
    ready, base = launcher.ensure_api_running(Settings(root=tmp_path), port=8899, wait_seconds=1)
    assert ready is True and base == "http://127.0.0.1:8899" and spawned == [8899]


def test_ensure_api_reports_spawn_failure(monkeypatch):
    monkeypatch.setattr(launcher, "is_api_healthy", lambda *_a, **_k: False)

    def boom(*_a, **_k):
        raise OSError("no python")

    monkeypatch.setattr(launcher, "_spawn_api", boom)
    ready, base = launcher.ensure_api_running(object(), port=8898)
    assert ready is False and base == "http://127.0.0.1:8898"


def test_open_web_uses_ready_api_and_browser(monkeypatch):
    opened: list[str] = []
    monkeypatch.setattr(launcher, "ensure_api_running", lambda *_a, **_k: (True, "http://127.0.0.1:8788"))
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url: opened.append(url) or True)
    assert launcher.open_web(object(), run_id="run_demo", t=65) is True
    assert opened == ["http://127.0.0.1:8788/?run=run_demo&t=65"]


def test_ensure_api_failure_includes_log_tail_and_cleans_pid(tmp_path: Path, monkeypatch):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    logs = settings.data_dir / "logs"
    logs.mkdir(parents=True)
    (logs / "api_fast.err.log").write_text("Traceback\nRuntimeError: port busy\n", encoding="utf-8")

    class _DeadProc:
        pid = 43210

        def poll(self):
            return 1

    monkeypatch.setattr(launcher, "is_api_healthy", lambda *_a, **_k: False)
    monkeypatch.setattr(launcher, "_spawn_api", lambda *_a, **_k: _DeadProc())
    ready, base = launcher.ensure_api_running(settings, port=8897, wait_seconds=0.5)
    assert ready is False
    error = launcher.last_api_error(base)
    assert "退出码 1" in error and "port busy" in error
    assert not (settings.data_dir / "run" / "api_fast.pid").exists()


def test_ensure_api_records_spawned_pid(tmp_path: Path, monkeypatch):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")

    class _Proc:
        pid = 43211

        def poll(self):
            return None

    checks = iter([False, False, True])
    monkeypatch.setattr(launcher, "is_api_healthy", lambda *_a, **_k: next(checks, True))
    monkeypatch.setattr(launcher, "_spawn_api", lambda *_a, **_k: _Proc())
    ready, _ = launcher.ensure_api_running(settings, port=8896, wait_seconds=1)
    assert ready is True
    assert (settings.data_dir / "run" / "api_fast.pid").read_text(encoding="utf-8") == "43211"


def test_ensure_api_does_not_duplicate_spawn_when_launch_lock_is_held(tmp_path: Path, monkeypatch):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    run_dir = settings.data_dir / "run"
    run_dir.mkdir(parents=True)
    (run_dir / "api_fast.lock").write_text("999", encoding="utf-8")
    spawned: list[int] = []
    monkeypatch.setattr(launcher, "is_api_healthy", lambda *_a, **_k: False)
    monkeypatch.setattr(launcher, "_spawn_api", lambda *_a, **_k: spawned.append(1))
    monkeypatch.setattr(launcher, "_LOCK_STALE_SECONDS", 9999.0)
    ready, base = launcher.ensure_api_running(settings, port=8895, wait_seconds=0.5)
    assert ready is False and spawned == []
    assert "另一个启动任务" in launcher.last_api_error(base)


def test_open_web_result_rejects_missing_build(tmp_path: Path, monkeypatch):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    called: list[int] = []
    monkeypatch.setattr(launcher, "ensure_api_running", lambda *_a, **_k: called.append(1) or (True, "http://127.0.0.1:8788"))
    result = launcher.open_web_result(settings)
    assert result.ok is False and "npm run build" in result.error and called == []


def test_open_web_result_surfaces_failure_reason(tmp_path: Path, monkeypatch):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    _make_dist(tmp_path)
    base = "http://127.0.0.1:8788"
    monkeypatch.setattr(launcher, "ensure_api_running", lambda *_a, **_k: (False, base))
    monkeypatch.setitem(launcher._ERRORS, base, "本地服务启动失败：port busy")
    result = launcher.open_web_result(settings)
    assert result.ok is False and "port busy" in result.error


def _make_dist(root: Path) -> None:
    dist = root / "web" / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><html><head></head><body><div id='root'></div></body></html>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log('ok')", encoding="utf-8")
    (root / "secret.txt").write_text("TOP-SECRET", encoding="utf-8")


def test_spa_is_served_with_injected_token_and_path_safety(tmp_path: Path):
    _make_dist(tmp_path)
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    db = Database.from_settings(settings)
    app = create_app(settings, db, token="tok-test-123", auto_import=False)
    with TestClient(app) as client:
        home = client.get("/")
        assert home.status_code == 200
        assert 'window.__CLASSMATE_TOKEN__="tok-test-123"' in home.text
        assert "<div id='root'></div>" in home.text
        assert home.headers["cache-control"] == "no-store"
        asset = client.get("/assets/app.js")
        assert asset.status_code == 200 and "console.log" in asset.text
        deep = client.get("/classroom?run=demo")
        assert deep.status_code == 200 and "__CLASSMATE_TOKEN__" in deep.text
        missing = client.get("/assets/missing.js")
        assert missing.status_code == 404
        api_missing = client.get("/api/v1/not-a-route", headers={"X-ClassMate-Token": "tok-test-123"})
        assert api_missing.status_code == 404 and api_missing.json()["error"]["code"] == "not_found"
        assert client.get("/api/v1/not-a-route").status_code == 401
        traversal = client.get("/..%2Fsecret.txt")
        assert "TOP-SECRET" not in traversal.text
        assert client.get("/assets/..%2F..%2Fsecret.txt").status_code in {404, 400}
        health = client.get("/api/v1/health")
        assert health.status_code == 200 and health.json()["status"] == "ok"


def test_spa_without_build_returns_actionable_404(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    db = Database.from_settings(settings)
    app = create_app(settings, db, token="tok", auto_import=False)
    with TestClient(app) as client:
        res = client.get("/")
        assert res.status_code == 404 and "npm run build" in res.json()["error"]["message"]