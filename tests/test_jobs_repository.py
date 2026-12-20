from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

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
    JOB_STATUS_RUNNING,
    JOB_STATUS_SUCCEEDED,
    InvalidJobStateError,
    JobNotFoundError,
    JobRepository,
    StageNotFoundError,
)


class FakeClock:
    def __init__(self) -> None:
        self.current = datetime(2026, 12, 17, 12, 0, 0)

    def __call__(self) -> datetime:
        return self.current

    def advance(self, seconds: float) -> None:
        self.current = self.current + timedelta(seconds=seconds)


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


def _count(db, table):
    with db.read() as conn:
        return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


def test_create_get_list_and_created_event(repo, db):
    assert repo.list() == []

    job = repo.create("echo", {"x": 1}, max_attempts=2)
    assert job.id.startswith("job_")
    assert job.kind == "echo"
    assert job.status == JOB_STATUS_QUEUED
    assert job.payload == {"x": 1}
    assert job.attempt == 0 and job.max_attempts == 2
    assert job.cancel_requested is False
    assert job.worker_id == ""
    assert job.stages == ()
    assert job.to_dict()["payload"] == {"x": 1}

    fetched = repo.get(job.id)
    assert fetched.id == job.id
    assert fetched.status == JOB_STATUS_QUEUED
    assert fetched.payload == {"x": 1}

    events = _events(db)
    assert [e["type"] for e in events] == [EVENT_JOB_CREATED]
    event = events[0]
    assert event["aggregate_type"] == "job"
    assert event["aggregate_id"] == job.id
    assert event["source"] == "jobs"
    assert event["payload"]["job_id"] == job.id
    assert event["payload"]["kind"] == "echo"
    assert event["payload"]["status"] == JOB_STATUS_QUEUED
    assert event["payload"]["payload"] == {"x": 1}

    assert [j.id for j in repo.list()] == [job.id]
    assert [j.id for j in repo.list(status=JOB_STATUS_QUEUED)] == [job.id]
    assert repo.list(status=JOB_STATUS_RUNNING) == []

    second = repo.create("echo", {"x": 2})
    assert [j.id for j in repo.list(limit=1)] == [second.id]
    assert len(repo.list()) == 2


def test_create_validation_and_read_errors(repo):
    with pytest.raises(JobNotFoundError):
        repo.get("job_missing")
    with pytest.raises(ValidationError):
        repo.list(status="bogus")
    with pytest.raises(ValidationError):
        repo.list(limit=0)
    with pytest.raises(ValidationError):
        repo.create("", {})
    with pytest.raises(ValidationError):
        repo.create("echo", ["not", "a", "dict"])
    with pytest.raises(ValidationError):
        repo.create("echo", {}, max_attempts=0)
    with pytest.raises(ValidationError):
        repo.create("echo", {}, max_attempts=True)
    with pytest.raises(ValidationError):
        repo.create("echo", {}, idempotency_key=123)
    with pytest.raises(ValidationError):
        repo.create("echo", {"bad": object()})
    with pytest.raises(JobNotFoundError):
        repo.list_stages("job_missing")


def test_idempotency_key_returns_existing_job_without_duplicate_event(repo, db):
    first = repo.create("import", {"n": 1}, idempotency_key="course:1")
    second = repo.create("import", {"n": 2}, idempotency_key="course:1")

    assert second.id == first.id
    assert repo.get(first.id).payload == {"n": 1}
    assert _count(db, "jobs") == 1
    assert _event_types(db) == [EVENT_JOB_CREATED]

    a = repo.create("import", {}, idempotency_key="")
    b = repo.create("import", {}, idempotency_key="   ")
    c = repo.create("import", {}, idempotency_key=None)
    assert len({a.id, b.id, c.id}) == 3
    assert _count(db, "jobs") == 4
    assert _event_types(db).count(EVENT_JOB_CREATED) == 4


def test_idempotency_key_concurrent_creation_is_single_job(repo, db):
    barrier = threading.Barrier(2)

    def create(index):
        barrier.wait(timeout=5)
        return repo.create("concurrent", {"who": index}, idempotency_key="same-key", max_attempts=2)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(create, i) for i in range(2)]
        results = [future.result(timeout=15) for future in futures]

    assert results[0].id == results[1].id
    assert _count(db, "jobs") == 1
    assert _event_types(db) == [EVENT_JOB_CREATED]


def test_claim_next_is_atomic_across_threads(repo, db):
    job = repo.create("atomic", {})
    barrier = threading.Barrier(2)

    def claim(worker_id):
        barrier.wait(timeout=5)
        return repo.claim_next(worker_id, lease_seconds=30)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(claim, worker) for worker in ("worker-a", "worker-b")]
        results = [future.result(timeout=15) for future in futures]

    claimed = [item for item in results if item is not None]
    assert len(claimed) == 1
    assert claimed[0].id == job.id
    stored = repo.get(job.id)
    assert stored.status == JOB_STATUS_RUNNING
    assert stored.attempt == 1
    assert stored.worker_id in {"worker-a", "worker-b"}
    assert _event_types(db) == [EVENT_JOB_CREATED, EVENT_JOB_UPDATED]


def test_transaction_rolls_back_job_and_event_on_event_failure(repo, db, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("event insert failed")

    monkeypatch.setattr("classmate.jobs.repository.append_event", boom)
    with pytest.raises(RuntimeError, match="event insert failed"):
        repo.create("rollback", {"a": 1}, idempotency_key="rollback-key")

    assert _count(db, "jobs") == 0
    assert _count(db, "events") == 0


def test_transaction_rolls_back_stage_and_event_on_event_failure(repo, db, monkeypatch):
    job = repo.create("rollback-stage", {})
    claimed = repo.claim_next("worker-1", lease_seconds=30)
    assert claimed is not None and claimed.id == job.id
    before_events = len(_events(db))

    def boom(*args, **kwargs):
        raise RuntimeError("event insert failed")

    monkeypatch.setattr("classmate.jobs.repository.append_event", boom)
    with pytest.raises(RuntimeError, match="event insert failed"):
        repo.start_stage(job.id, "prepare", worker_id="worker-1", attempt=1)

    assert _count(db, "job_stages") == 0
    assert len(_events(db)) == before_events


def test_claim_lease_reclaim_renew_and_fencing(db):
    clock = FakeClock()
    repo = JobRepository(db, clock=clock)
    job = repo.create("lease-test", {"a": 1})

    first = repo.claim_next("worker-1", lease_seconds=10)
    assert first is not None
    assert first.id == job.id
    assert first.status == JOB_STATUS_RUNNING
    assert first.attempt == 1
    assert first.worker_id == "worker-1"
    assert first.lease_expires_at == "2026-12-17T12:00:10.000000"
    assert first.started_at == "2026-12-17T12:00:00.000000"
    assert repo.claim_next("worker-2", lease_seconds=10) is None

    clock.advance(11)
    reclaimed = repo.claim_next("worker-2", lease_seconds=20)
    assert reclaimed is not None
    assert reclaimed.id == job.id
    assert reclaimed.attempt == 2
    assert reclaimed.worker_id == "worker-2"
    assert reclaimed.started_at == first.started_at
    assert reclaimed.lease_expires_at == "2026-12-17T12:00:31.000000"

    with pytest.raises(InvalidJobStateError):
        repo.renew_lease(job.id, "worker-1", 10, attempt=1)
    with pytest.raises(InvalidJobStateError):
        repo.complete(job.id, "worker-1", {"ok": True}, attempt=1)
    assert repo.get(job.id).status == JOB_STATUS_RUNNING

    clock.advance(5)
    renewed = repo.renew_lease(job.id, "worker-2", 30, attempt=2)
    assert renewed.lease_expires_at == "2026-12-17T12:00:46.000000"

    completed = repo.complete(job.id, "worker-2", {"ok": True}, attempt=2)
    assert completed.status == JOB_STATUS_SUCCEEDED
    assert completed.result == {"ok": True}
    assert completed.worker_id == ""
    assert completed.lease_expires_at is None
    assert repo.claim_next("worker-3", lease_seconds=10) is None

    events = _events(db)
    assert [e["type"] for e in events] == [
        EVENT_JOB_CREATED,
        EVENT_JOB_UPDATED,
        EVENT_JOB_UPDATED,
        EVENT_JOB_COMPLETED,
    ]
    assert events[1]["payload"]["action"] == "claimed"
    assert events[2]["payload"]["action"] == "reclaimed"
    assert events[2]["payload"]["attempt"] == 2


def test_lease_expiry_beyond_max_attempts_fails_and_continues(db):
    clock = FakeClock()
    repo = JobRepository(db, clock=clock)
    first = repo.create("fail-me", {"n": 1}, max_attempts=1)
    clock.advance(1)
    second = repo.create("run-me", {"n": 2}, max_attempts=1)

    claimed_first = repo.claim_next("worker-1", lease_seconds=5)
    assert claimed_first is not None and claimed_first.id == first.id
    clock.advance(10)

    claimed_second = repo.claim_next("worker-2", lease_seconds=5)
    assert claimed_second is not None
    assert claimed_second.id == second.id
    assert claimed_second.attempt == 1

    failed_first = repo.get(first.id)
    assert failed_first.status == JOB_STATUS_FAILED
    assert failed_first.attempt == 2
    assert failed_first.error["code"] == "max_attempts_exceeded"
    assert failed_first.finished_at is not None
    assert failed_first.worker_id == ""
    assert failed_first.lease_expires_at is None
    assert EVENT_JOB_FAILED in [e["type"] for e in _events(db) if e["aggregate_id"] == first.id]

    clock.advance(10)
    assert repo.claim_next("worker-3", lease_seconds=5) is None
    failed_second = repo.get(second.id)
    assert failed_second.status == JOB_STATUS_FAILED
    assert failed_second.attempt == 2
    assert failed_second.error["code"] == "max_attempts_exceeded"
    assert [e["type"] for e in _events(db) if e["aggregate_id"] == second.id].count(EVENT_JOB_FAILED) == 1


def test_cancel_queued_running_mark_cancelled_and_terminal_idempotency(repo, db):
    queued = repo.create("cancel-queued", {})
    cancelled = repo.request_cancel(queued.id)
    assert cancelled.status == JOB_STATUS_CANCELLED
    assert cancelled.cancel_requested is True
    assert cancelled.finished_at is not None
    assert repo.is_cancel_requested(queued.id) is True
    assert _event_types(db) == [EVENT_JOB_CREATED, EVENT_JOB_UPDATED]
    assert _events(db)[-1]["payload"]["status"] == JOB_STATUS_CANCELLED
    assert repo.claim_next("worker-1", lease_seconds=10) is None

    count_before = len(_events(db))
    again = repo.request_cancel(queued.id)
    assert again.status == JOB_STATUS_CANCELLED
    assert len(_events(db)) == count_before

    running_job = repo.create("cancel-running", {})
    claimed = repo.claim_next("worker-1", lease_seconds=30)
    assert claimed is not None and claimed.id == running_job.id
    requested = repo.request_cancel(running_job.id)
    assert requested.status == JOB_STATUS_RUNNING
    assert requested.cancel_requested is True
    assert requested.worker_id == "worker-1"
    assert repo.is_cancel_requested(running_job.id) is True
    event_count = len(_events(db))
    assert repo.request_cancel(running_job.id).cancel_requested is True
    assert len(_events(db)) == event_count  # repeated request is idempotent

    with pytest.raises(InvalidJobStateError):
        repo.mark_cancelled(running_job.id, "wrong-worker", attempt=1)
    marked = repo.mark_cancelled(running_job.id, "worker-1", attempt=1)
    assert marked.status == JOB_STATUS_CANCELLED
    assert marked.cancel_requested is True
    assert marked.worker_id == ""
    assert marked.lease_expires_at is None
    assert marked.finished_at is not None
    event_count = len(_events(db))
    assert repo.mark_cancelled(running_job.id, "worker-1", attempt=1).status == JOB_STATUS_CANCELLED
    assert len(_events(db)) == event_count

    done = repo.create("done", {})
    repo.claim_next("worker-2", lease_seconds=30)
    repo.complete(done.id, "worker-2", {"ok": True}, attempt=1)
    event_count = len(_events(db))
    unchanged = repo.request_cancel(done.id)
    assert unchanged.status == JOB_STATUS_SUCCEEDED
    assert len(_events(db)) == event_count
    with pytest.raises(InvalidJobStateError):
        repo.mark_cancelled(done.id, "worker-2", attempt=1)


def test_complete_after_cancel_request_honours_cancel(repo, db):
    job = repo.create("cancel-race", {})
    repo.claim_next("worker-1", lease_seconds=30)
    repo.request_cancel(job.id)
    result = repo.complete(job.id, "worker-1", {"ignored": True}, attempt=1)
    assert result.status == JOB_STATUS_CANCELLED
    assert result.cancel_requested is True
    assert result.result == {}
    assert result.finished_at is not None
    assert result.worker_id == ""
    assert result.lease_expires_at is None
    assert EVENT_JOB_COMPLETED not in _event_types(db)
    assert _events(db)[-1]["type"] == EVENT_JOB_UPDATED
    assert _events(db)[-1]["payload"]["action"] == "cancelled"


def test_claim_skips_expired_running_with_cancel_requested(repo, db):
    clock = FakeClock()
    repo = JobRepository(db, clock=clock)
    job = repo.create("cancel-reclaim", {})
    claimed = repo.claim_next("worker-1", lease_seconds=5)
    assert claimed is not None
    repo.request_cancel(job.id)
    clock.advance(10)

    assert repo.claim_next("worker-2", lease_seconds=5) is None
    stored = repo.get(job.id)
    assert stored.status == JOB_STATUS_CANCELLED
    assert stored.cancel_requested is True
    assert stored.attempt == 1
    assert _events(db)[-1]["payload"]["action"] == "cancelled"


def test_stage_progress_completion_and_event_order(repo, db):
    job = repo.create("pipeline", {"v": 1})
    claimed = repo.claim_next("worker-1", lease_seconds=30)
    assert claimed is not None

    stage = repo.start_stage(
        job.id,
        "prepare",
        worker_id="worker-1",
        attempt=1,
        message="start",
    )
    assert stage.status == "running"
    assert stage.job_id == job.id
    assert stage.started_at is not None

    updated_job = repo.update_progress(
        job.id,
        0.4,
        message="working",
        worker_id="worker-1",
        attempt=1,
        stage_id=stage.id,
        stage_progress=0.7,
    )
    assert updated_job.progress == 0.4
    stages = repo.list_stages(job.id)
    assert len(stages) == 1
    assert stages[0].progress == 0.7
    assert stages[0].message == "working"

    stage = repo.update_stage_progress(
        stage.id,
        0.8,
        message="almost",
        worker_id="worker-1",
        attempt=1,
    )
    assert stage.progress == 0.8
    assert stage.message == "almost"

    finished_stage = repo.finish_stage(
        stage.id,
        "succeeded",
        worker_id="worker-1",
        attempt=1,
    )
    assert finished_stage.status == "succeeded"
    assert finished_stage.progress == 1.0
    assert finished_stage.finished_at is not None

    with pytest.raises(InvalidJobStateError):
        repo.finish_stage(stage.id, "succeeded", worker_id="worker-1", attempt=1)

    completed = repo.complete(job.id, "worker-1", {"note": "ok"}, attempt=1)
    assert completed.status == JOB_STATUS_SUCCEEDED
    assert completed.progress == 1.0
    assert completed.result == {"note": "ok"}
    assert completed.finished_at is not None
    assert completed.worker_id == ""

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
    seqs = [e["seq"] for e in events]
    assert seqs == sorted(seqs)
    assert len(set(seqs)) == len(seqs)
    assert all(e["aggregate_type"] == "job" and e["aggregate_id"] == job.id for e in events)
    assert [e["payload"]["action"] for e in events if e["type"] == EVENT_JOB_UPDATED] == [
        "claimed",
        "progress",
    ]
    assert events[-1]["payload"]["result"] == {"note": "ok"}
    assert events[-1]["payload"]["status"] == JOB_STATUS_SUCCEEDED


def test_complete_closes_unfinished_running_stage(repo, db):
    job = repo.create("unfinished-stage", {})
    repo.claim_next("worker-1", lease_seconds=30)
    stage = repo.start_stage(job.id, "forgotten", worker_id="worker-1", attempt=1)
    completed = repo.complete(job.id, "worker-1", {"ok": True}, attempt=1)
    assert completed.status == JOB_STATUS_SUCCEEDED
    stored = repo.list_stages(job.id)[0]
    assert stored.id == stage.id
    assert stored.status == "succeeded"
    assert stored.progress == 1.0
    assert [e["type"] for e in _events(db)][-2:] == [EVENT_JOB_STAGE, EVENT_JOB_COMPLETED]


def test_fail_retry_and_terminal_states(repo, db):
    job = repo.create("retry", {}, max_attempts=2)
    repo.claim_next("worker-1", lease_seconds=30)
    requeued = repo.fail(
        job.id,
        "worker-1",
        {"code": "transient", "message": "busy"},
        retryable=True,
        attempt=1,
    )
    assert requeued.status == JOB_STATUS_QUEUED
    assert requeued.attempt == 1
    assert requeued.worker_id == ""
    assert requeued.lease_expires_at is None
    assert requeued.started_at is None
    assert requeued.finished_at is None
    assert requeued.progress == 0.0
    assert requeued.error["code"] == "transient"
    assert _events(db)[-1]["type"] == EVENT_JOB_UPDATED
    assert _events(db)[-1]["payload"]["action"] == "retry_scheduled"
    assert EVENT_JOB_FAILED not in _event_types(db)

    second = repo.claim_next("worker-2", lease_seconds=30)
    assert second is not None and second.attempt == 2 and second.worker_id == "worker-2"
    assert second.started_at is not None
    failed = repo.fail(job.id, "worker-2", "still broken", retryable=True, attempt=2)
    assert failed.status == JOB_STATUS_FAILED
    assert failed.attempt == 2
    assert failed.worker_id == ""
    assert failed.finished_at is not None
    assert failed.error["message"] == "still broken"
    assert _events(db)[-1]["type"] == EVENT_JOB_FAILED
    assert _events(db)[-1]["payload"]["error"]["message"] == "still broken"

    other = repo.create("cancel-wins", {}, max_attempts=3)
    claimed = repo.claim_next("worker-3", lease_seconds=30)
    assert claimed is not None and claimed.id == other.id
    repo.request_cancel(other.id)
    cancelled = repo.fail(other.id, "worker-3", "boom", retryable=True, attempt=1)
    assert cancelled.status == JOB_STATUS_CANCELLED
    assert cancelled.cancel_requested is True
    assert _events(db)[-1]["type"] == EVENT_JOB_UPDATED
    assert _events(db)[-1]["payload"]["action"] == "cancelled"

    fatal = repo.create("cancel-fatal", {}, max_attempts=3)
    claimed_fatal = repo.claim_next("worker-4", lease_seconds=30)
    assert claimed_fatal is not None and claimed_fatal.id == fatal.id
    repo.request_cancel(fatal.id)
    cancelled_fatal = repo.fail(fatal.id, "worker-4", "fatal after cancel", retryable=False, attempt=1)
    assert cancelled_fatal.status == JOB_STATUS_CANCELLED
    assert cancelled_fatal.cancel_requested is True
    assert cancelled_fatal.error["message"] == "fatal after cancel"
    assert _events(db)[-1]["type"] == EVENT_JOB_UPDATED
    assert _events(db)[-1]["payload"]["action"] == "cancelled"
    assert EVENT_JOB_FAILED not in [e["type"] for e in _events(db) if e["aggregate_id"] == fatal.id]


def test_invalid_state_transitions_and_errors(repo):
    with pytest.raises(ValidationError):
        repo.claim_next("", lease_seconds=30)
    with pytest.raises(ValidationError):
        repo.claim_next("worker-1", lease_seconds=0)

    job = repo.create("queued", {})
    with pytest.raises(InvalidJobStateError):
        repo.complete(job.id, "worker-1", {})
    with pytest.raises(InvalidJobStateError):
        repo.fail(job.id, "worker-1", "x")
    with pytest.raises(InvalidJobStateError):
        repo.start_stage(job.id, "step")
    with pytest.raises(InvalidJobStateError):
        repo.update_progress(job.id, 0.1)
    with pytest.raises(InvalidJobStateError):
        repo.renew_lease(job.id, "worker-1", 30)

    claimed = repo.claim_next("worker-1", lease_seconds=30)
    assert claimed is not None
    with pytest.raises(StageNotFoundError):
        repo.finish_stage(99999, "succeeded")
    with pytest.raises(ValidationError):
        repo.finish_stage(99999, "running")
    with pytest.raises(ValidationError):
        repo.update_progress(job.id, 1.5, worker_id="worker-1", attempt=1)
    with pytest.raises(ValidationError):
        repo.update_progress(job.id, float("nan"), worker_id="worker-1", attempt=1)
    with pytest.raises(ValidationError):
        repo.start_stage(job.id, "", worker_id="worker-1", attempt=1)
    with pytest.raises(InvalidJobStateError):
        repo.complete(job.id, "wrong-worker", {})
    with pytest.raises(InvalidJobStateError):
        repo.complete(job.id, "worker-1", {}, attempt=99)
    with pytest.raises(JobNotFoundError):
        repo.complete("job_missing", "worker-1", {})
    with pytest.raises(JobNotFoundError):
        repo.request_cancel("job_missing")
    with pytest.raises(JobNotFoundError):
        repo.is_cancel_requested("job_missing")