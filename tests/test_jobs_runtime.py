"""B2 step 3: ingestion jobs run on the durable worker runtime."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient

from classmate.api_fast.app import create_app
from classmate.config import Settings
from classmate.core import Database
from classmate.ingestion import create_ingestion_job
from classmate.jobs import (
    JOB_STATUS_FAILED,
    JOB_STATUS_SUCCEEDED,
    WorkerRuntime,
    build_ingestion_worker,
)

TOKEN = "runtime-token"


def _runtime_env(tmp_path: Path) -> tuple[Settings, Database]:
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    db = Database(settings.data_dir / "classmate.db")
    db.initialize()
    return settings, db


def _wait_job(client: TestClient, job_id: str, timeout: float = 5.0) -> dict:
    deadline = time.time() + timeout
    last: dict | None = None
    while time.time() < deadline:
        response = client.get(f"/api/v1/jobs/{job_id}", headers={"X-ClassMate-Token": TOKEN})
        assert response.status_code == 200
        last = response.json()
        if last["status"] in {"succeeded", "failed", "cancelled"}:
            return last
        time.sleep(0.05)
    raise AssertionError(f"job did not finish: {last}")


def test_build_ingestion_worker_maps_stages_and_result(tmp_path: Path):
    settings, db = _runtime_env(tmp_path)
    seen: list[dict] = []

    def runner(payload: dict, progress) -> dict:
        seen.append(payload)
        progress("读取视频和字幕", 0.03)
        progress("抽到 3 张候选帧，开始审核", 0.28)
        progress("生成整课紧凑笔记", 0.62)
        progress("汇总笔记与质检报告", 0.93)
        progress("完成", 1.0)
        return {"ok": True, "run_id": "run_demo", "status": "completed"}

    job = create_ingestion_job(
        db,
        source="https://www.bilibili.com/video/BV14Cetz4E43",
        mode="run",
        idempotency_key="runtime-1",
    )
    worker = build_ingestion_worker(db, settings, runner=runner, worker_id="runtime-worker")
    finished = worker.run_once()
    assert finished is not None and finished.id == job.id
    assert finished.status == JOB_STATUS_SUCCEEDED
    assert finished.result == {"ok": True, "run_id": "run_demo", "status": "completed"}
    assert seen == [{"source": "https://www.bilibili.com/video/BV14Cetz4E43", "mode": "run"}]
    assert [stage.name for stage in finished.stages] == [
        "prepare_source",
        "review_frames",
        "generate_note",
        "finalize",
    ]
    assert all(stage.status == "succeeded" for stage in finished.stages)
    assert finished.progress == 1.0


def test_worker_runtime_thread_processes_jobs_and_survives_failure(tmp_path: Path):
    settings, db = _runtime_env(tmp_path)

    def runner(payload: dict, progress) -> dict:
        source = payload["source"]
        if "bad" in source:
            progress("读取视频和字幕", 0.03)
            raise RuntimeError("legacy boom")
        progress("读取视频和字幕", 0.03)
        progress("完成", 1.0)
        return {"ok": True, "run_id": "good", "status": "completed"}

    bad = create_ingestion_job(db, source="bad.mp4", mode="run")
    good = create_ingestion_job(db, source="good.mp4", mode="run")
    runtime = WorkerRuntime(
        db,
        settings,
        runner=runner,
        worker_id="thread-worker",
        poll_interval=0.02,
        renew_interval=0.05,
    )
    runtime.start()
    try:
        deadline = time.time() + 5.0
        while time.time() < deadline:
            bad_now = runtime.worker.repo.get(bad.id)
            good_now = runtime.worker.repo.get(good.id)
            if bad_now.status == JOB_STATUS_FAILED and good_now.status == JOB_STATUS_SUCCEEDED:
                break
            time.sleep(0.03)
        else:
            raise AssertionError("runtime did not finish both jobs")
        assert runtime.is_running
        assert good_now.result == {"ok": True, "run_id": "good", "status": "completed"}
        assert bad_now.error["message"] == "legacy boom"
    finally:
        runtime.stop(timeout=5.0)
    assert not runtime.is_running
    # The queued job order is deterministic (created_at/id), but the good job
    # must run even when the first one fails.
    assert good_now.status == JOB_STATUS_SUCCEEDED


def test_api_lifespan_starts_and_stops_ingestion_worker(tmp_path: Path):
    settings, db = _runtime_env(tmp_path)

    def runner(payload: dict, progress) -> dict:
        progress("读取视频和字幕", 0.03)
        progress("抽到候选帧，开始审核", 0.28)
        progress("生成整课紧凑笔记", 0.62)
        progress("汇总笔记与质检报告", 0.93)
        progress("完成", 1.0)
        return {"ok": True, "run_id": "api-run", "status": "completed", "source": payload["source"]}

    app = create_app(
        settings,
        db,
        token=TOKEN,
        auto_import=False,
        worker_enabled=True,
        worker_runner=runner,
        worker_poll_interval=0.02,
    )
    with TestClient(app) as client:
        assert app.state.worker is not None and app.state.worker.is_running
        health = client.get("/api/v1/health").json()
        assert health["status"] == "ok"
        assert health["worker"]["enabled"] is True and health["worker"]["running"] is True
        response = client.post(
            "/api/v1/ingestions",
            headers={"X-ClassMate-Token": TOKEN, "Idempotency-Key": "api-runtime-1"},
            json={"source": "https://www.bilibili.com/video/BV14Cetz4E43", "mode": "run"},
        )
        assert response.status_code == 202
        job_id = response.json()["id"]
        finished = _wait_job(client, job_id)
        assert finished["status"] == "succeeded"
        assert finished["result"]["run_id"] == "api-run"
        assert [s["name"] for s in finished["stages"]] == [
            "prepare_source",
            "review_frames",
            "generate_note",
            "finalize",
        ]
    assert app.state.worker is None


def test_worker_runtime_stop_cancels_active_job_and_stops_heartbeat(tmp_path: Path):
    settings, db = _runtime_env(tmp_path)
    started = threading.Event()
    release = threading.Event()

    def runner(payload: dict, progress) -> dict:
        progress("读取视频和字幕", 0.03)
        started.set()
        release.wait(5.0)
        return {"ok": True}

    job = create_ingestion_job(db, source="blocked.mp4", mode="run")
    runtime = WorkerRuntime(
        db,
        settings,
        runner=runner,
        worker_id="stop-worker",
        poll_interval=0.02,
        lease_seconds=1,
        renew_interval=0.05,
    )
    runtime.start()
    try:
        assert started.wait(2.0)
        time.sleep(0.1)
        stopped = runtime.stop(timeout=0.2)
        assert stopped is False
        assert runtime.is_running
        with db.read() as conn:
            row = conn.execute(
                "SELECT cancel_requested, lease_expires_at FROM jobs WHERE id = ?", (job.id,)
            ).fetchone()
            assert row["cancel_requested"] == 1
            lease_after_stop = row["lease_expires_at"]
        time.sleep(0.2)
        with db.read() as conn:
            assert conn.execute(
                "SELECT lease_expires_at FROM jobs WHERE id = ?", (job.id,)
            ).fetchone()[0] == lease_after_stop
        release.set()
        deadline = time.time() + 5.0
        while time.time() < deadline and runtime.is_running:
            time.sleep(0.03)
        assert not runtime.is_running
        final = runtime.worker.repo.get(job.id)
        assert final.status == "cancelled"
        assert final.cancel_requested is True
    finally:
        release.set()
        runtime.stop(timeout=5.0)


def test_worker_run_once_stop_check_skips_claim(tmp_path: Path):
    settings, db = _runtime_env(tmp_path)
    job = create_ingestion_job(db, source="queued.mp4", mode="run")
    runtime = WorkerRuntime(db, settings, runner=lambda payload, progress: {"ok": True})
    assert runtime.worker.run_once(stop_check=lambda: True) is None
    assert runtime.worker.repo.get(job.id).status == "queued"


def test_runtime_health_defaults_ok(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    db = Database(settings.data_dir / "classmate.db")
    db.initialize()
    app = create_app(settings, db, token="runtime-token", auto_import=False)
    with TestClient(app) as client:
        body = client.get("/api/v1/health").json()
    assert body["status"] == "ok"
    assert body["worker"] == {"enabled": False, "running": False, "last_error": None}


def test_default_runner_calls_task_service_for_run_and_quick(tmp_path: Path, monkeypatch):
    import classmate.service as service_module

    settings, db = _runtime_env(tmp_path)
    calls: list[tuple[str, dict]] = []

    class FakeTaskService:
        def __init__(self, active_settings):
            assert active_settings is settings

        def start_run(self, source, **kwargs):
            calls.append(("run", {"source": source, **kwargs}))
            kwargs["progress"]("读取视频和字幕", 0.03)
            kwargs["progress"]("完成", 1.0)
            return {"ok": True, "run_id": kwargs.get("run_id"), "status": "completed"}

        def start_quick(self, source, **kwargs):
            calls.append(("quick", {"source": source, **kwargs}))
            kwargs["progress"]("读取视频和字幕", 0.03)
            kwargs["progress"]("完成", 1.0)
            return {"ok": True, "run_id": kwargs.get("run_id"), "status": "completed"}

    monkeypatch.setattr(service_module, "TaskService", FakeTaskService)
    worker = build_ingestion_worker(db, settings, worker_id="default-runner")
    run_job = create_ingestion_job(db, source="https://www.bilibili.com/video/BV14Cetz4E43", mode="run")
    quick_job = create_ingestion_job(db, source="lesson.mp4", mode="quick")
    first = worker.run_once()
    second = worker.run_once()
    assert first is not None and first.id == run_job.id
    assert second is not None and second.id == quick_job.id
    assert [call[0] for call in calls] == ["run", "quick"]
    assert calls[0][1]["background"] is False
    assert calls[1][1]["source"] == "lesson.mp4"
    assert calls[1][1]["start"] == "00:00" and calls[1][1]["minutes"] == 3
    assert calls[1][1]["background"] is False


def test_default_create_app_does_not_start_worker(tmp_path: Path):
    settings, db = _runtime_env(tmp_path)
    app = create_app(settings, db, token=TOKEN, auto_import=False)
    with TestClient(app) as client:
        assert app.state.worker is None
        response = client.get("/api/v1/health")
        assert response.status_code == 200