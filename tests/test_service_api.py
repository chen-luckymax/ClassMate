from __future__ import annotations

import json
import socket
from pathlib import Path

import httpx

from classmate import api
from classmate.client import ClassMateClient
from classmate.config import Settings
from classmate.service import TaskService


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_service_api_and_playhead_roundtrip(tmp_path: Path) -> None:
    data = tmp_path / "data"
    run = data / "videos" / "run_one"
    run.mkdir(parents=True)
    (run / "note.md").write_text("# 1.测试\n\n正文", encoding="utf-8")
    (run / "run.json").write_text(
        json.dumps({"run_id": "run_one", "status": "completed"}, ensure_ascii=False),
        encoding="utf-8",
    )
    (run / "timeline.json").write_text(
        json.dumps(
            {
                "run_id": "run_one",
                "title": "测试课",
                "duration": 100,
                "sections": [{"id": "s1", "start": 0, "end": 100}],
                "video_path": str(run / "video.mp4"),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (run / "video.mp4").write_bytes(b"0123456789" * 20)
    settings = Settings(data_dir=data, api_port=_free_port(), api_host="127.0.0.1")
    service = TaskService(settings)
    base = api.ensure_server(settings, service)
    assert base

    with ClassMateClient.from_settings(settings) as client:
        assert client.health()["ok"] is True
        assert client.list_runs()[0]["run_id"] == "run_one"
        note = client.get_note("run_one")
        assert "正文" in note["markdown"]
        state = client.set_playhead("run_one", 12.5, source="player", playing=True)
        assert state["t"] == 12.5
        assert state["source"] == "player"
        assert state["playing"] is True
        assert client.get_playhead("run_one")["t"] == 12.5

    token = api.load_api_token(settings)
    sig = api.media_signature(token, "run_one")
    response = httpx.get(f"{base}/media/run_one?t={sig}", headers={"Range": "bytes=0-9"}, timeout=5.0)
    assert response.status_code == 206
    assert response.content == b"0123456789"
    assert response.headers["content-range"].startswith("bytes 0-9/")

    # Without the signature the bytes are not served, and without a loopback
    # Origin no wildcard CORS header is handed out.
    denied = httpx.get(
        f"{base}/media/run_one",
        headers={"Range": "bytes=0-9", "Origin": "https://evil.example"},
        timeout=5.0,
    )
    assert denied.status_code == 403
    assert "access-control-allow-origin" not in denied.headers

    bad_range = httpx.get(f"{base}/media/run_one?t={sig}", headers={"Range": "bytes=abc-"}, timeout=5.0)
    assert bad_range.status_code == 400

    head = httpx.head(f"{base}/media/run_one", timeout=5.0)
    assert head.status_code == 403

    put_runs = httpx.put(
        f"{base}/runs",
        headers={"X-ClassMate-Token": token},
        json={"source": "https://example.com/x"},
        timeout=5.0,
    )
    assert put_runs.status_code == 405


def test_routes_are_a_table_with_no_fallthrough(tmp_path: Path, monkeypatch) -> None:
    """Route rows replace the old if-chains; a missed action must not fall back."""
    data = tmp_path / "data"
    run = data / "videos" / "run_one"
    run.mkdir(parents=True)
    (run / "run.json").write_text(
        json.dumps({"run_id": "run_one", "status": "completed"}, ensure_ascii=False),
        encoding="utf-8",
    )
    settings = Settings(data_dir=data, api_port=_free_port(), api_host="127.0.0.1")
    service = TaskService(settings)
    # ensure_server keeps one process-wide instance; a second test needs its own.
    monkeypatch.setattr(api, "_SERVER", None)
    base = api.ensure_server(settings, service)
    assert base
    token = api.load_api_token(settings)
    headers = {"X-ClassMate-Token": token}

    try:
        unknown_action = httpx.get(f"{base}/runs/run_one/nonsense", headers=headers, timeout=5.0)
        assert unknown_action.status_code == 404
        assert unknown_action.json()["error"] == "unknown run endpoint"

        unknown_path = httpx.get(f"{base}/nonsense", headers=headers, timeout=5.0)
        assert unknown_path.status_code == 404
        assert unknown_path.json()["error"] == "not found"

        # `POST /runs/<id>` must not be read as "start a run".
        post_to_run = httpx.post(
            f"{base}/runs/run_one", headers=headers, json={"source": "x"}, timeout=5.0
        )
        assert post_to_run.status_code == 404

        assert httpx.get(f"{base}/runs", timeout=5.0).status_code == 401
        assert httpx.post(f"{base}/runs", json={"source": "x"}, timeout=5.0).status_code == 401

        status = httpx.get(f"{base}/runs/run_one", headers=headers, timeout=5.0)
        assert status.status_code == 200
        assert status.json()["run_id"] == "run_one"
    finally:
        server = api._SERVER
        if server is not None:
            server.shutdown()
            server.server_close()
            api._SERVER = None


def test_service_rejects_path_traversal(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    service = TaskService(settings)
    try:
        service.get_note("../outside")
    except Exception as exc:
        assert "run_id" in str(exc)
    else:
        raise AssertionError("expected invalid run id to be rejected")


def test_practice_submit_endpoint(tmp_path: Path, monkeypatch) -> None:
    settings = Settings(
        root=tmp_path,
        data_dir=tmp_path / "data",
        api_port=_free_port(),
        api_host="127.0.0.1",
        profile_url="",
    )
    service = TaskService(settings)
    monkeypatch.setattr(api, "_SERVER", None)
    base = api.ensure_server(settings, service)
    assert base
    token = api.load_api_token(settings)
    headers = {"X-ClassMate-Token": token}

    try:
        denied = httpx.post(f"{base}/practice/submit", json={"code": "x"}, timeout=10.0)
        assert denied.status_code == 401

        # A non-whitelisted import is refused before execution, so this does not
        # depend on a Go toolchain being installed.
        blocked_code = 'package main\nimport "os"\nfunc main() { os.Exit(0) }\n'
        resp = httpx.post(
            f"{base}/practice/submit",
            headers=headers,
            json={"code": blocked_code, "question": "用 os 的题", "language": "go"},
            timeout=10.0,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert data["verdict"] == "blocked"
        assert data["correct"] is None
        assert data["pitfall_recorded"] is False
        assert data["submission_id"] > 0
        assert data["exercise_key"]

        history = httpx.get(
            f"{base}/practice/history",
            headers=headers,
            params={"exercise_key": data["exercise_key"]},
            timeout=10.0,
        )
        assert history.status_code == 200
        rows = history.json()["submissions"]
        assert len(rows) >= 1
        assert rows[0]["verdict"] == "blocked"

        empty = httpx.post(
            f"{base}/practice/submit", headers=headers, json={"code": "   "}, timeout=10.0
        )
        assert empty.status_code == 400

        unknown = httpx.post(
            f"{base}/practice/nope", headers=headers, json={}, timeout=10.0
        )
        assert unknown.status_code == 404
    finally:
        server = api._SERVER
        if server is not None:
            server.shutdown()
            server.server_close()
            api._SERVER = None
