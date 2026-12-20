"""Internal helpers and row mapping shared by the job repository mixins.

Kept separate from :mod:`classmate.jobs.repository` so the public repository
module stays focused on the job state machine.  ``append_event`` deliberately
still lives on the repository itself: tests and callers patch
``classmate.jobs.repository.append_event`` to simulate outbox failures.
"""

from __future__ import annotations

import json
import math
import sqlite3
from datetime import datetime
from typing import Any, Callable

from ..core import Database, append_event
from ..core.errors import ValidationError
from .models import (
    EVENT_JOB_STAGE,
    JOB_STATUS_RUNNING,
    STAGE_STATUS_FAILED,
    STAGE_STATUS_RUNNING,
    STAGE_STATUS_SUCCEEDED,
    InvalidJobStateError,
    Job,
    JobNotFoundError,
    JobStage,
    StageNotFoundError,
    error_to_dict,
)

EVENT_SOURCE = "jobs"
MAX_LIST_LIMIT = 500


def _iso(value: datetime) -> str:
    if value.tzinfo is not None:
        value = value.astimezone().replace(tzinfo=None)
    return value.isoformat(timespec="microseconds")


def _require_text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{name} 不能为空")
    return value.strip()


def _validate_progress(value: Any, name: str = "progress") -> float:
    if isinstance(value, bool):
        raise ValidationError(f"{name} 必须是 0 到 1 之间的数字")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{name} 必须是 0 到 1 之间的数字") from exc
    if not math.isfinite(number) or number < 0.0 or number > 1.0:
        raise ValidationError(f"{name} 必须在 0 到 1 之间", details={name: value})
    return number


def _validate_lease_seconds(value: Any, name: str = "lease_seconds") -> float:
    if isinstance(value, bool):
        raise ValidationError(f"{name} 必须是正数")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{name} 必须是正数") from exc
    if not math.isfinite(number) or number <= 0:
        raise ValidationError(f"{name} 必须是正数", details={name: value})
    return number


def _validate_limit(limit: Any) -> int:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValidationError("limit 必须是正整数", details={"limit": limit})
    return min(limit, MAX_LIST_LIMIT)


def _encode_json(value: Any, *, name: str = "value") -> str:
    try:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{name} 不是合法的 JSON 数据") from exc


def _decode_json(raw: Any, default: Any) -> Any:
    if raw is None or raw == "":
        return default
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def _decode_dict(raw: Any) -> dict[str, Any]:
    value = _decode_json(raw, {})
    if isinstance(value, dict):
        return value
    if value in (None, ""):
        return {}
    return {"value": value}


def _decode_stage_error(raw: Any) -> dict[str, Any] | None:
    if raw is None or raw == "":
        return None
    value = _decode_json(raw, None)
    if value is None:
        return None
    if isinstance(value, dict):
        return value
    return {"value": value}


def _encode_error(value: Any) -> str:
    data = error_to_dict(value)
    try:
        return json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str, allow_nan=False)
    except (TypeError, ValueError):
        return json.dumps({"code": "error", "message": "任务失败"}, ensure_ascii=False)


class JobRepositorySupport:
    """Connection helpers, row mapping and owner checks."""

    def __init__(self, db: Database, *, clock: Callable[[], datetime] | None = None):
        self.db = db
        self._clock = clock or datetime.now

    # ---- internal helpers ------------------------------------------------

    def _now(self) -> tuple[datetime, str]:
        value = self._clock()
        if value.tzinfo is not None:
            value = value.astimezone().replace(tzinfo=None)
        return value, _iso(value)

    def _fetch_job_row(self, conn: sqlite3.Connection, job_id: str) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (str(job_id or ""),)).fetchone()
        if row is None:
            raise JobNotFoundError(f"任务不存在：{job_id}", details={"job_id": str(job_id or "")})
        return row

    def _fetch_stage_row(self, conn: sqlite3.Connection, stage_id: int) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM job_stages WHERE id = ?", (int(stage_id),)).fetchone()
        if row is None:
            raise StageNotFoundError(f"任务阶段不存在：{stage_id}", details={"stage_id": stage_id})
        return row

    def _load_stages(self, conn: sqlite3.Connection, job_ids: list[str]) -> dict[str, tuple[JobStage, ...]]:
        if not job_ids:
            return {}
        marks = ",".join("?" for _ in job_ids)
        rows = conn.execute(
            f"SELECT * FROM job_stages WHERE job_id IN ({marks}) ORDER BY id ASC",
            tuple(job_ids),
        ).fetchall()
        grouped: dict[str, list[JobStage]] = {job_id: [] for job_id in job_ids}
        for row in rows:
            grouped.setdefault(str(row["job_id"]), []).append(self._row_to_stage(row))
        return {job_id: tuple(items) for job_id, items in grouped.items()}

    def _row_to_stage(self, row: sqlite3.Row) -> JobStage:
        return JobStage(
            id=int(row["id"]),
            job_id=str(row["job_id"]),
            name=str(row["name"]),
            status=str(row["status"]),
            progress=None if row["progress"] is None else float(row["progress"]),
            message=str(row["message"] or ""),
            error=_decode_stage_error(row["error_json"]),
            started_at=row["started_at"],
            finished_at=row["finished_at"],
            created_at=str(row["created_at"] or ""),
            updated_at=str(row["updated_at"] or ""),
        )

    def _row_to_job(self, row: sqlite3.Row, stages: tuple[JobStage, ...] = ()) -> Job:
        return Job(
            id=str(row["id"]),
            kind=str(row["kind"]),
            status=str(row["status"]),
            payload=_decode_dict(row["payload_json"]),
            result=_decode_json(row["result_json"], {}),
            error=_decode_dict(row["error_json"]),
            progress=float(row["progress"] or 0.0),
            attempt=int(row["attempt"] or 0),
            max_attempts=int(row["max_attempts"] or 1),
            cancel_requested=bool(row["cancel_requested"]),
            worker_id=str(row["worker_id"] or ""),
            lease_expires_at=row["lease_expires_at"],
            idempotency_key=row["idempotency_key"],
            created_at=str(row["created_at"] or ""),
            started_at=row["started_at"],
            finished_at=row["finished_at"],
            updated_at=str(row["updated_at"] or ""),
            stages=stages,
        )

    def _job_with_stages(self, conn: sqlite3.Connection, row: sqlite3.Row) -> Job:
        stages = self._load_stages(conn, [str(row["id"])]).get(str(row["id"]), ())
        return self._row_to_job(row, stages)

    def _job_event_payload(self, row: sqlite3.Row, **extra: Any) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "job_id": str(row["id"]),
            "kind": str(row["kind"]),
            "status": str(row["status"]),
            "progress": float(row["progress"] or 0.0),
            "attempt": int(row["attempt"] or 0),
            "max_attempts": int(row["max_attempts"] or 1),
            "cancel_requested": bool(row["cancel_requested"]),
            "worker_id": str(row["worker_id"] or ""),
            "lease_expires_at": row["lease_expires_at"],
            "updated_at": str(row["updated_at"] or ""),
        }
        payload.update(extra)
        return payload

    def _stage_event_payload(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "job_id": str(row["job_id"]),
            "stage_id": int(row["id"]),
            "name": str(row["name"]),
            "status": str(row["status"]),
            "progress": None if row["progress"] is None else float(row["progress"]),
            "message": str(row["message"] or ""),
            "error": _decode_stage_error(row["error_json"]),
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
            "updated_at": str(row["updated_at"] or ""),
        }

    def _append_stage_event(self, conn: sqlite3.Connection, stage_row: sqlite3.Row) -> dict[str, Any]:
        return self._append_job_event(
            conn,
            EVENT_JOB_STAGE,
            str(stage_row["job_id"]),
            self._stage_event_payload(stage_row),
        )

    def _check_owner(
        self,
        row: sqlite3.Row,
        *,
        worker_id: str | None,
        attempt: int | None,
        action: str,
    ) -> None:
        if worker_id is not None:
            clean_worker = _require_text(worker_id, "worker_id")
            if str(row["worker_id"] or "") != clean_worker:
                raise InvalidJobStateError(
                    f"任务租约不属于当前 worker，无法{action}",
                    details={
                        "job_id": str(row["id"]),
                        "worker_id": clean_worker,
                        "current_worker_id": str(row["worker_id"] or ""),
                    },
                )
        if attempt is not None:
            try:
                expected_attempt = int(attempt)
            except (TypeError, ValueError) as exc:
                raise ValidationError("attempt 必须是整数") from exc
            if int(row["attempt"] or 0) != expected_attempt:
                raise InvalidJobStateError(
                    f"任务尝试次数不匹配，租约可能已被回收，无法{action}",
                    details={
                        "job_id": str(row["id"]),
                        "attempt": expected_attempt,
                        "current_attempt": int(row["attempt"] or 0),
                    },
                )

    def _require_running_owner(
        self,
        conn: sqlite3.Connection,
        job_id: str,
        worker_id: str,
        attempt: int | None,
        action: str,
    ) -> sqlite3.Row:
        clean_worker = _require_text(worker_id, "worker_id")
        row = self._fetch_job_row(conn, job_id)
        if str(row["status"]) != JOB_STATUS_RUNNING:
            raise InvalidJobStateError(
                f"任务当前状态为 {row['status']}，无法{action}",
                details={
                    "job_id": str(row["id"]),
                    "status": str(row["status"]),
                    "expected_status": JOB_STATUS_RUNNING,
                },
            )
        self._check_owner(row, worker_id=clean_worker, attempt=attempt, action=action)
        return row

    def _close_running_stages(
        self,
        conn: sqlite3.Connection,
        job_id: str,
        status: str,
        now_iso: str,
        *,
        error: Any = None,
        message: str | None = None,
        progress: float | None = None,
    ) -> list[JobStage]:
        """Finalize any still-running stages so no attempt leaves stale work."""
        rows = conn.execute(
            "SELECT * FROM job_stages WHERE job_id = ? AND status = ? ORDER BY id ASC",
            (str(job_id), STAGE_STATUS_RUNNING),
        ).fetchall()
        closed: list[JobStage] = []
        for stage_row in rows:
            new_progress = progress
            if new_progress is None:
                if status == STAGE_STATUS_SUCCEEDED:
                    new_progress = 1.0
                else:
                    new_progress = stage_row["progress"]
            if status == STAGE_STATUS_SUCCEEDED:
                error_json = None
            elif error is not None:
                error_json = _encode_error(error)
            elif status == STAGE_STATUS_FAILED:
                error_json = _encode_error({"message": message or "阶段中断"})
            else:
                error_json = None
            new_message = str(stage_row["message"] or "") if message is None else str(message)
            conn.execute(
                """
                UPDATE job_stages
                   SET status = ?, progress = ?, message = ?, error_json = ?,
                       finished_at = ?, updated_at = ?
                 WHERE id = ?
                """,
                (
                    status,
                    None if new_progress is None else float(new_progress),
                    new_message,
                    error_json,
                    now_iso,
                    now_iso,
                    int(stage_row["id"]),
                ),
            )
            updated = self._fetch_stage_row(conn, int(stage_row["id"]))
            self._append_stage_event(conn, updated)
            closed.append(self._row_to_stage(updated))
        return closed
