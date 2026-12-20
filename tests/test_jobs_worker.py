from __future__ import annotations

import threading

import pytest

from classmate.core import Database, ValidationError, list_events
from classmate.jobs import (
    EVENT_JOB_COMPLETED,
    EVENT_JOB_CREATED,
    EVENT_JOB_FAILED,
    EVENT_JOB_STAGE,
    EVENT_JOB_UPDATED,
    JOB_STATUS_CANCELLED,
    JOB_STATUS_FAILED,
    JOB_STATUS_QUEUED,
    JOB_STATUS_SUCCEEDED,
    CancelledJob,
    JobHandlerError,
    JobRepository,
    JobWorker,
)


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "classmate.db")
    database.initialize()
    return database


@pytest.fixture
def repo(db):
    return JobRepository(db)


def _events(db):
    with db.read() as conn:
        return list_events(conn, after=0, limit=1000)


def _event_types(db):
    return [event["type"] for event in _events(db)]


def test_worker_success_context_stages_and_event_order(db, repo):
    seen = {}

    def handler(ctx):
        seen["repo"] = ctx.repo
        seen["job_id"] = ctx.job.id
        seen["payload"] = ctx.payload
        seen["worker_id"] = ctx.worker_id
        seen["cancel_before"] = ctx.check_cancel()
        with ctx.stage("work", message="starting") as stage:
            seen["stage_name"] = stage.name
            ctx.progress(0.25, "quarter")
            ctx.update_stage_progress(0.6, message="almost")
            return {"echo": ctx.payload["x"], "stage": stage.name}

    job = repo.create("echo", {"x": 7})
    worker = JobWorker(
        db,
        {"echo": handler},
        worker_id="worker-test",
        lease_seconds=30,
        poll_interval=0.01,
        repository=repo,
    )

    result = worker.run_once()
    assert result is not None
    assert result.id == job.id
    assert result.status == JOB_STATUS_SUCCEEDED
    assert result.result == {"echo": 7, "stage": "work"}
    assert result.progress == 1.0
    assert result.attempt == 1
    assert seen["repo"] is repo
    assert seen["job_id"] == job.id
    assert seen["payload"] == {"x": 7}
    assert seen["worker_id"] == "worker-test"
    assert seen["cancel_before"] is False
    assert seen["stage_name"] == "work"

    assert len(result.stages) == 1
    assert result.stages[0].name == "work"
    assert result.stages[0].status == "succeeded"
    assert result.stages[0].progress == 1.0

    events = _events(db)
    assert [e["type"] for e in events] == [
        EVENT_JOB_CREATED,
        EVENT_JOB_UPDATED,
        EVENT_JOB_STAGE,
        EVENT_JOB_UPDATED,
        EVENT_JOB_STAGE,
        EVENT_JOB_STAGE,
        EVENT_JOB_STAGE,
        EVENT_JOB_COMPLETED,
    ]
    actions = [e["payload"].get("action") for e in events if e["type"] == EVENT_JOB_UPDATED]
    assert actions == ["claimed", "progress"]
    # The second stage event is progress, third is update_stage_progress, fourth is finish.
    stage_events = [e for e in events if e["type"] == EVENT_JOB_STAGE]
    assert [e["payload"]["status"] for e in stage_events] == [
        "running",
        "running",
        "running",
        "succeeded",
    ]
    assert worker.run_once() is None


def test_worker_handler_exception_fails_job_and_stage(db, repo):
    def handler(ctx):
        with ctx.stage("boom", message="will fail"):
            ctx.progress(0.1, "before error")
            raise RuntimeError("bad stuff")

    job = repo.create("fail", {})
    worker = JobWorker(db, {"fail": handler}, worker_id="worker-1", repository=repo)
    result = worker.run_once()

    assert result is not None
    assert result.status == JOB_STATUS_FAILED
    assert result.attempt == 1
    assert result.error["type"] == "RuntimeError"
    assert result.error["message"] == "bad stuff"
    assert result.finished_at is not None
    assert result.stages[0].status == "failed"
    assert result.stages[0].error["message"] == "bad stuff"
    assert _events(db)[-1]["type"] == EVENT_JOB_FAILED
    assert _events(db)[-1]["payload"]["error"]["message"] == "bad stuff"


def test_worker_retryable_handler_error_requeues_then_succeeds(db, repo):
    calls = []

    def handler(ctx):
        calls.append(ctx.attempt)
        if ctx.attempt == 1:
            raise JobHandlerError("temporary", code="temp", retryable=True)
        return {"attempt": ctx.attempt}

    job = repo.create("flaky", {}, max_attempts=2)
    worker = JobWorker(db, {"flaky": handler}, worker_id="worker-retry", repository=repo)

    first = worker.run_once()
    assert first is not None
    assert first.status == JOB_STATUS_QUEUED
    assert first.attempt == 1
    assert first.error["code"] == "temp"
    assert _events(db)[-1]["type"] == EVENT_JOB_UPDATED
    assert _events(db)[-1]["payload"]["action"] == "retry_scheduled"
    assert EVENT_JOB_FAILED not in _event_types(db)

    second = worker.run_once()
    assert second is not None
    assert second.status == JOB_STATUS_SUCCEEDED
    assert second.attempt == 2
    assert second.result == {"attempt": 2}
    assert calls == [1, 2]
    assert _events(db)[-1]["type"] == EVENT_JOB_COMPLETED


def test_worker_cooperative_cancel_via_stage_boundary(db, repo):
    observed = {}

    def handler(ctx):
        with ctx.stage("work", message="doing work"):
            ctx.progress(0.1, "start")
            repo.request_cancel(ctx.job.id)
            observed["cancel_requested"] = ctx.check_cancel()
        observed["completed_body"] = True
        return {"should": "not complete"}

    job = repo.create("cancellable", {})
    worker = JobWorker(db, {"cancellable": handler}, worker_id="worker-cancel", repository=repo)
    result = worker.run_once()

    assert observed["cancel_requested"] is True
    # Returning from the with-block hits the stage-boundary check before the flag is set.
    assert "completed_body" not in observed
    assert result is not None
    assert result.status == JOB_STATUS_CANCELLED
    assert result.cancel_requested is True
    assert result.result == {}
    assert result.finished_at is not None
    assert result.stages[0].status == "cancelled"
    assert EVENT_JOB_COMPLETED not in _event_types(db)
    assert _events(db)[-1]["type"] == EVENT_JOB_UPDATED
    assert _events(db)[-1]["payload"]["action"] == "cancelled"


def test_worker_raise_if_cancelled_directly(db, repo):
    def handler(ctx):
        repo.request_cancel(ctx.job.id)
        ctx.raise_if_cancelled()
        return {"unreachable": True}

    job = repo.create("direct-cancel", {})
    worker = JobWorker(db, {"direct-cancel": handler}, worker_id="worker-direct", repository=repo)
    result = worker.run_once()

    assert result is not None
    assert result.id == job.id
    assert result.status == JOB_STATUS_CANCELLED
    assert result.cancel_requested is True
    assert EVENT_JOB_COMPLETED not in _event_types(db)


def test_worker_unknown_kind_and_invalid_result(db, repo):
    missing = repo.create("missing-kind", {})
    worker = JobWorker(db, {}, worker_id="worker-empty", repository=repo)
    failed = worker.run_once()
    assert failed is not None and failed.id == missing.id
    assert failed.status == JOB_STATUS_FAILED
    assert failed.error["code"] == "unknown_job_kind"
    assert _events(db)[-1]["type"] == EVENT_JOB_FAILED

    invalid = repo.create("bad-result", {})
    worker2 = JobWorker(
        db,
        {"bad-result": lambda ctx: object()},
        worker_id="worker-invalid",
        repository=repo,
    )
    bad = worker2.run_once()
    assert bad is not None and bad.id == invalid.id
    assert bad.status == JOB_STATUS_FAILED
    assert bad.error["code"] == "invalid_result"
    assert _events(db)[-1]["type"] == EVENT_JOB_FAILED


def test_worker_run_forever_stops_on_event(db, repo):
    stop_event = threading.Event()

    def handler(ctx):
        stop_event.set()
        return {"done": True}

    job = repo.create("once", {})
    worker = JobWorker(
        db,
        {"once": handler},
        worker_id="worker-loop",
        poll_interval=0.01,
        repository=repo,
    )
    processed = worker.run_forever(stop_event=stop_event)
    assert processed == 1
    assert repo.get(job.id).status == JOB_STATUS_SUCCEEDED

    pending = repo.create("once", {})
    processed_again = worker.run_forever(stop_event=stop_event)
    assert processed_again == 0
    assert repo.get(pending.id).status == JOB_STATUS_QUEUED


def test_worker_constructor_validation(db):
    with pytest.raises(ValidationError):
        JobWorker(db, {}, lease_seconds=0)
    with pytest.raises(ValidationError):
        JobWorker(db, {}, poll_interval=-1)
    worker = JobWorker(db, {})
    assert worker.worker_id.startswith("worker_")