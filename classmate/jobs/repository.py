"""SQLite-backed job repository: state machine, leases, stages and outbox events.

All state changes and their corresponding ``events`` rows happen inside one
``BEGIN IMMEDIATE`` transaction via :class:`classmate.core.Database`.  Callers
never see a job change without its event, and a rolled back transaction leaves
neither behind.

The class is assembled from focused mixins:

* :class:`~classmate.jobs.repository_support.JobRepositorySupport` — row
  mapping, connection helpers and owner checks;
* :class:`~classmate.jobs.repository_lease.JobLeaseMixin` — claim, lease
  renewal and cancellation.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from ..core import Database, append_event, new_id
from ..core.errors import ValidationError
from .models import (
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
    JOB_STATUSES,
    STAGE_STATUS_CANCELLED,
    STAGE_STATUS_FAILED,
    STAGE_STATUS_RUNNING,
    STAGE_STATUS_SUCCEEDED,
    TERMINAL_JOB_STATUSES,
    TERMINAL_STAGE_STATUSES,
    InvalidJobStateError,
    Job,
    JobStage,
    error_to_dict,
)
from .repository_lease import JobLeaseMixin
from .repository_support import (
    EVENT_SOURCE,
    MAX_LIST_LIMIT,
    JobRepositorySupport,
    _decode_dict,
    _decode_json,
    _decode_stage_error,
    _encode_error,
    _encode_json,
    _iso,
    _require_text,
    _validate_limit,
    _validate_progress,
)


class JobRepository(JobLeaseMixin, JobRepositorySupport):
    """Persistent queue API used by workers, API routes and adapters."""

    # ---- events ----------------------------------------------------------

    def _append_job_event(
        self,
        conn: sqlite3.Connection,
        event_type: str,
        job_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        return append_event(
            conn,
            event_type,
            "job",
            job_id,
            payload,
            source=EVENT_SOURCE,
        )

    # ---- create / read ---------------------------------------------------

    def create(
        self,
        kind: str,
        payload: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
        max_attempts: int = 3,
    ) -> Job:
        clean_kind = _require_text(kind, "kind")
        body = {} if payload is None else payload
        if not isinstance(body, dict):
            raise ValidationError("payload 必须是对象")
        body_json = _encode_json(body, name="payload")
        if isinstance(max_attempts, bool) or not isinstance(max_attempts, int) or max_attempts < 1:
            raise ValidationError("max_attempts 必须是正整数", details={"max_attempts": max_attempts})
        if idempotency_key is None:
            clean_key: str | None = None
        else:
            if not isinstance(idempotency_key, str):
                raise ValidationError("idempotency_key 必须是字符串")
            clean_key = idempotency_key.strip() or None

        with self.db.transaction() as conn:
            if clean_key is not None:
                existing = conn.execute(
                    "SELECT * FROM jobs WHERE idempotency_key = ?",
                    (clean_key,),
                ).fetchone()
                if existing is not None:
                    return self._job_with_stages(conn, existing)

            _, now_iso = self._now()
            job_id = new_id("job")
            conn.execute(
                """
                INSERT INTO jobs (
                  id, kind, status, idempotency_key, payload_json, result_json,
                  error_json, progress, attempt, max_attempts, cancel_requested,
                  worker_id, lease_expires_at, created_at, started_at,
                  finished_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    job_id,
                    clean_kind,
                    JOB_STATUS_QUEUED,
                    clean_key,
                    body_json,
                    "{}",
                    "{}",
                    0.0,
                    0,
                    max_attempts,
                    0,
                    "",
                    None,
                    now_iso,
                    None,
                    None,
                    now_iso,
                ),
            )
            row = self._fetch_job_row(conn, job_id)
            self._append_job_event(
                conn,
                EVENT_JOB_CREATED,
                job_id,
                {
                    "job_id": job_id,
                    "kind": clean_kind,
                    "status": JOB_STATUS_QUEUED,
                    "idempotency_key": clean_key or "",
                    "max_attempts": max_attempts,
                    "payload": body,
                    "created_at": now_iso,
                },
            )
            return self._row_to_job(row, ())

    def get(self, job_id: str) -> Job:
        with self.db.read() as conn:
            row = self._fetch_job_row(conn, job_id)
            return self._job_with_stages(conn, row)

    def list(self, status: str | None = None, limit: int = 50) -> list[Job]:
        if status is not None and status not in JOB_STATUSES:
            raise ValidationError(
                f"非法任务状态：{status}",
                details={"status": status, "allowed": sorted(JOB_STATUSES)},
            )
        clean_limit = _validate_limit(limit)
        with self.db.read() as conn:
            if status is None:
                rows = conn.execute(
                    "SELECT * FROM jobs ORDER BY created_at DESC, rowid DESC LIMIT ?",
                    (clean_limit,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM jobs WHERE status = ? ORDER BY created_at DESC, rowid DESC LIMIT ?",
                    (status, clean_limit),
                ).fetchall()
            job_ids = [str(row["id"]) for row in rows]
            stages_map = self._load_stages(conn, job_ids)
            return [
                self._row_to_job(row, stages_map.get(str(row["id"]), ()))
                for row in rows
            ]

    def list_stages(self, job_id: str) -> list[JobStage]:
        with self.db.read() as conn:
            self._fetch_job_row(conn, job_id)
            stages = self._load_stages(conn, [str(job_id)]).get(str(job_id), ())
            return list(stages)

    # ---- stages / progress ----------------------------------------------

    def start_stage(
        self,
        job_id: str,
        name: str,
        *,
        worker_id: str | None = None,
        attempt: int | None = None,
        message: str = "",
        progress: int | float | None = None,
    ) -> JobStage:
        clean_name = _require_text(name, "name")
        clean_progress = None if progress is None else _validate_progress(progress, "stage progress")
        with self.db.transaction() as conn:
            row = self._fetch_job_row(conn, job_id)
            job_id = str(row["id"])
            if str(row["status"]) != JOB_STATUS_RUNNING:
                raise InvalidJobStateError(
                    f"任务当前状态为 {row['status']}，无法开始阶段",
                    details={"job_id": job_id, "status": str(row["status"])},
                )
            self._check_owner(row, worker_id=worker_id, attempt=attempt, action="开始阶段")
            _, now_iso = self._now()
            cur = conn.execute(
                """
                INSERT INTO job_stages (
                  job_id, name, status, progress, message, error_json,
                  started_at, finished_at, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    job_id,
                    clean_name,
                    STAGE_STATUS_RUNNING,
                    clean_progress,
                    str(message or ""),
                    None,
                    now_iso,
                    None,
                    now_iso,
                    now_iso,
                ),
            )
            stage_row = self._fetch_stage_row(conn, int(cur.lastrowid))
            self._append_stage_event(conn, stage_row)
            return self._row_to_stage(stage_row)

    def finish_stage(
        self,
        stage_id: int,
        status: str = STAGE_STATUS_SUCCEEDED,
        *,
        progress: int | float | None = None,
        message: str | None = None,
        error: Any = None,
        worker_id: str | None = None,
        attempt: int | None = None,
    ) -> JobStage:
        if status not in TERMINAL_STAGE_STATUSES:
            raise ValidationError(
                f"非法阶段结束状态：{status}",
                details={"status": status, "allowed": sorted(TERMINAL_STAGE_STATUSES)},
            )
        clean_progress = None if progress is None else _validate_progress(progress, "stage progress")
        with self.db.transaction() as conn:
            stage_row = self._fetch_stage_row(conn, stage_id)
            if str(stage_row["status"]) != STAGE_STATUS_RUNNING:
                raise InvalidJobStateError(
                    f"任务阶段当前状态为 {stage_row['status']}，无法结束",
                    details={"stage_id": int(stage_row["id"]), "status": str(stage_row["status"])},
                )
            job_row = self._fetch_job_row(conn, str(stage_row["job_id"]))
            if str(job_row["status"]) != JOB_STATUS_RUNNING:
                raise InvalidJobStateError(
                    f"任务当前状态为 {job_row['status']}，无法结束阶段",
                    details={"job_id": str(job_row["id"]), "status": str(job_row["status"])},
                )
            self._check_owner(job_row, worker_id=worker_id, attempt=attempt, action="结束阶段")

            _, now_iso = self._now()
            if clean_progress is None:
                if status == STAGE_STATUS_SUCCEEDED:
                    final_progress = 1.0
                else:
                    final_progress = stage_row["progress"]
                    if final_progress is not None:
                        final_progress = float(final_progress)
            else:
                final_progress = clean_progress

            if status == STAGE_STATUS_SUCCEEDED:
                error_json = None
            elif error is not None:
                error_json = _encode_error(error)
            elif status == STAGE_STATUS_FAILED:
                error_json = _encode_error({"message": message or "阶段失败"})
            else:
                error_json = None

            final_message = str(stage_row["message"] or "") if message is None else str(message)
            conn.execute(
                """
                UPDATE job_stages
                   SET status = ?, progress = ?, message = ?, error_json = ?,
                       finished_at = ?, updated_at = ?
                 WHERE id = ?
                """,
                (
                    status,
                    None if final_progress is None else float(final_progress),
                    final_message,
                    error_json,
                    now_iso,
                    now_iso,
                    int(stage_row["id"]),
                ),
            )
            updated = self._fetch_stage_row(conn, int(stage_row["id"]))
            self._append_stage_event(conn, updated)
            return self._row_to_stage(updated)

    def update_progress(
        self,
        job_id: str,
        progress: int | float,
        *,
        message: str = "",
        worker_id: str | None = None,
        attempt: int | None = None,
        stage_id: int | None = None,
        stage_progress: int | float | None = None,
    ) -> Job:
        clean_progress = _validate_progress(progress, "progress")
        clean_stage_progress = (
            None if stage_progress is None else _validate_progress(stage_progress, "stage_progress")
        )
        with self.db.transaction() as conn:
            row = self._fetch_job_row(conn, job_id)
            job_id = str(row["id"])
            if str(row["status"]) != JOB_STATUS_RUNNING:
                raise InvalidJobStateError(
                    f"任务当前状态为 {row['status']}，无法更新进度",
                    details={"job_id": job_id, "status": str(row["status"])},
                )
            self._check_owner(row, worker_id=worker_id, attempt=attempt, action="更新进度")
            _, now_iso = self._now()
            message_text = str(message or "")
            conn.execute(
                "UPDATE jobs SET progress = ?, updated_at = ? WHERE id = ?",
                (clean_progress, now_iso, job_id),
            )
            updated = self._fetch_job_row(conn, job_id)
            self._append_job_event(
                conn,
                EVENT_JOB_UPDATED,
                job_id,
                self._job_event_payload(updated, action="progress", message=message_text),
            )

            if stage_id is not None:
                stage_row = self._fetch_stage_row(conn, stage_id)
                if str(stage_row["job_id"]) != job_id:
                    raise StageNotFoundError(
                        f"任务阶段不存在于任务 {job_id}：{stage_id}",
                        details={"job_id": job_id, "stage_id": int(stage_id)},
                    )
                if str(stage_row["status"]) != STAGE_STATUS_RUNNING:
                    raise InvalidJobStateError(
                        f"任务阶段当前状态为 {stage_row['status']}，无法更新进度",
                        details={"stage_id": int(stage_row["id"]), "status": str(stage_row["status"])},
                    )
                final_stage_progress = (
                    clean_progress if clean_stage_progress is None else clean_stage_progress
                )
                final_message = str(stage_row["message"] or "") if not message_text else message_text
                conn.execute(
                    "UPDATE job_stages SET progress = ?, message = ?, updated_at = ? WHERE id = ?",
                    (final_stage_progress, final_message, now_iso, int(stage_row["id"])),
                )
                updated_stage = self._fetch_stage_row(conn, int(stage_row["id"]))
                self._append_stage_event(conn, updated_stage)

            return self._job_with_stages(conn, updated)

    def update_stage_progress(
        self,
        stage_id: int,
        progress: int | float,
        *,
        message: str | None = None,
        worker_id: str | None = None,
        attempt: int | None = None,
    ) -> JobStage:
        clean_progress = _validate_progress(progress, "stage progress")
        with self.db.transaction() as conn:
            stage_row = self._fetch_stage_row(conn, stage_id)
            if str(stage_row["status"]) != STAGE_STATUS_RUNNING:
                raise InvalidJobStateError(
                    f"任务阶段当前状态为 {stage_row['status']}，无法更新进度",
                    details={"stage_id": int(stage_row["id"]), "status": str(stage_row["status"])},
                )
            job_row = self._fetch_job_row(conn, str(stage_row["job_id"]))
            if str(job_row["status"]) != JOB_STATUS_RUNNING:
                raise InvalidJobStateError(
                    f"任务当前状态为 {job_row['status']}，无法更新阶段进度",
                    details={"job_id": str(job_row["id"]), "status": str(job_row["status"])},
                )
            self._check_owner(job_row, worker_id=worker_id, attempt=attempt, action="更新阶段进度")
            _, now_iso = self._now()
            final_message = str(stage_row["message"] or "") if message is None else str(message)
            conn.execute(
                "UPDATE job_stages SET progress = ?, message = ?, updated_at = ? WHERE id = ?",
                (clean_progress, final_message, now_iso, int(stage_row["id"])),
            )
            updated = self._fetch_stage_row(conn, int(stage_row["id"]))
            self._append_stage_event(conn, updated)
            return self._row_to_stage(updated)

    # ---- completion / failure -------------------------------------------

    def complete(
        self,
        job_id: str,
        worker_id: str,
        result: Any = None,
        *,
        attempt: int | None = None,
    ) -> Job:
        clean_worker = _require_text(worker_id, "worker_id")
        result_value = {} if result is None else result
        result_json = _encode_json(result_value, name="result")

        with self.db.transaction() as conn:
            row = self._require_running_owner(conn, job_id, clean_worker, attempt, "完成任务")
            job_id = str(row["id"])
            _, now_iso = self._now()
            if bool(row["cancel_requested"]):
                # Cancellation arrived before the terminal transition; honour it
                # instead of leaving a succeeded row with cancel_requested=1.
                self._close_running_stages(
                    conn,
                    job_id,
                    STAGE_STATUS_CANCELLED,
                    now_iso,
                    message="任务已取消",
                )
                conn.execute(
                    """
                    UPDATE jobs
                       SET status = ?, cancel_requested = 1, worker_id = '',
                           lease_expires_at = NULL, finished_at = ?, updated_at = ?
                     WHERE id = ?
                    """,
                    (JOB_STATUS_CANCELLED, now_iso, now_iso, job_id),
                )
                updated = self._fetch_job_row(conn, job_id)
                self._append_job_event(
                    conn,
                    EVENT_JOB_UPDATED,
                    job_id,
                    self._job_event_payload(
                        updated,
                        action="cancelled",
                        reason="cancel_requested",
                    ),
                )
                return self._job_with_stages(conn, updated)

            self._close_running_stages(
                conn,
                job_id,
                STAGE_STATUS_SUCCEEDED,
                now_iso,
                progress=1.0,
            )
            conn.execute(
                """
                UPDATE jobs
                   SET status = ?, result_json = ?, error_json = '{}',
                       progress = 1.0, worker_id = '', lease_expires_at = NULL,
                       finished_at = ?, updated_at = ?
                 WHERE id = ?
                """,
                (JOB_STATUS_SUCCEEDED, result_json, now_iso, now_iso, job_id),
            )
            updated = self._fetch_job_row(conn, job_id)
            self._append_job_event(
                conn,
                EVENT_JOB_COMPLETED,
                job_id,
                self._job_event_payload(
                    updated,
                    action="completed",
                    result=result_value,
                    finished_at=now_iso,
                ),
            )
            return self._job_with_stages(conn, updated)

    def fail(
        self,
        job_id: str,
        worker_id: str,
        error: Any,
        retryable: bool = False,
        *,
        attempt: int | None = None,
    ) -> Job:
        clean_worker = _require_text(worker_id, "worker_id")
        failure = error_to_dict(error)

        with self.db.transaction() as conn:
            row = self._require_running_owner(conn, job_id, clean_worker, attempt, "标记失败")
            job_id = str(row["id"])
            _, now_iso = self._now()
            current_attempt = int(row["attempt"] or 0)
            max_attempts = int(row["max_attempts"] or 1)
            cancel_requested = bool(row["cancel_requested"])

            if cancel_requested:
                # Cancellation wins over both retry and terminal failure so a
                # cancelled job can never be requeued or show failed+cancelled.
                self._close_running_stages(
                    conn,
                    job_id,
                    STAGE_STATUS_CANCELLED,
                    now_iso,
                    message="任务已取消",
                )
                conn.execute(
                    """
                    UPDATE jobs
                       SET status = ?, cancel_requested = 1, error_json = ?,
                           worker_id = '', lease_expires_at = NULL,
                           finished_at = ?, updated_at = ?
                     WHERE id = ?
                    """,
                    (JOB_STATUS_CANCELLED, _encode_error(failure), now_iso, now_iso, job_id),
                )
                updated = self._fetch_job_row(conn, job_id)
                self._append_job_event(
                    conn,
                    EVENT_JOB_UPDATED,
                    job_id,
                    self._job_event_payload(
                        updated,
                        action="cancelled",
                        reason="cancel_requested",
                        error=failure,
                    ),
                )
                return self._job_with_stages(conn, updated)

            if bool(retryable) and current_attempt < max_attempts:
                self._close_running_stages(
                    conn,
                    job_id,
                    STAGE_STATUS_FAILED,
                    now_iso,
                    error=failure,
                    message="任务失败，等待重试",
                )
                conn.execute(
                    """
                    UPDATE jobs
                       SET status = ?, error_json = ?, progress = 0.0,
                           worker_id = '', lease_expires_at = NULL,
                           started_at = NULL, finished_at = NULL, updated_at = ?
                     WHERE id = ?
                    """,
                    (JOB_STATUS_QUEUED, _encode_error(failure), now_iso, job_id),
                )
                updated = self._fetch_job_row(conn, job_id)
                self._append_job_event(
                    conn,
                    EVENT_JOB_UPDATED,
                    job_id,
                    self._job_event_payload(
                        updated,
                        action="retry_scheduled",
                        error=failure,
                        retryable=True,
                        will_retry=True,
                    ),
                )
                return self._job_with_stages(conn, updated)

            self._close_running_stages(
                conn,
                job_id,
                STAGE_STATUS_FAILED,
                now_iso,
                error=failure,
            )
            conn.execute(
                """
                UPDATE jobs
                   SET status = ?, error_json = ?, worker_id = '',
                       lease_expires_at = NULL, finished_at = ?, updated_at = ?
                 WHERE id = ?
                """,
                (JOB_STATUS_FAILED, _encode_error(failure), now_iso, now_iso, job_id),
            )
            updated = self._fetch_job_row(conn, job_id)
            self._append_job_event(
                conn,
                EVENT_JOB_FAILED,
                job_id,
                self._job_event_payload(
                    updated,
                    action="failed",
                    error=failure,
                    retryable=bool(retryable),
                    max_attempts_exhausted=current_attempt >= max_attempts,
                    finished_at=now_iso,
                ),
            )
            return self._job_with_stages(conn, updated)
