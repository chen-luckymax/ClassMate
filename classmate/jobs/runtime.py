"""Production worker runtime for ingestion jobs (B2 step 3).

Runs one background thread that claims durable ``ingestion`` jobs and executes
the legacy pipeline through :class:`LegacyPipelineAdapter`, including stage
mapping, lease renewal and cooperative cancellation.
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from ..core import Database
from .legacy_adapter import LegacyPipelineAdapter, LegacyRunner
from .repository import JobRepository
from .worker import JobWorker

LOGGER = logging.getLogger("classmate.jobs.runtime")


def build_ingestion_worker(
    db: Database,
    settings: Any,
    *,
    runner: LegacyRunner | None = None,
    worker_id: str | None = None,
    lease_seconds: int | float = 60,
    renew_interval: int | float = 5.0,
    poll_interval: int | float = 0.5,
    stop_event: Any = None,
) -> JobWorker:
    """Build a single-process worker that runs ``ingestion`` jobs."""
    repo = JobRepository(db)
    adapter = LegacyPipelineAdapter(
        repo,
        runner=runner,
        settings=settings,
        lease_seconds=lease_seconds,
        renew_interval=renew_interval,
        stop_event=stop_event,
    )
    return JobWorker(
        db,
        {"ingestion": adapter.handler},
        worker_id=worker_id,
        lease_seconds=lease_seconds,
        poll_interval=poll_interval,
        repository=repo,
    )


class WorkerRuntime:
    """Owns a daemon worker thread with thread-safe start/stop."""

    def __init__(
        self,
        db: Database,
        settings: Any,
        *,
        runner: LegacyRunner | None = None,
        worker_id: str | None = None,
        lease_seconds: int | float = 60,
        renew_interval: int | float = 5.0,
        poll_interval: int | float = 0.5,
    ):
        self._stop = threading.Event()
        self._lifecycle_lock = threading.RLock()
        self._active_lock = threading.Lock()
        self._active_job_id: str | None = None
        self._thread: threading.Thread | None = None
        self.last_error: str | None = None
        self.worker = build_ingestion_worker(
            db,
            settings,
            runner=runner,
            worker_id=worker_id,
            lease_seconds=lease_seconds,
            renew_interval=renew_interval,
            poll_interval=poll_interval,
            stop_event=self._stop,
        )
        base_handler = self.worker.handlers.get("ingestion")

        def tracked_handler(ctx):
            with self._active_lock:
                self._active_job_id = ctx.job.id
            try:
                return base_handler(ctx)
            finally:
                with self._active_lock:
                    if self._active_job_id == ctx.job.id:
                        self._active_job_id = None

        if callable(base_handler):
            self.worker.handlers["ingestion"] = tracked_handler

    @property
    def is_running(self) -> bool:
        thread = self._thread
        return bool(thread is not None and thread.is_alive())

    def _active_job(self) -> str | None:
        with self._active_lock:
            return self._active_job_id

    def start(self) -> None:
        with self._lifecycle_lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self.last_error = None
            self._thread = threading.Thread(
                target=self._run,
                name="classmate-job-worker",
                daemon=True,
            )
            self._thread.start()

    def _run(self) -> None:
        poll = max(0.01, float(self.worker.poll_interval))
        error_streak = 0
        try:
            while not self._stop.is_set():
                try:
                    processed = self.worker.run_once(stop_check=self._stop.is_set)
                except Exception as exc:  # keep the queue alive across transient DB errors
                    error_streak += 1
                    self.last_error = f"{type(exc).__name__}: {exc}"
                    LOGGER.exception("job worker loop error (streak=%s)", error_streak)
                    delay = min(5.0, poll * (2 ** min(error_streak, 5)))
                    if self._stop.wait(delay):
                        break
                    continue
                error_streak = 0
                if self.last_error is not None:
                    self.last_error = None
                if processed is None and self._stop.wait(poll):
                    break
        except BaseException as exc:  # pragma: no cover - defensive crash visibility
            self.last_error = f"{type(exc).__name__}: {exc}"
            LOGGER.exception("job worker thread crashed")

    def stop(self, timeout: float = 5.0) -> bool:
        """Stop claiming/running work; returns True when the thread exited."""
        with self._lifecycle_lock:
            self._stop.set()
            thread = self._thread
            if thread is None:
                return True
            if thread is threading.current_thread():
                return False
            active = self._active_job()
            if active is not None:
                try:
                    self.worker.repo.request_cancel(active)
                except Exception:
                    LOGGER.exception("failed to request cancel for active job %s", active)
            thread.join(timeout=max(0.0, float(timeout)))
            if thread.is_alive():
                LOGGER.warning("job worker thread did not stop within %.1fs", timeout)
                return False
            self._thread = None
            return True