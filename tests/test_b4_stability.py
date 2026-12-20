"""B4 stability drills: locks, worker crash recovery, backup restore, SSE, logs, contract."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from classmate.api_fast import create_app
from classmate.api_fast.app import _event_stream
from classmate.config import Settings
from classmate.core import Database, StorageError, append_event, list_events
from classmate.jobs import JobRepository, JobWorker
from classmate.observability import JsonLineFormatter

ROOT = Path(__file__).resolve().parent.parent
TOKEN = "b4-test-token"


def _load_script(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _db(tmp_path: Path, *, busy_timeout_ms: int = 5000) -> Database:
    database = Database(tmp_path / "classmate.db", busy_timeout_ms=busy_timeout_ms, timeout=0.2)
    database.initialize()
    return database


def test_b4_openapi_snapshot_matches_live_contract():
    snapshot_path = ROOT / "web" / "src" / "shared" / "api" / "generated" / "openapi.json"
    snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
    app = create_app(Settings(root=ROOT, data_dir=ROOT / "data"), token="openapi-export", auto_import=False)
    live = app.openapi()
    assert live == snapshot, "OpenAPI 快照与当前路由不一致，请运行 scripts/export_openapi.py 并重新生成前端类型"
    paths = live["paths"]
    for path in (
        "/api/v1/health",
        "/api/v1/jobs",
        "/api/v1/events",
        "/api/v1/today",
        "/api/v1/courses",
        "/api/v1/notes/{media_id}",
        "/api/v1/learner/preferences",
        "/api/v1/learner/signals",
        "/api/v1/explanations",
        "/api/v1/explanations/stream",
    ):
        assert path in paths
    assert "ErrorEnvelope" in live["components"]["schemas"]


def test_b4_db_lock_contention_and_busy_error(tmp_path: Path):
    database = _db(tmp_path, busy_timeout_ms=60)
    holder = database.connect()
    holder.execute("BEGIN IMMEDIATE")
    holder.execute(
        "INSERT INTO sources (id, source_key, title, created_at, updated_at) VALUES (?,?,?,?,?)",
        ("held", "held-key", "持锁写入", "now", "now"),
    )
    try:
        with pytest.raises(StorageError) as excinfo:
            with database.transaction() as conn:
                conn.execute(
                    "INSERT INTO sources (id, source_key, title, created_at, updated_at) VALUES (?,?,?,?,?)",
                    ("blocked", "blocked-key", "拿不到锁", "now", "now"),
                )
        error = excinfo.value
        assert error.code == "storage_busy"
        assert error.status_code == 503
        assert "繁忙" in error.message
        # The failed transaction rolled back instead of leaving a partial write.
        with database.read() as conn:
            assert conn.execute("SELECT COUNT(*) FROM sources WHERE id='blocked'").fetchone()[0] == 0
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    with database.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM sources WHERE id='held'").fetchone()[0] == 0

    # Concurrent writers with the normal busy timeout must all land cleanly.
    database2 = _db(tmp_path / "concurrent", busy_timeout_ms=5000)
    errors: list[BaseException] = []

    def writer(index: int):
        try:
            for round_no in range(5):
                with database2.transaction() as conn:
                    key = f"w{index}-{round_no}"
                    conn.execute(
                        "INSERT INTO sources (id, source_key, title, created_at, updated_at) VALUES (?,?,?,?,?)",
                        (key, key, key, "now", "now"),
                    )
                    append_event(conn, "b4.concurrent", "source", key, {"round": round_no})
        except BaseException as exc:  # pragma: no cover - assertion message below
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(i,)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    assert not errors
    with database2.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 20
        assert conn.execute("SELECT COUNT(*) FROM events WHERE type='b4.concurrent'").fetchone()[0] == 20


def test_b4_api_maps_db_busy_to_503_envelope(tmp_path: Path):
    database = Database(tmp_path / "api.sqlite3", busy_timeout_ms=50, timeout=0.1)
    app = create_app(Settings(root=tmp_path, data_dir=tmp_path / "data"), database, token=TOKEN, auto_import=False)
    with TestClient(app) as client:
        database.initialize()

        @app.get("/api/v1/busy-probe")
        def busy_probe():
            with database.transaction() as conn:
                conn.execute(
                    "INSERT INTO sources (id, source_key, title, created_at, updated_at) VALUES (?,?,?,?,?)",
                    ("x", "x", "x", "now", "now"),
                )
            return {"ok": True}

        holder = database.connect()
        holder.execute("BEGIN IMMEDIATE")
        try:
            response = client.get("/api/v1/busy-probe", headers={"X-ClassMate-Token": TOKEN})
        finally:
            holder.execute("ROLLBACK")
            holder.close()
    assert response.status_code == 503
    error = response.json()["error"]
    assert error["code"] == "storage_busy"
    assert error["request_id"] == response.headers["x-request-id"]


def test_b4_worker_crash_reclaims_expired_lease_and_finishes(tmp_path: Path):
    database = _db(tmp_path)
    repo = JobRepository(database)
    job = repo.create("ingestion", {"source": "crash-test"}, max_attempts=3)

    def crashing(ctx):
        ctx.start_stage("download", message="开始下载")
        raise SystemExit("simulated hard crash")

    worker_a = JobWorker(database, {"ingestion": crashing}, worker_id="worker-a", lease_seconds=0.05, poll_interval=0.01)
    with pytest.raises(SystemExit):
        worker_a.run_once()
    after_crash = repo.get(job.id)
    assert after_crash.status == "running"
    assert after_crash.attempt == 1
    assert after_crash.worker_id == "worker-a"
    assert after_crash.stages[-1].status == "running"

    time.sleep(0.08)
    seen: list[str] = []

    def recovering(ctx):
        seen.append(ctx.worker_id)
        with ctx.stage("download", message="接管下载") as stage:
            ctx.update_stage_progress(1.0, message="完成")
            return {"recovered": True, "stage": stage.name}

    worker_b = JobWorker(database, {"ingestion": recovering}, worker_id="worker-b", lease_seconds=30, poll_interval=0.01)
    result = worker_b.run_once()
    assert result is not None and result.id == job.id
    final = repo.get(job.id)
    assert seen == ["worker-b"]
    assert final.status == "succeeded"
    assert final.attempt == 2
    assert final.worker_id == ""  # terminal jobs drop lease ownership
    assert final.result == {"recovered": True, "stage": "download"}
    assert [stage.status for stage in final.stages] == ["failed", "succeeded"]
    assert final.stages[0].error and final.stages[0].error.get("code") == "lease_expired"
    with database.read() as conn:
        events = list_events(conn, after=0, limit=100)
    reclaimed = [e for e in events if e["type"] == "job.updated" and e["payload"].get("action") == "reclaimed"]
    assert reclaimed and reclaimed[0]["payload"].get("previous_status") == "running"
    assert reclaimed[0]["payload"].get("worker_id") == "worker-b"
    assert reclaimed[0]["payload"].get("attempt") == 2


def test_b4_worker_renews_lease_while_handler_is_busy(tmp_path: Path, monkeypatch):
    database = _db(tmp_path)
    repo = JobRepository(database)
    job = repo.create("ingestion", {"source": "long"}, max_attempts=3)
    renewals: list[str] = []
    original = repo.renew_lease

    def spy(job_id, worker_id, lease_seconds=60, *, attempt=None):
        renewals.append(job_id)
        return original(job_id, worker_id, lease_seconds, attempt=attempt)

    monkeypatch.setattr(repo, "renew_lease", spy)

    def slow(ctx):
        time.sleep(0.8)
        return {"ok": True}

    worker = JobWorker(database, {"ingestion": slow}, worker_id="worker-long", lease_seconds=0.9, poll_interval=0.01, repository=repo)
    result = worker.run_once()
    assert result is not None and result.status == "succeeded"
    assert renewals == [job.id]


def test_b4_backup_restore_drill_and_failure_paths(tmp_path: Path, monkeypatch):
    database = _db(tmp_path / "live")
    with database.transaction() as conn:
        conn.execute(
            "INSERT INTO sources (id, source_key, title, created_at, updated_at) VALUES (?,?,?,?,?)",
            ("s1", "k1", "备份里的数据", "now", "now"),
        )
    backup = database.backup_to(tmp_path / "snapshots" / "snap.sqlite3")
    assert database.validate_backup(backup) == Database.supported_version()
    with database.transaction() as conn:
        conn.execute(
            "INSERT INTO sources (id, source_key, title, created_at, updated_at) VALUES (?,?,?,?,?)",
            ("s2", "k2", "备份之后的数据", "now", "now"),
        )
    database.restore_from(backup)
    with database.read() as conn:
        titles = [row[0] for row in conn.execute("SELECT title FROM sources ORDER BY id").fetchall()]
    assert titles == ["备份里的数据"]

    corrupt = tmp_path / "corrupt.sqlite3"
    corrupt.write_bytes(b"not a sqlite database")
    with pytest.raises(StorageError) as excinfo:
        database.restore_from(corrupt)
    assert excinfo.value.code == "backup_corrupt"
    with database.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 1

    newer = tmp_path / "newer.sqlite3"
    newer_db = Database(newer)
    newer_db.initialize()
    conn = sqlite3.connect(newer)
    conn.execute(f"PRAGMA user_version = {Database.supported_version() + 1}")
    conn.commit()
    conn.close()
    from classmate.core.errors import SchemaVersionError

    with pytest.raises(SchemaVersionError):
        database.validate_backup(newer)
    with pytest.raises(SchemaVersionError):
        database.restore_from(newer)

    def disk_full_replace(src, dst):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("classmate.core.db.os.replace", disk_full_replace)
    with pytest.raises(StorageError) as backup_error:
        database.backup_to(tmp_path / "full" / "full.sqlite3")
    assert backup_error.value.code == "backup_failed"
    assert not list((tmp_path / "full").glob(".*.tmp"))
    monkeypatch.undo()

    # The drill script wraps the same primitives and reports missing/corrupt states cleanly.
    backup_check = _load_script("backup_check")
    good_report = backup_check.run_drill(backup, tmp_path / "drill")
    assert good_report["ok"] is True
    assert good_report["table_counts"]["sources"] == 1
    missing_report = backup_check.run_drill(tmp_path / "missing.sqlite3", tmp_path / "drill-missing")
    assert missing_report["ok"] is False and missing_report["errors"]


def test_b4_sse_high_volume_reconnect_resumes_without_gaps(tmp_path: Path):
    database = _db(tmp_path)
    with database.transaction() as conn:
        for i in range(460):
            append_event(conn, "b4.bulk", "bulk", str(i), {"i": i})
    with database.read() as conn:
        all_ids = [int(row[0]) for row in conn.execute("SELECT id FROM events ORDER BY id").fetchall()]
    assert len(all_ids) == 460

    class FakeRequest:
        def __init__(self):
            self.calls = 0

        async def is_disconnected(self):
            self.calls += 1
            return self.calls > 1

    async def collect(after: int) -> list[dict]:
        chunks = []
        async for chunk in _event_stream(FakeRequest(), database, after=after, poll=0.001, heartbeat=0.01):
            chunks.append(chunk)
        events = []
        for chunk in chunks:
            if chunk.startswith("id:"):
                payload = [line[6:] for line in chunk.splitlines() if line.startswith("data: ")][0]
                events.append(json.loads(payload))
        return events

    collected: list[dict] = []
    cursor = 0
    for _ in range(6):
        batch = asyncio.run(collect(cursor))
        if not batch:
            break
        collected.extend(batch)
        cursor = batch[-1]["id"]
        if cursor >= all_ids[-1]:
            break
    assert [e["id"] for e in collected] == all_ids
    assert len({e["id"] for e in collected}) == len(all_ids)


def test_b4_sse_soak_summary_and_health_probe(tmp_path: Path):
    sse_soak = _load_script("sse_soak")
    report = {"received_total": 3, "received_signals": 2, "_signal_ids": [2, 3], "connections": 2, "reconnects": 1, "heartbeats": 1}
    summary = sse_soak.summarize_soak(
        planned_seconds=60.0,
        actual_seconds=60.0,
        posted=2,
        report=report,
        expected_ids=[2, 3],
        completed=True,
        health_ok=True,
        rss_start_mb=50.0,
        rss_end_mb=55.0,
        max_rss_growth_mb=120.0,
        errors=[],
    )
    assert summary["ok"] is True
    assert summary["reconnects"] == 1
    broken = dict(report, _signal_ids=[2], duplicates=1, gaps=1, stream_errors=1)
    bad = sse_soak.summarize_soak(
        planned_seconds=60.0,
        actual_seconds=30.0,
        posted=2,
        report=broken,
        expected_ids=[2, 3],
        completed=False,
        health_ok=False,
        rss_start_mb=50.0,
        rss_end_mb=500.0,
        max_rss_growth_mb=120.0,
        errors=[],
    )
    assert bad["ok"] is False
    assert any("缺失学习事件" in e for e in bad["errors"])
    assert any("重复事件" in e for e in bad["errors"])
    assert any("未完整跑满" in e for e in bad["errors"])

    soak = _load_script("soak_check")

    class Handler(BaseHTTPRequestHandler):
        payload = b"{}"

        def do_GET(self):
            body = self.payload
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/api/v1/health"
    try:
        Handler.payload = json.dumps({"status": "ok", "db": {"ok": True}}).encode()
        assert soak._web_health(url) is True
        Handler.payload = json.dumps({"status": "degraded", "db": {"ok": False}}).encode()
        assert soak._web_health(url) is False
        Handler.payload = b"ok"
        assert soak._web_health(url) is True
    finally:
        server.shutdown()
        server.server_close()


def test_b4_structured_request_logging(caplog, tmp_path: Path):
    formatter = JsonLineFormatter()
    record = logging.LogRecord("classmate.api_fast", logging.INFO, __file__, 10, "request completed", (), None)
    record.event = "http_request"
    record.request_id = "req_abc"
    record.status = 200
    line = json.loads(formatter.format(record))
    assert line["message"] == "request completed"
    assert line["event"] == "http_request" and line["request_id"] == "req_abc" and line["status"] == 200

    app = create_app(Settings(root=tmp_path, data_dir=tmp_path / "data"), token=TOKEN, auto_import=False)
    with caplog.at_level(logging.INFO, logger="classmate.api_fast"):
        with TestClient(app) as client:
            response = client.get("/api/v1/health", headers={"X-Request-ID": "req-http-log"})
    assert response.status_code == 200
    records = [r for r in caplog.records if getattr(r, "event", "") == "http_request"]
    assert records
    assert records[-1].request_id == "req-http-log"
    assert records[-1].status == 200
    assert records[-1].path == "/api/v1/health"