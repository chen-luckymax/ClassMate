from __future__ import annotations

import threading

import pytest

from classmate.core import Database, ValidationError, list_events
from classmate.jobs import (
    EVENT_JOB_COMPLETED,
    EVENT_JOB_FAILED,
    EVENT_JOB_STAGE,
    EVENT_JOB_UPDATED,
    JOB_STATUS_CANCELLED,
    JOB_STATUS_FAILED,
    JOB_STATUS_SUCCEEDED,
    JobHandlerError,
    JobRepository,
    JobWorker,
    LegacyPipelineAdapter,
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


def test_legacy_adapter_maps_progress_to_stages(db, repo):
    def runner(payload, progress):
        progress("读取视频和字幕", 0.03)
        progress("切出 2 节", 0.12)
        progress("抽到 3 张候选帧，开始审核", 0.28)
        progress("审核完成：2 张可用图，开始逐节生成", 0.62)
        progress("写第 1/2 节", 0.76)
        progress("汇总笔记与质检报告", 0.93)
        progress("完成", 1.0)
        return {"ok": True, "run_id": payload["run_id"]}

    adapter = LegacyPipelineAdapter(runner=runner)
    job = repo.create("legacy_run", {"source": "lesson.mp4", "run_id": "r1"})
    worker = JobWorker(
        db,
        {"legacy_run": adapter.handler},
        worker_id="worker-legacy",
        repository=repo,
    )
    result = worker.run_once()

    assert result is not None
    assert result.id == job.id
    assert result.status == JOB_STATUS_SUCCEEDED
    assert result.result == {"ok": True, "run_id": "r1"}
    assert result.progress == 1.0
    assert [stage.name for stage in result.stages] == [
        "prepare_source",
        "review_frames",
        "generate_note",
        "finalize",
    ]
    assert [stage.status for stage in result.stages] == ["succeeded"] * 4
    assert [stage.progress for stage in result.stages] == [1.0] * 4
    assert result.stages[0].message == "读取视频和字幕"
    assert result.stages[1].message == "抽到 3 张候选帧，开始审核"
    assert result.stages[2].message == "写第 1/2 节"
    assert result.stages[3].message == "完成"

    events = _events(db)
    assert events[-1]["type"] == EVENT_JOB_COMPLETED
    assert all(events[i]["seq"] < events[i + 1]["seq"] for i in range(len(events) - 1))
    progress_events = [
        event for event in events
        if event["type"] == EVENT_JOB_UPDATED and event["payload"].get("action") == "progress"
    ]
    assert [round(event["payload"]["progress"], 2) for event in progress_events] == [
        0.03,
        0.12,
        0.28,
        0.62,
        0.76,
        0.93,
        1.0,
    ]
    stage_payloads = [event["payload"] for event in events if event["type"] == EVENT_JOB_STAGE]
    running_names = []
    for payload in stage_payloads:
        if payload["status"] == "running" and payload["name"] not in running_names:
            running_names.append(payload["name"])
    assert running_names == ["prepare_source", "review_frames", "generate_note", "finalize"]
    assert len([p for p in stage_payloads if p["status"] == "succeeded"]) == 4
    assert [round(p["progress"], 2) for p in stage_payloads if p["status"] == "running" and p["name"] == "review_frames"] == [0.0, 0.32]


def test_legacy_adapter_renews_lease_periodically(db, repo, monkeypatch):
    calls = []
    original = repo.renew_lease

    def spy(job_id, worker_id, lease_seconds=60, *, attempt=None):
        calls.append((job_id, worker_id, lease_seconds, attempt))
        return original(job_id, worker_id, lease_seconds, attempt=attempt)

    monkeypatch.setattr(repo, "renew_lease", spy)

    def runner(payload, progress):
        progress("读取视频和字幕", 0.03)
        progress("抽到 2 张候选帧，开始审核", 0.28)
        progress("完成", 1.0)
        return {"ok": True}

    adapter = LegacyPipelineAdapter(
        runner=runner,
        lease_seconds=30,
        renew_interval=0,
        time_func=lambda: 0.0,
    )
    job = repo.create("legacy_run", {"source": "lesson.mp4"})
    worker = JobWorker(
        db,
        {"legacy_run": adapter.handler},
        worker_id="worker-renew",
        lease_seconds=10,
        repository=repo,
    )
    result = worker.run_once()

    assert result is not None and result.status == JOB_STATUS_SUCCEEDED
    assert len(calls) >= 4
    assert all(call == (job.id, "worker-renew", 30.0, 1) for call in calls)


def test_legacy_adapter_heartbeat_renews_during_blocking_runner(db, repo, monkeypatch):
    renewed = threading.Event()
    calls = []
    original = repo.renew_lease

    def spy(job_id, worker_id, lease_seconds=60, *, attempt=None):
        calls.append((job_id, worker_id, lease_seconds, attempt))
        if len(calls) >= 3:
            renewed.set()
        return original(job_id, worker_id, lease_seconds, attempt=attempt)

    monkeypatch.setattr(repo, "renew_lease", spy)

    def runner(payload, progress):
        # Deliberately no progress callback while blocked.
        assert renewed.wait(timeout=2.0), "lease heartbeat did not run during a blocking step"
        return {"ok": True}

    adapter = LegacyPipelineAdapter(
        runner=runner,
        lease_seconds=15,
        renew_interval=0.01,
    )
    job = repo.create("legacy_run", {"source": "lesson.mp4"})
    worker = JobWorker(
        db,
        {"legacy_run": adapter.handler},
        worker_id="worker-heartbeat",
        lease_seconds=30,
        repository=repo,
    )
    result = worker.run_once()

    assert result is not None and result.status == JOB_STATUS_SUCCEEDED
    assert len(calls) >= 3
    assert all(call == (job.id, "worker-heartbeat", 15.0, 1) for call in calls)


def test_legacy_adapter_cancels_at_stage_boundary(db, repo):
    job = repo.create("legacy_run", {"source": "lesson.mp4"})
    reached_return = {"value": False}

    def runner(payload, progress):
        progress("读取视频和字幕", 0.03)
        repo.request_cancel(job.id)
        progress("生成整课紧凑笔记", 0.65)
        reached_return["value"] = True
        return {"unreachable": True}

    adapter = LegacyPipelineAdapter(runner=runner)
    worker = JobWorker(
        db,
        {"legacy_run": adapter.handler},
        worker_id="worker-cancel",
        repository=repo,
    )
    result = worker.run_once()

    assert reached_return["value"] is False
    assert result is not None
    assert result.id == job.id
    assert result.status == JOB_STATUS_CANCELLED
    assert result.cancel_requested is True
    assert [stage.name for stage in result.stages] == ["prepare_source"]
    assert result.stages[0].status == "cancelled"
    assert result.stages[0].message == "任务已取消"
    assert EVENT_JOB_COMPLETED not in [e["type"] for e in _events(db)]
    assert _events(db)[-1]["type"] == EVENT_JOB_UPDATED
    assert _events(db)[-1]["payload"]["action"] == "cancelled"


def test_legacy_adapter_runner_failure_marks_stage_and_job_failed(db, repo):
    def runner(payload, progress):
        progress("读取视频和字幕", 0.03)
        raise JobHandlerError("legacy failed", code="legacy_boom", retryable=False)

    adapter = LegacyPipelineAdapter(runner=runner)
    job = repo.create("legacy_run", {"source": "lesson.mp4"})
    worker = JobWorker(
        db,
        {"legacy_run": adapter.handler},
        worker_id="worker-fail",
        repository=repo,
    )
    result = worker.run_once()

    assert result is not None
    assert result.id == job.id
    assert result.status == JOB_STATUS_FAILED
    assert result.error["code"] == "legacy_boom"
    assert result.error["message"] == "legacy failed"
    assert result.stages[0].name == "prepare_source"
    assert result.stages[0].status == "failed"
    assert result.stages[0].error["message"] == "legacy failed"
    assert _events(db)[-1]["type"] == EVENT_JOB_FAILED


def test_legacy_adapter_default_runner_wraps_task_service(db, repo):
    class FakeService:
        def __init__(self):
            self.calls = []

        def start_run(self, source, **kwargs):
            self.calls.append(("run", source, kwargs))
            kwargs["progress"]("读取视频和字幕", 0.03)
            kwargs["progress"]("完成", 1.0)
            return {"ok": True, "run_id": kwargs.get("run_id"), "mode": "run"}

        def start_quick(self, source, **kwargs):
            self.calls.append(("quick", source, kwargs))
            kwargs["progress"]("读取视频和字幕", 0.03)
            kwargs["progress"]("完成", 1.0)
            return {"ok": True, "run_id": kwargs.get("run_id"), "mode": "quick"}

    service = FakeService()
    adapter = LegacyPipelineAdapter(service=service)
    worker = JobWorker(
        db,
        {"legacy_run": adapter.handler},
        worker_id="worker-service",
        repository=repo,
    )

    run_job = repo.create(
        "legacy_run",
        {
            "mode": "run",
            "source": "lesson.mp4",
            "run_id": "r1",
            "subtitle": "标题",
            "cookies": "cookie-data",
            "scenario": "course",
        },
    )
    first = worker.run_once()
    assert first is not None and first.id == run_job.id
    assert first.status == JOB_STATUS_SUCCEEDED
    assert first.result == {"ok": True, "run_id": "r1", "mode": "run"}

    quick_job = repo.create(
        "legacy_run",
        {
            "mode": "quick",
            "source": "lesson.mp4",
            "run_id": "r2",
            "scenario": "course",
            "quick": {"start": "00:10", "minutes": 2},
        },
    )
    second = worker.run_once()
    assert second is not None and second.id == quick_job.id
    assert second.status == JOB_STATUS_SUCCEEDED
    assert second.result == {"ok": True, "run_id": "r2", "mode": "quick"}

    assert [call[0] for call in service.calls] == ["run", "quick"]
    mode, source, run_kwargs = service.calls[0]
    assert source == "lesson.mp4"
    assert run_kwargs["background"] is False
    assert run_kwargs["run_id"] == "r1"
    assert run_kwargs["subtitle"] == "标题"
    assert run_kwargs["cookies"] == "cookie-data"
    assert run_kwargs["scenario"] == "course"
    assert callable(run_kwargs["progress"])

    mode, source, quick_kwargs = service.calls[1]
    assert source == "lesson.mp4"
    assert quick_kwargs["background"] is False
    assert quick_kwargs["run_id"] == "r2"
    assert quick_kwargs["scenario"] == "course"
    assert quick_kwargs["start"] == "00:10"
    assert quick_kwargs["minutes"] == 2
    assert callable(quick_kwargs["progress"])


def test_legacy_adapter_stage_bands_and_validation():
    with pytest.raises(ValidationError):
        LegacyPipelineAdapter()
    with pytest.raises(ValidationError):
        LegacyPipelineAdapter(runner=lambda p, cb: None, lease_seconds=0)
    with pytest.raises(ValidationError):
        LegacyPipelineAdapter(runner=lambda p, cb: None, renew_interval=-1)
    with pytest.raises(ValidationError):
        LegacyPipelineAdapter(runner=lambda p, cb: None, stages=())
    with pytest.raises(ValidationError):
        LegacyPipelineAdapter(runner=lambda p, cb: None, stages=(("a", 0.5),))
    with pytest.raises(ValidationError):
        LegacyPipelineAdapter(
            runner=lambda p, cb: None,
            stages=(("a", 0.5), ("a", 1.0)),
        )
    with pytest.raises(ValidationError):
        LegacyPipelineAdapter(
            runner=lambda p, cb: None,
            stages=(("a", 0.8), ("b", 0.6), ("c", 1.0)),
        )

    adapter = LegacyPipelineAdapter(runner=lambda p, cb: None)
    assert adapter.resolve_stage(0.0).name == "prepare_source"
    assert adapter.resolve_stage(0.1199).name == "prepare_source"
    assert adapter.resolve_stage(0.12).name == "review_frames"
    assert adapter.resolve_stage(0.6199).name == "review_frames"
    assert adapter.resolve_stage(0.62).name == "generate_note"
    assert adapter.resolve_stage(0.9299).name == "generate_note"
    assert adapter.resolve_stage(0.93).name == "finalize"
    assert adapter.resolve_stage(1.0).name == "finalize"

    custom = LegacyPipelineAdapter(
        runner=lambda p, cb: None,
        stages=(("first", 0.5), ("second", 1.0)),
    )
    assert custom.resolve_stage(0.49).name == "first"
    assert custom.resolve_stage(0.5).name == "second"