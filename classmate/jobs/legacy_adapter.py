"""Adapter that runs the legacy TaskService pipeline inside a durable job.

The old pipeline reports progress as ``(message, value)`` where ``value`` is a
0..1 overall fraction.  The adapter maps those callbacks onto stage rows and
``job.stage`` / ``job.updated`` events, renews the lease while long stages run,
and checks cooperative cancellation at stage boundaries.  Tests inject a light
``runner`` callback; production defaults to ``TaskService`` with
``background=False``.
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Sequence

from ..core.errors import ValidationError
from .models import (
    STAGE_STATUS_CANCELLED,
    STAGE_STATUS_FAILED,
    STAGE_STATUS_SUCCEEDED,
    CancelledJob,
    InvalidJobStateError,
    error_to_dict,
)
from .repository import JobRepository
from .worker import JobContext


LegacyProgress = Callable[[str, float], None]
LegacyRunner = Callable[[dict[str, Any], LegacyProgress], Any]


@dataclass(frozen=True)
class StageBand:
    name: str
    start: float
    end: float


# Matches Orchestrator._report milestones:
#   0.03 读取视频和字幕 / 0.12 切出小节 / 0.28-0.62 抽帧与审核 /
#   0.62-0.90 逐节生成 / 0.93 汇总报告 / 1.0 完成
DEFAULT_LEGACY_STAGES: tuple[tuple[str, float], ...] = (
    ("prepare_source", 0.12),
    ("review_frames", 0.62),
    ("generate_note", 0.93),
    ("finalize", 1.0),
)


def _normalize_stages(stages: Sequence[tuple[str, float]] | None) -> tuple[StageBand, ...]:
    raw = list(DEFAULT_LEGACY_STAGES if stages is None else stages)
    if not raw:
        raise ValidationError("stages 不能为空")
    bands: list[StageBand] = []
    previous = 0.0
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, (tuple, list)) or len(item) != 2:
            raise ValidationError("stages 每项必须是 (name, end_progress)")
        name = str(item[0] or "").strip()
        if not name:
            raise ValidationError("阶段名称不能为空")
        if name in seen:
            raise ValidationError(f"阶段名称重复：{name}")
        try:
            end = float(item[1])
        except (TypeError, ValueError) as exc:
            raise ValidationError("阶段结束进度必须是数字") from exc
        if not math.isfinite(end) or end <= previous or end > 1.0:
            raise ValidationError(
                "阶段结束进度必须严格递增且不超过 1.0",
                details={"name": name, "previous": previous, "end": item[1]},
            )
        bands.append(StageBand(name=name, start=previous, end=end))
        seen.add(name)
        previous = end
    if abs(previous - 1.0) > 1e-9:
        raise ValidationError("最后一个阶段必须覆盖到进度 1.0", details={"last_end": previous})
    return tuple(bands)


class LegacyPipelineAdapter:
    """Wrap old TaskService/CLI runners as a :class:`JobWorker` handler."""

    def __init__(
        self,
        repo: JobRepository | None = None,
        *,
        runner: LegacyRunner | None = None,
        settings: Any = None,
        service: Any = None,
        lease_seconds: int | float = 60,
        renew_interval: int | float = 5.0,
        stages: Sequence[tuple[str, float]] | None = None,
        time_func: Callable[[], float] | None = None,
        stop_event: Any = None,
    ):
        if runner is None and service is None and settings is None:
            raise ValidationError("LegacyPipelineAdapter 需要 runner、service 或 settings 之一")
        self.repo = repo
        self.runner = runner
        self.settings = settings
        self.service = service

        try:
            lease = float(lease_seconds)
            interval = float(renew_interval)
        except (TypeError, ValueError) as exc:
            raise ValidationError("lease_seconds 和 renew_interval 必须是数字") from exc
        if not math.isfinite(lease) or lease <= 0:
            raise ValidationError("lease_seconds 必须是正数", details={"lease_seconds": lease_seconds})
        if not math.isfinite(interval) or interval < 0:
            raise ValidationError("renew_interval 不能为负数", details={"renew_interval": renew_interval})
        self.lease_seconds = lease
        self.renew_interval = interval
        self._bands = _normalize_stages(stages)
        self._time = time_func or time.monotonic
        self.stop_event = stop_event

    def resolve_stage(self, progress: float, message: str = "") -> StageBand:
        """Return the stage band containing ``progress`` (message is context only)."""
        try:
            value = float(progress)
        except (TypeError, ValueError):
            value = 0.0
        value = min(1.0, max(0.0, value))
        for band in self._bands:
            if value < band.end:
                return band
        return self._bands[-1]

    @staticmethod
    def _local_progress(band: StageBand, value: float) -> float:
        span = band.end - band.start
        if span <= 0:
            return 1.0
        return max(0.0, min(1.0, (value - band.start) / span))

    def _default_runner(self, payload: dict[str, Any], progress: LegacyProgress) -> Any:
        service = self.service
        if service is None:
            from ..service import TaskService

            service = TaskService(self.settings)

        source = str(payload.get("source") or "")
        run_id = payload.get("run_id") or None
        scenario = payload.get("scenario") or None
        mode = str(payload.get("mode") or "run").lower()

        if mode == "quick":
            quick_cfg = payload.get("quick") if isinstance(payload.get("quick"), dict) else {}
            start = payload.get("start", quick_cfg.get("start", "00:00"))
            minutes = payload.get("minutes", quick_cfg.get("minutes", 3))
            return service.start_quick(
                source,
                start=str(start),
                minutes=int(minutes),
                background=False,
                scenario=scenario,
                progress=progress,
                run_id=run_id,
            )

        return service.start_run(
            source,
            subtitle=payload.get("subtitle"),
            cookies=payload.get("cookies"),
            cookies_from_browser=payload.get("cookies_from_browser"),
            run_id=run_id,
            background=False,
            quick=payload.get("quick") or None,
            scenario=scenario,
            progress=progress,
        )

    def handler(self, ctx: JobContext) -> Any:
        """Execute the legacy runner with structured stages, leases and cancel."""
        runner = self.runner or self._default_runner
        state: dict[str, Any] = {
            "stage": None,
            "name": "",
            "last_progress": 0.0,
            "last_renew": self._time(),
        }

        def maybe_renew(force: bool = False) -> None:
            now = self._time()
            if force or (now - state["last_renew"]) >= self.renew_interval:
                ctx.renew_lease(self.lease_seconds)
                state["last_renew"] = now

        def finish_current(
            status: str,
            *,
            progress: int | float | None = None,
            message: str | None = None,
            error: Any = None,
        ) -> None:
            stage = state["stage"]
            if stage is None:
                return
            try:
                ctx.finish_stage(
                    status,
                    progress=progress,
                    message=message,
                    error=error,
                    stage=stage,
                )
            finally:
                state["stage"] = None

        def check_running() -> None:
            ctx.raise_if_cancelled()
            if self.stop_event is not None and self.stop_event.is_set():
                raise CancelledJob(ctx.job.id, stage=state["name"] or "")

        def on_progress(message: str, value: float) -> None:
            check_running()
            message_text = str(message or "")
            if isinstance(value, bool):
                raise ValidationError("进度必须是 0 到 1 之间的数字")
            try:
                raw_value = float(value)
            except (TypeError, ValueError) as exc:
                raise ValidationError("进度必须是 0 到 1 之间的数字") from exc
            if not math.isfinite(raw_value):
                raise ValidationError("进度必须是有限数字")
            raw_value = min(1.0, max(0.0, raw_value))
            if raw_value < state["last_progress"]:
                raw_value = state["last_progress"]

            band = self.resolve_stage(raw_value, message_text)
            local = self._local_progress(band, raw_value)
            if state["stage"] is None or band.name != state["name"]:
                check_running()
                maybe_renew(force=True)
                finish_current(STAGE_STATUS_SUCCEEDED, progress=1.0)
                stage = ctx.start_stage(
                    band.name,
                    message=message_text,
                    progress=local,
                )
                state["stage"] = stage
                state["name"] = band.name
                # The new stage row already carries this progress/message; emit
                # only the job-level update to avoid a duplicate stage event.
                ctx.repo.update_progress(
                    ctx.job.id,
                    raw_value,
                    message=message_text,
                    worker_id=ctx.worker_id,
                    attempt=ctx.attempt,
                )
            else:
                maybe_renew()
                ctx.progress(raw_value, message_text, stage_progress=local)
            state["last_progress"] = raw_value

        check_running()
        maybe_renew(force=True)
        initial_band = self.resolve_stage(0.0)
        initial_stage = ctx.start_stage(
            initial_band.name,
            message="开始旧流水线",
            progress=0.0,
        )
        state["stage"] = initial_stage
        state["name"] = initial_band.name

        stop_heartbeat = threading.Event()
        heartbeat_thread: threading.Thread | None = None

        def stop_heartbeat_loop() -> None:
            nonlocal heartbeat_thread
            stop_heartbeat.set()
            thread = heartbeat_thread
            heartbeat_thread = None
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=max(1.0, min(5.0, self.lease_seconds)))

        if self.renew_interval > 0:
            def heartbeat_loop() -> None:
                # Independent of progress callbacks: a long blocking legacy step
                # must not silently lose its lease. Poll the shutdown event at a
                # short cadence so worker shutdown stops renewing promptly.
                last_renew = self._time()
                while not stop_heartbeat.is_set():
                    if self.stop_event is not None and self.stop_event.is_set():
                        return
                    now = self._time()
                    wait_for = self.renew_interval - (now - last_renew)
                    if wait_for <= 0:
                        try:
                            ctx.renew_lease(self.lease_seconds)
                        except Exception:
                            # Lease lost / DB error: the main path will observe it
                            # on its next write and worker fencing protects the row.
                            return
                        last_renew = self._time()
                        continue
                    step = min(wait_for, 0.1) if self.stop_event is not None else wait_for
                    if stop_heartbeat.wait(step):
                        return

            heartbeat_thread = threading.Thread(
                target=heartbeat_loop,
                name=f"job-heartbeat-{ctx.job.id}",
                daemon=True,
            )
            heartbeat_thread.start()

        try:
            try:
                result = runner(ctx.payload, on_progress)
                check_running()
                maybe_renew(force=True)
            except CancelledJob:
                stop_heartbeat_loop()
                try:
                    finish_current(STAGE_STATUS_CANCELLED, message="任务已取消")
                except InvalidJobStateError:
                    pass
                raise
            except Exception as exc:
                stop_heartbeat_loop()
                try:
                    finish_current(STAGE_STATUS_FAILED, error=error_to_dict(exc))
                except InvalidJobStateError:
                    pass
                raise

            stop_heartbeat_loop()
            finish_current(STAGE_STATUS_SUCCEEDED, progress=1.0)
            return result
        finally:
            stop_heartbeat_loop()

    def __call__(self, ctx: JobContext) -> Any:
        return self.handler(ctx)