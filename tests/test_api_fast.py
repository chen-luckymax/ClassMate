"""B1 FastAPI boundary contract tests (auth, errors, jobs, SSE helpers, today)."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from classmate.api_fast.app import _event_stream, _resolve_after, _resolve_cursor, create_app
from classmate.config import Settings
from classmate.core import Database
from classmate.jobs import JobRepository
from classmate.library import patch_preferences

TOKEN = "test-token-123"


def _write(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(payload, str):
        path.write_text(payload, encoding="utf-8")
    else:
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


@pytest.fixture()
def app_ctx(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    data = settings.data_dir
    _write(tmp_path / "learner.json", {"name": "小测", "learned_concepts": [], "pitfalls_hit": []})
    run = data / "videos" / "run_api"
    _write(run / "timeline.json", {"title": "接口测试课", "duration": 100.0, "sections": []})
    _write(run / "run.json", {"status": "completed"})
    _write(run / "note.md", "# 笔记\n")
    _write(data / "pet_ui.json", {"size": 136, "dnd": False})
    db = Database(data / "classmate.db")
    app = create_app(settings, db, token=TOKEN, auto_import=True, sse_poll=0.02, sse_heartbeat=0.05)
    return app, db, settings


def _auth():
    return {"X-ClassMate-Token": TOKEN}


def test_health_without_token_has_request_id(app_ctx):
    app, _, _ = app_ctx
    with TestClient(app) as client:
        res = client.get("/api/v1/health", headers={"X-Request-ID": "req-test-1"})
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok" and body["db"]["ok"] is True and body["db"]["schema_version"] == Database.supported_version()
    assert body["worker"] == {"enabled": False, "running": False, "last_error": None}
    assert res.headers["x-request-id"] == "req-test-1"


def test_auth_envelope_and_error_envelope(app_ctx):
    app, _, _ = app_ctx
    with TestClient(app) as client:
        missing = client.get("/api/v1/jobs")
        assert missing.status_code == 401
        body = missing.json()
        assert set(body) == {"error"}
        assert body["error"]["code"] == "unauthorized"
        assert body["error"]["request_id"] == missing.headers["x-request-id"]
        assert client.get("/api/v1/jobs", headers={"X-ClassMate-Token": "bad"}).status_code == 401
        assert client.get("/api/v1/jobs", headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 200
        missing_job = client.get("/api/v1/jobs/nope", headers=_auth())
        assert missing_job.status_code == 404
        assert missing_job.json()["error"]["code"] == "job_not_found"
        bad_limit = client.get("/api/v1/jobs?limit=0", headers=_auth())
        assert bad_limit.status_code == 422
        assert bad_limit.json()["error"]["code"] == "validation_error"


def test_cors_only_loopback(app_ctx):
    app, _, _ = app_ctx
    with TestClient(app) as client:
        ok = client.get("/api/v1/health", headers={"Origin": "http://127.0.0.1:5173"})
        assert ok.status_code == 200
        assert ok.headers.get("access-control-allow-origin") == "http://127.0.0.1:5173"
        bad = client.get("/api/v1/health", headers={"Origin": "https://evil.example"})
        assert bad.status_code == 403
        assert bad.json()["error"]["code"] == "forbidden_origin"
        assert "access-control-allow-origin" not in {k.lower() for k in bad.headers}


def test_jobs_list_get_and_today_endpoints(app_ctx):
    app, db, _ = app_ctx
    with TestClient(app) as client:
        repo = JobRepository(db)
        job = repo.create("legacy_pipeline", {"source": "x"}, idempotency_key="api-1")
        listed = client.get("/api/v1/jobs?status=queued", headers=_auth())
        assert listed.status_code == 200 and listed.json()["jobs"][0]["id"] == job.id
        got = client.get(f"/api/v1/jobs/{job.id}", headers=_auth())
        assert got.status_code == 200 and got.json()["kind"] == "legacy_pipeline"
        assert got.json()["stages"] == []

        today = client.get("/api/v1/today", headers=_auth())
        assert today.status_code == 200
        data = today.json()
        assert data["continue"]["run_id"] == "run_api"
        assert client.get("/api/v1/courses", headers=_auth()).json()["courses"]
        note = client.get("/api/v1/notes/run_api", headers=_auth())
        assert note.status_code == 200 and "# 笔记" in note.json()["markdown"]
        assert client.get("/api/v1/notes/..%2Fetc", headers=_auth()).status_code in {400, 404}

        prefs = client.get("/api/v1/learner/preferences", headers=_auth())
        assert prefs.status_code == 200 and prefs.json()["size"] == 136
        patched = client.patch("/api/v1/learner/preferences", headers=_auth(), json={"dnd": True})
        assert patched.status_code == 200 and patched.json()["dnd"] is True
        bad = client.patch("/api/v1/learner/preferences", headers=_auth(), json={"dnd": "yes"})
        assert bad.status_code == 400 and bad.json()["error"]["code"] == "validation_error"

        ingestion = client.post("/api/v1/ingestions", headers=_auth(), json={"source": "https://b23.tv/x"})
        assert ingestion.status_code == 202
        assert ingestion.json()["kind"] == "ingestion"
        assert ingestion.json()["status"] == "queued"
        assert ingestion.headers["location"] == f"/api/v1/jobs/{ingestion.json()['id']}"


def test_openapi_and_sse_cursor_parsing(app_ctx):
    app, _, _ = app_ctx
    with TestClient(app) as client:
        assert client.get("/api/v1/openapi.json").status_code == 401
        spec = client.get("/api/v1/openapi.json", headers=_auth())
        assert spec.status_code == 200
        paths = spec.json()["paths"]
        for path in ("/api/v1/health", "/api/v1/jobs", "/api/v1/events", "/api/v1/today", "/api/v1/courses", "/api/v1/learner/preferences"):
            assert path in paths
        assert client.get("/api/v1/events?after=-1", headers=_auth()).status_code == 400
    assert _resolve_after("5", "9") == 5
    assert _resolve_after(None, "9") == 9
    assert _resolve_after(None, None) is None
    assert _resolve_after("", None) is None
    assert _resolve_after("0", None) == 0
    with pytest.raises(Exception):
        _resolve_after("abc", None)


def test_event_stream_delivers_ordered_events_and_resumes(app_ctx):
    app, db, _ = app_ctx

    class FakeRequest:
        def __init__(self):
            self.calls = 0

        async def is_disconnected(self):
            self.calls += 1
            return self.calls > 1

    async def collect(after: int) -> list[str]:
        chunks = []
        async for chunk in _event_stream(FakeRequest(), db, after=after, poll=0.01, heartbeat=0.05):
            chunks.append(chunk)
        return chunks

    with TestClient(app) as client:
        patch_preferences(app.state.settings, db, {"dnd": True})  # event 1
        patch_preferences(app.state.settings, db, {"sound": True})  # event 2
    with db.read() as conn:
        ids = [r[0] for r in conn.execute("SELECT id FROM events ORDER BY id").fetchall()]
    assert len(ids) >= 2

    first = asyncio.run(collect(ids[0] - 1))
    assert first[0].startswith("retry:")
    events = [json.loads(c.split("data: ", 1)[1]) for c in first if c.startswith("id:")]
    assert [e["id"] for e in events] == ids
    assert [e["id"] for e in events] == sorted(e["id"] for e in events)

    resumed = asyncio.run(collect(ids[0]))
    events2 = [json.loads(c.split("data: ", 1)[1]) for c in resumed if c.startswith("id:")]
    assert events2 and events2[0]["id"] == ids[1]


def test_sse_default_cursor_starts_at_latest_and_explicit_zero_replays(app_ctx):
    app, db, _ = app_ctx
    with TestClient(app) as client:
        patch_preferences(app.state.settings, db, {"dnd": True})
        patch_preferences(app.state.settings, db, {"sound": True})
    with db.read() as conn:
        max_id = conn.execute("SELECT MAX(id) FROM events").fetchone()[0]
    assert max_id >= 2
    assert _resolve_cursor(db, None, None) == max_id
    assert _resolve_cursor(db, "", "") == max_id
    assert _resolve_cursor(db, "0", None) == 0
    assert _resolve_cursor(db, None, str(max_id - 1)) == max_id - 1


def test_cors_preflight_and_500_use_envelope_and_headers(app_ctx):
    app, _, _ = app_ctx

    @app.get("/api/v1/boom")
    def boom():
        raise RuntimeError("boom")

    with TestClient(app, raise_server_exceptions=False) as client:
        evil_preflight = client.options(
            "/api/v1/jobs",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "X-ClassMate-Token",
                "X-Request-ID": "req-evil-preflight",
            },
        )
        assert evil_preflight.status_code == 403
        assert evil_preflight.headers["x-request-id"] == "req-evil-preflight"
        assert evil_preflight.json()["error"]["code"] == "forbidden_origin"
        assert evil_preflight.json()["error"]["request_id"] == "req-evil-preflight"
        assert "access-control-allow-origin" not in {k.lower() for k in evil_preflight.headers}

        ok_preflight = client.options(
            "/api/v1/jobs",
            headers={
                "Origin": "http://127.0.0.1:5173",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "X-ClassMate-Token",
            },
        )
        assert ok_preflight.status_code == 200
        assert ok_preflight.headers.get("access-control-allow-origin") == "http://127.0.0.1:5173"
        assert ok_preflight.headers.get("x-request-id")

        failed = client.get(
            "/api/v1/boom",
            headers={"Origin": "http://127.0.0.1:5173", "X-Request-ID": "req-boom-1", **_auth()},
        )
        assert failed.status_code == 500
        assert failed.headers.get("access-control-allow-origin") == "http://127.0.0.1:5173"
        assert failed.headers["x-request-id"] == "req-boom-1"
        body = failed.json()
        assert body["error"]["code"] == "internal_error"
        assert body["error"]["request_id"] == "req-boom-1"


def test_health_does_not_initialize_database(app_ctx, monkeypatch):
    app, _, _ = app_ctx
    with TestClient(app) as client:
        def fail_initialize(self):
            raise AssertionError("health must not initialize database")

        monkeypatch.setattr(Database, "initialize", fail_initialize)
        res = client.get("/api/v1/health")
    assert res.status_code == 200
    assert res.json()["db"]["schema_version"] == Database.supported_version()


def test_import_package_has_no_filesystem_side_effects(tmp_path: Path):
    repo = Path(__file__).resolve().parents[1]
    home = tmp_path / "home"
    env = os.environ.copy()
    env["CLASSMATE_HOME"] = str(home)
    env["CLASSMATE_DATA_DIR"] = str(home / "data")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("CLASSMATE_API_TOKEN", None)
    result = subprocess.run(
        [sys.executable, "-c", "import classmate.api_fast"],
        cwd=str(repo),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert not home.exists()


def test_token_is_loaded_lazily_on_startup(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    db = Database(settings.data_dir / "classmate.db")
    app = create_app(settings, db, token=None, auto_import=False)
    assert not settings.data_dir.exists()
    token_path = settings.data_dir / "api.token"
    with TestClient(app) as client:
        assert token_path.is_file()
        token = token_path.read_text(encoding="utf-8").strip()
        assert token
        assert client.get("/api/v1/health").status_code == 200
        assert client.get("/api/v1/jobs", headers={"X-ClassMate-Token": token}).status_code == 200


def test_audit_health_without_lifespan_creates_no_files(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    db = Database(settings.data_dir / "classmate.db")
    app = create_app(settings, db, token=None, auto_import=False)
    client = TestClient(app)
    res = client.get("/api/v1/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "degraded"
    assert body["db"] == {"ok": False, "schema_version": 0}
    assert not settings.data_dir.exists()


def test_audit_non_ascii_token_config_returns_401_not_500(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    db = Database(settings.data_dir / "classmate.db")
    app = create_app(settings, db, token="令牌-é", auto_import=False)
    client = TestClient(app)
    res = client.get("/api/v1/jobs", headers={"X-ClassMate-Token": "ascii-token"})
    assert res.status_code == 401
    assert res.json()["error"]["code"] == "unauthorized"


def test_audit_json_bodies_reject_nan_and_infinity(tmp_path: Path):
    from classmate.core import ValidationError, append_event

    db = Database(tmp_path / "db.sqlite")
    db.initialize()
    repo = JobRepository(db)
    with pytest.raises(ValidationError):
        repo.create("ingestion", payload={"v": float("nan")})
    with pytest.raises(ValidationError):
        repo.create("ingestion", payload={"v": float("inf")})
    with db.transaction() as conn:
        with pytest.raises(ValidationError):
            append_event(conn, "test.nan", "job", "1", {"v": float("nan")})