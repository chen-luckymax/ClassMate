"""Single-process SQLite job worker with cooperative cancellation."""

from __future__ import annotations

import json
import math
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from ..core import Database, new_id
from ..core.errors import ValidationError
from .models import (
    STAGE_STATUS_CANCELLED,
    STAGE_STATUS_FAILED,
    STAGE_STATUS_SUCCEEDED,
    CancelledJob,
    InvalidJobStateError,
    Job,
    JobStage,
    error_to_dict,
)
from .repository import JobRepository


Handler = Callable[["JobContext"], Any]


class JobContext:
    """Execution context passed to a handler for one claimed attempt."""

    def __init__(
        self,
        repo: JobRepository,
        job: Job,
        *,
        worker_id: str,
        attempt: int | None = None,
        lease_seconds: int | float = 60,
    ):
        self.repo = repo
        self.job = job
        self.worker_id = str(worker_id)
        self.attempt = int(job.attempt if attempt is None else attempt)
        self.lease_seconds = lease_seconds
        self._stages: list[JobStage] = []

    @property
    def job_id(self) -> str:
        return self.job.id

    @property
    def payload(self) -> dict[str, Any]:
        return self.job.payload

    @property
    def current_stage(self) -> JobStage | None:
        return self._stages[-1] if self._stages else None

    def refresh(self) -> Job:
        latest = self.repo.get(self.job.id)
        self.job = latest
        return latest

    def is_cancel_requested(self) -> bool:
        return self.repo.is_cancel_requested(self.job.id)

    def check_cancel(self) -> bool:
        """Return True when cancellation has been requested or applied."""
        return self.is_cancel_requested()

    def raise_if_cancelled(self) -> None:
        if self.is_cancel_requested():
            stage = self.current_stage.name if self.current_stage is not None else ""
            raise CancelledJob(self.job.id, stage=stage)

    def renew_lease(self, lease_seconds: int | float | None = None) -> Job:
        return self.repo.renew_lease(
            self.job.id,
            self.worker_id,
            self.lease_seconds if lease_seconds is None else lease_seconds,
            attempt=self.attempt,
        )

    def start_stage(
        self,
        name: str,
        *,
        message: str = "",
        progress: int | float | None = None,
    ) -> JobStage:
        self.raise_if_cancelled()
        stage = self.repo.start_stage(
            self.job.id,
            name,
            worker_id=self.worker_id,
            attempt=self.attempt,
            message=message,
            progress=progress,
        )
        self._stages.append(stage)
        return stage

    def finish_stage(
        self,
        status: str = STAGE_STATUS_SUCCEEDED,
        *,
        progress: int | float | None = None,
        message: str | None = None,
        error: Any = None,
        stage: JobStage | int | None = None,
    ) -> JobStage:
        target: JobStage | None
        if stage is None:
            target = self.current_stage
        elif isinstance(stage, int):
            target = next((item for item in reversed(self._stages) if item.id == stage), None)
        else:
            target = stage
        if target is None or not any(item.id == target.id for item in self._stages):
            raise InvalidJobStateError(
                "当前没有可结束的任务阶段",
                details={"job_id": self.job.id, "stage_id": getattr(target, "id", stage)},
            )
        finished = self.repo.finish_stage(
            target.id,
            status,
            progress=progress,
            message=message,
            error=error,
            worker_id=self.worker_id,
            attempt=self.attempt,
        )
        self._stages = [item for item in self._stages if item.id != target.id]
        return finished

    def _finish_if_active(
        self,
        stage: JobStage,
        status: str,
        *,
        progress: int | float | None = None,
        message: str | None = None,
        error: Any = None,
    ) -> None:
        if any(item.id == stage.id for item in self._stages):
            self.finish_stage(
                status,
                progress=progress,
                message=message,
                error=error,
                stage=stage,
            )

    def update_stage_progress(
        self,
        progress: int | float,
        *,
        message: str | None = None,
    ) -> JobStage:
        self.raise_if_cancelled()
        target = self.current_stage
        if target is None:
            raise InvalidJobStateError(
                "当前没有正在运行的任务阶段",
                details={"job_id": self.job.id},
            )
        updated = self.repo.update_stage_progress(
            target.id,
            progress,
            message=message,
            worker_id=self.worker_id,
            attempt=self.attempt,
        )
        self._stages = [
            updated if item.id == updated.id else item for item in self._stages
        ]
        return updated

    def progress(
        self,
        progress: int | float,
        message: str = "",
        *,
        stage_progress: int | float | None = None,
    ) -> Job:
        self.raise_if_cancelled()
        target = self.current_stage
        return self.repo.update_progress(
            self.job.id,
            progress,
            message=message,
            worker_id=self.worker_id,
            attempt=self.attempt,
            stage_id=target.id if target is not None else None,
            stage_progress=stage_progress,
        )

    @contextmanager
    def stage(
        self,
        name: str,
        *,
        message: str = "",
        progress: int | float | None = None,
    ) -> Iterator[JobStage]:
        self.raise_if_cancelled()
        stage = self.start_stage(name, message=message, progress=progress)
        try:
            yield stage
        except CancelledJob:
            try:
                self._finish_if_active(stage, STAGE_STATUS_CANCELLED, message="任务已取消")
            except InvalidJobStateError:
                pass
            raise
        except BaseException as exc:
            try:
                self._finish_if_active(stage, STAGE_STATUS_FAILED, error=error_to_dict(exc))
            except InvalidJobStateError:
                pass
            raise
        else:
            try:
                self.raise_if_cancelled()
            except CancelledJob:
                try:
                    self._finish_if_active(stage, STAGE_STATUS_CANCELLED, message="任务已取消")
                except InvalidJobStateError:
                    pass
                raise
            self._finish_if_active(stage, STAGE_STATUS_SUCCEEDED)


class JobWorker:
    """Claims and runs jobs from a SQLite queue using one handler per kind."""

    def __init__(
        self,
        db: Database,
        handlers: Mapping[str, Handler] | Callable[[str], Handler | None],
        worker_id: str | None = None,
        lease_seconds: int | float = 60,
        poll_interval: int | float = 0.5,
        *,
        repository: JobRepository | None = None,
    ):
        self.db = db
        self.repo = repository if repository is not None else JobRepository(db)
        if callable(handlers) and not isinstance(handlers, Mapping):
            self.handlers: Any = handlers
        else:
            self.handlers = dict(handlers or {})

        clean_worker = (worker_id or "").strip() if worker_id is not None else ""
        self.worker_id = clean_worker or new_id("worker")

        try:
            lease = float(lease_seconds)
            interval = float(poll_interval)
        except (TypeError, ValueError) as exc:
            raise ValidationError("lease_seconds 和 poll_interval 必须是数字") from exc
        if not math.isfinite(lease) or lease <= 0:
            raise ValidationError("lease_seconds 必须是正数", details={"lease_seconds": lease_seconds})
        if not math.isfinite(interval) or interval < 0:
            raise ValidationError("poll_interval 不能为负数", details={"poll_interval": poll_interval})
        self.lease_seconds = lease
        self.poll_interval = interval

    def _resolve_handler(self, kind: str) -> Handler | None:
        if isinstance(self.handlers, Mapping) or hasattr(self.handlers, "get"):
            handler = self.handlers.get(kind)
        elif callable(self.handlers):
            try:
                handler = self.handlers(kind)
            except (KeyError, LookupError):
                handler = None
        else:
            handler = None
        return handler if callable(handler) else None

    def _mark_cancelled_safe(self, ctx: JobContext) -> Job:
        try:
            return self.repo.mark_cancelled(
                ctx.job.id,
                self.worker_id,
                attempt=ctx.attempt,
            )
        except InvalidJobStateError:
            return self.repo.get(ctx.job.id)

    def _fail_safe(self, ctx: JobContext, error: dict[str, Any], *, retryable: bool) -> Job:
        try:
            return self.repo.fail(
                ctx.job.id,
                self.worker_id,
                error,
                retryable=retryable,
                attempt=ctx.attempt,
            )
        except InvalidJobStateError:
            return self.repo.get(ctx.job.id)

    def _start_lease_heartbeat(
        self,
        ctx: JobContext,
        stop_check: Callable[[], bool] | None = None,
    ) -> tuple[threading.Event, threading.Thread]:
        """Renew the lease independently of handler progress callbacks."""
        stop = threading.Event()
        interval = max(0.5, min(float(self.lease_seconds) / 3.0, 20.0))

        def loop() -> None:
            while not stop.wait(interval):
                if stop_check is not None and stop_check():
                    return
                try:
                    ctx.renew_lease(self.lease_seconds)
                except Exception:
                    # Losing the lease or a transient DB error is observed by the
                    # handler's next fenced write; do not crash the worker thread.
                    return

        thread = threading.Thread(target=loop, name=f"job-lease-{ctx.job.id}", daemon=True)
        thread.start()
        return stop, thread

    def run_once(self, *, stop_check: Callable[[], bool] | None = None) -> Job | None:
        """Claim and execute at most one job; returns its resulting snapshot."""
        if stop_check is not None and stop_check():
            return None
        job = self.repo.claim_next(self.worker_id, self.lease_seconds)
        if job is None:
            return None
        if stop_check is not None and stop_check():
            # Shutdown raced with the claim: release the job back to the queue
            # instead of executing it under a stopping worker.
            try:
                return self.repo.fail(
                    job.id,
                    self.worker_id,
                    {
                        "code": "worker_stopped",
                        "type": "WorkerStopped",
                        "message": "worker 停止，任务重新排队",
                    },
                    retryable=True,
                    attempt=job.attempt,
                )
            except InvalidJobStateError:
                return self.repo.get(job.id)

        ctx = JobContext(
            self.repo,
            job,
            worker_id=self.worker_id,
            attempt=job.attempt,
            lease_seconds=self.lease_seconds,
        )
        handler = self._resolve_handler(job.kind)
        if handler is None:
            return self._fail_safe(
                ctx,
                {
                    "code": "unknown_job_kind",
                    "type": "UnknownJobKindError",
                    "message": f"没有注册任务处理器：{job.kind}",
                },
                retryable=False,
            )

        heartbeat_stop, heartbeat_thread = self._start_lease_heartbeat(ctx, stop_check)
        try:
            try:
                ctx.raise_if_cancelled()
                result = handler(ctx)
                ctx.raise_if_cancelled()
            except CancelledJob:
                return self._mark_cancelled_safe(ctx)
            except Exception as exc:
                return self._fail_safe(
                    ctx,
                    error_to_dict(exc),
                    retryable=bool(getattr(exc, "retryable", False)),
                )
        finally:
            heartbeat_stop.set()
            heartbeat_thread.join(timeout=1.0)

        try:
            json.dumps(result, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as exc:
            return self._fail_safe(
                ctx,
                {
                    "code": "invalid_result",
                    "type": type(exc).__name__,
                    "message": f"handler 返回值无法序列化：{exc}",
                },
                retryable=False,
            )

        try:
            return self.repo.complete(
                job.id,
                self.worker_id,
                result,
                attempt=job.attempt,
            )
        except InvalidJobStateError:
            return self.repo.get(job.id)

    def run_forever(self, stop_event: Any = None) -> int:
        """Run until ``stop_event`` is set; returns the number of run attempts."""
        processed = 0
        while True:
            if stop_event is not None and stop_event.is_set():
                break
            job = self.run_once()
            if job is not None:
                processed += 1
                continue
            if stop_event is not None and hasattr(stop_event, "wait"):
                if stop_event.wait(self.poll_interval):
                    break
            else:
                if self.poll_interval > 0:
                    time.sleep(self.poll_interval)
                if stop_event is not None and stop_event.is_set():
                    break
        return processed