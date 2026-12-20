"""B2 ingestion API + fake-runner pipeline contract tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from classmate.api_fast.app import create_app
from classmate.config import Settings
from classmate.core import Database
from classmate.ingestion import INGESTION_JOB_KIND, create_ingestion_job
from classmate.jobs import JobRepository, JobWorker, LegacyPipelineAdapter

TOKEN = "test-token-123"


def _write(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(payload, str):
        path.write_text(payload, encoding="utf-8")
    else:
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


@pytest.fixture()
def ingestion_ctx(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    _write(tmp_path / "learner.json", {"name": "小测", "learned_concepts": [], "pitfalls_hit": []})
    _write(settings.data_dir / "pet_ui.json", {"size": 136, "dnd": False})
    db = Database(settings.data_dir / "classmate.db")
    app = create_app(settings, db, token=TOKEN, auto_import=False, sse_poll=0.02, sse_heartbeat=0.05)
    return app, db, settings


def _auth():
    return {"X-ClassMate-Token": TOKEN}


def test_ingestion_post_returns_202_and_creates_queued_job(ingestion_ctx):
    app, db, _ = ingestion_ctx
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/ingestions",
            headers=_auth(),
            json={"source": "  https://www.bilibili.com/video/BV1xx?p=2  ", "mode": "quick"},
        )
    assert res.status_code == 202
    body = res.json()
    assert body["kind"] == INGESTION_JOB_KIND
    assert body["status"] == "queued"
    assert body["payload"] == {"source": "https://www.bilibili.com/video/BV1xx?p=2", "mode": "quick"}
    assert res.headers["location"] == f"/api/v1/jobs/{body['id']}"
    job = JobRepository(db).get(body["id"])
    assert job.id == body["id"]
    with db.read() as conn:
        events = [r[0] for r in conn.execute("SELECT type FROM events ORDER BY id").fetchall()]
    assert events == ["job.created"]


def test_ingestion_accepts_general_scenario_and_rejects_unknown(ingestion_ctx):
    app, db, _ = ingestion_ctx
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/ingestions",
            headers=_auth(),
            json={
                "source": "https://www.bilibili.com/video/BVaccounting",
                "mode": "run",
                "scenario": "general",
            },
        )
        bad = client.post(
            "/api/v1/ingestions",
            headers=_auth(),
            json={"source": "https://www.bilibili.com/video/BVx", "scenario": "history"},
        )
    assert res.status_code == 202
    assert res.json()["payload"] == {
        "source": "https://www.bilibili.com/video/BVaccounting",
        "mode": "run",
        "scenario": "general",
    }
    assert bad.status_code == 422


def test_ingestion_idempotency_header_body_and_conflict(ingestion_ctx):
    app, db, _ = ingestion_ctx
    payload = {"source": "https://youtu.be/abc", "mode": "run"}
    with TestClient(app) as client:
        first = client.post(
            "/api/v1/ingestions",
            headers={**_auth(), "Idempotency-Key": "course:video-1"},
            json=payload,
        )
        second = client.post(
            "/api/v1/ingestions",
            headers={**_auth(), "Idempotency-Key": "course:video-1"},
            json=payload,
        )
        assert first.status_code == 202 and second.status_code == 202
        assert second.json()["id"] == first.json()["id"]
        # Body-only key and matching header both resolve to the same job.
        body_key = client.post(
            "/api/v1/ingestions",
            headers=_auth(),
            json={**payload, "idempotency_key": "course:video-1"},
        )
        assert body_key.status_code == 202 and body_key.json()["id"] == first.json()["id"]
        both = client.post(
            "/api/v1/ingestions",
            headers={**_auth(), "Idempotency-Key": "course:video-1"},
            json={**payload, "idempotency_key": "course:video-1"},
        )
        assert both.status_code == 202 and both.json()["id"] == first.json()["id"]

        mismatch = client.post(
            "/api/v1/ingestions",
            headers={**_auth(), "Idempotency-Key": "one"},
            json={**payload, "idempotency_key": "two"},
        )
        assert mismatch.status_code == 400
        assert mismatch.json()["error"]["code"] == "validation_error"

        reused = client.post(
            "/api/v1/ingestions",
            headers={**_auth(), "Idempotency-Key": "course:video-1"},
            json={"source": "https://youtu.be/DIFFERENT", "mode": "run"},
        )
        assert reused.status_code == 409
        assert reused.json()["error"]["code"] == "idempotency_conflict"
    repo = JobRepository(db)
    assert len(repo.list(limit=100)) == 1
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM events WHERE type='job.created'").fetchone()[0] == 1


def test_ingestion_validation_rejects_bad_inputs(ingestion_ctx):
    app, _, _ = ingestion_ctx
    with TestClient(app) as client:
        assert client.post("/api/v1/ingestions", headers=_auth(), json={}).status_code == 422
        assert client.post("/api/v1/ingestions", headers=_auth(), json={"source": ""}).status_code == 422
        blank = client.post("/api/v1/ingestions", headers=_auth(), json={"source": "   "})
        assert blank.status_code == 400 and blank.json()["error"]["code"] == "validation_error"
        ctrl = client.post(
            "/api/v1/ingestions",
            headers=_auth(),
            json={"source": "a" + chr(10) + "b"},
        )
        assert ctrl.status_code == 400 and ctrl.json()["error"]["code"] == "validation_error"
        too_long = client.post(
            "/api/v1/ingestions", headers=_auth(), json={"source": "x" * 2100}
        )
        assert too_long.status_code == 422
        bad_mode = client.post(
            "/api/v1/ingestions", headers=_auth(), json={"source": "abc", "mode": "hack"}
        )
        assert bad_mode.status_code == 422
        bad_key = client.post(
            "/api/v1/ingestions",
            headers=_auth(),
            json={"source": "abc", "idempotency_key": "k" * 130},
        )
        assert bad_key.status_code == 422
        ctrl_key = client.post(
            "/api/v1/ingestions",
            headers={**_auth(), "Idempotency-Key": "bad" + chr(10) + "key"},
            json={"source": "abc"},
        )
        assert ctrl_key.status_code == 400


def test_create_ingestion_job_direct_validation(tmp_path: Path):
    from classmate.core import ValidationError

    db = Database(tmp_path / "direct.db")
    db.initialize()
    with pytest.raises(ValidationError):
        create_ingestion_job(db, source="https://x", mode="bogus")
    with pytest.raises(ValidationError):
        create_ingestion_job(db, source="  ")
    job = create_ingestion_job(db, source="  https://b23.tv/x  ", mode="run")
    assert job.kind == INGESTION_JOB_KIND
    assert job.payload == {"source": "https://b23.tv/x", "mode": "run"}
    with pytest.raises(ValidationError):
        create_ingestion_job(db, source="https://x", scenario="nonsense")
    general = create_ingestion_job(db, source="https://x", mode="quick", scenario=" General ")
    assert general.payload["scenario"] == "general"


def test_fake_runner_completes_ingestion_job_with_stages_and_events(ingestion_ctx):
    app, db, _ = ingestion_ctx
    with TestClient(app) as client:
        created = client.post(
            "/api/v1/ingestions",
            headers={**_auth(), "Idempotency-Key": "fake-runner-1"},
            json={"source": "https://www.bilibili.com/video/BVfake", "mode": "run"},
        )
        assert created.status_code == 202
        job_id = created.json()["id"]

    def fake_runner(payload, progress):
        assert payload["source"].startswith("https://")
        progress("读取视频和字幕", 0.06)
        progress("切出小节", 0.16)
        progress("整理笔记", 0.8)
        progress("导出完成", 1.0)
        return {"run_id": "run_fake_1", "note": "note.md"}

    adapter = LegacyPipelineAdapter(JobRepository(db), runner=fake_runner)
    worker = JobWorker(db, {INGESTION_JOB_KIND: adapter}, worker_id="worker-test")
    done = worker.run_once()
    assert done is not None and done.id == job_id
    assert done.status == "succeeded"
    assert done.progress == 1.0
    assert done.result == {"run_id": "run_fake_1", "note": "note.md"}
    assert [stage.name for stage in done.stages] == [
        "prepare_source", "review_frames", "generate_note", "finalize",
    ]
    assert all(stage.status == "succeeded" for stage in done.stages)

    with db.read() as conn:
        types = [r[0] for r in conn.execute("SELECT type FROM events ORDER BY id").fetchall()]
    assert types[0] == "job.created"
    assert "job.stage" in types
    assert types[-1] == "job.completed"
    # The API exposes the completed job and stage history.
    with TestClient(app) as client:
        got = client.get(f"/api/v1/jobs/{job_id}", headers=_auth())
    assert got.status_code == 200
    assert got.json()["status"] == "succeeded"
    assert len(got.json()["stages"]) == 4