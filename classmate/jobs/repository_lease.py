"""Leasing, claiming and cancellation mixin for :class:`JobRepository`."""

from __future__ import annotations

import sqlite3
from datetime import timedelta
from typing import Any

from .models import (
    EVENT_JOB_FAILED,
    EVENT_JOB_UPDATED,
    JOB_STATUS_CANCELLED,
    JOB_STATUS_FAILED,
    JOB_STATUS_QUEUED,
    JOB_STATUS_RUNNING,
    STAGE_STATUS_CANCELLED,
    STAGE_STATUS_FAILED,
    TERMINAL_JOB_STATUSES,
    InvalidJobStateError,
    Job,
)
from .repository_support import (
    _decode_dict,
    _encode_error,
    _iso,
    _require_text,
    _validate_lease_seconds,
)


class JobLeaseMixin:
    """Queue ownership: claim, renew, cancel.

    Methods call ``self._append_job_event`` (defined on the repository) so the
    ``classmate.jobs.repository.append_event`` patch point remains effective.
    """

    # ---- claim / lease ---------------------------------------------------

    def claim_next(self, worker_id: str, lease_seconds: int | float = 60) -> Job | None:
        clean_worker = _require_text(worker_id, "worker_id")
        lease = _validate_lease_seconds(lease_seconds)

        with self.db.transaction() as conn:
            now_dt, now_iso = self._now()
            lease_until = _iso(now_dt + timedelta(seconds=lease))

            while True:
                row = conn.execute(
                    """
                    SELECT * FROM jobs
                     WHERE status = ?
                        OR (
                              status = ?
                          AND (
                                lease_expires_at IS NULL
                             OR lease_expires_at = ''
                             OR lease_expires_at <= ?
                          )
                        )
                     ORDER BY created_at ASC, rowid ASC
                     LIMIT 1
                    """,
                    (JOB_STATUS_QUEUED, JOB_STATUS_RUNNING, now_iso),
                ).fetchone()
                if row is None:
                    return None

                job_id = str(row["id"])

                # A cancelled task must never be executed again, even if a
                # worker died before acknowledging the request.
                if bool(row["cancel_requested"]):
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
                        self._job_event_payload(updated, action="cancelled", reason="cancel_requested"),
                    )
                    continue

                new_attempt = int(row["attempt"] or 0) + 1
                max_attempts = int(row["max_attempts"] or 1)
                if new_attempt > max_attempts:
                    previous_error = _decode_dict(row["error_json"])
                    failure = {
                        "code": "max_attempts_exceeded",
                        "type": "MaxAttemptsExceeded",
                        "message": f"任务已超过最大尝试次数（{max_attempts}）",
                    }
                    if previous_error:
                        failure["last_error"] = previous_error
                    self._close_running_stages(
                        conn,
                        job_id,
                        STAGE_STATUS_FAILED,
                        now_iso,
                        error=failure,
                        message="超过最大尝试次数",
                    )
                    conn.execute(
                        """
                        UPDATE jobs
                           SET status = ?, attempt = ?, error_json = ?, worker_id = '',
                               lease_expires_at = NULL, finished_at = ?, updated_at = ?
                         WHERE id = ?
                        """,
                        (
                            JOB_STATUS_FAILED,
                            new_attempt,
                            _encode_error(failure),
                            now_iso,
                            now_iso,
                            job_id,
                        ),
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
                            retryable=False,
                            reason="max_attempts_exceeded",
                        ),
                    )
                    continue

                was_running = str(row["status"]) == JOB_STATUS_RUNNING
                if was_running:
                    self._close_running_stages(
                        conn,
                        job_id,
                        STAGE_STATUS_FAILED,
                        now_iso,
                        error={
                            "code": "lease_expired",
                            "message": "worker 租约过期，阶段被中断",
                        },
                        message="租约过期",
                    )

                started_at = row["started_at"] or now_iso
                conn.execute(
                    """
                    UPDATE jobs
                       SET status = ?, attempt = ?, worker_id = ?,
                           lease_expires_at = ?, started_at = ?,
                           finished_at = NULL, updated_at = ?
                     WHERE id = ?
                    """,
                    (
                        JOB_STATUS_RUNNING,
                        new_attempt,
                        clean_worker,
                        lease_until,
                        started_at,
                        now_iso,
                        job_id,
                    ),
                )
                updated = self._fetch_job_row(conn, job_id)
                self._append_job_event(
                    conn,
                    EVENT_JOB_UPDATED,
                    job_id,
                    self._job_event_payload(
                        updated,
                        action="reclaimed" if was_running else "claimed",
                        previous_status=str(row["status"]),
                    ),
                )
                return self._job_with_stages(conn, updated)

    def renew_lease(
        self,
        job_id: str,
        worker_id: str,
        lease_seconds: int | float = 60,
        *,
        attempt: int | None = None,
    ) -> Job:
        clean_worker = _require_text(worker_id, "worker_id")
        lease = _validate_lease_seconds(lease_seconds)
        with self.db.transaction() as conn:
            row = self._require_running_owner(conn, job_id, clean_worker, attempt, "续租")
            now_dt, now_iso = self._now()
            lease_until = _iso(now_dt + timedelta(seconds=lease))
            conn.execute(
                "UPDATE jobs SET lease_expires_at = ?, updated_at = ? WHERE id = ?",
                (lease_until, now_iso, str(row["id"])),
            )
            updated = self._fetch_job_row(conn, str(row["id"]))
            return self._job_with_stages(conn, updated)

    # ---- cancellation ----------------------------------------------------

    def request_cancel(self, job_id: str) -> Job:
        with self.db.transaction() as conn:
            row = self._fetch_job_row(conn, job_id)
            job_id = str(row["id"])
            status = str(row["status"])
            if status in TERMINAL_JOB_STATUSES:
                return self._job_with_stages(conn, row)

            _, now_iso = self._now()
            if status == JOB_STATUS_QUEUED:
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
                    self._job_event_payload(updated, action="cancelled", reason="cancel_requested"),
                )
                return self._job_with_stages(conn, updated)

            if status == JOB_STATUS_RUNNING:
                if bool(row["cancel_requested"]):
                    return self._job_with_stages(conn, row)
                conn.execute(
                    "UPDATE jobs SET cancel_requested = 1, updated_at = ? WHERE id = ?",
                    (now_iso, job_id),
                )
                updated = self._fetch_job_row(conn, job_id)
                self._append_job_event(
                    conn,
                    EVENT_JOB_UPDATED,
                    job_id,
                    self._job_event_payload(updated, action="cancel_requested"),
                )
                return self._job_with_stages(conn, updated)

            raise InvalidJobStateError(
                f"任务当前状态为 {status}，不支持取消",
                details={"job_id": job_id, "status": status},
            )

    def is_cancel_requested(self, job_id: str) -> bool:
        with self.db.read() as conn:
            row = self._fetch_job_row(conn, job_id)
            return bool(row["cancel_requested"]) or str(row["status"]) == JOB_STATUS_CANCELLED

    def mark_cancelled(
        self,
        job_id: str,
        worker_id: str | None = None,
        *,
        attempt: int | None = None,
        message: str = "任务已取消",
    ) -> Job:
        clean_worker = _require_text(worker_id, "worker_id") if worker_id is not None else None
        with self.db.transaction() as conn:
            row = self._fetch_job_row(conn, job_id)
            job_id = str(row["id"])
            status = str(row["status"])
            if status == JOB_STATUS_CANCELLED:
                return self._job_with_stages(conn, row)
            if status in TERMINAL_JOB_STATUSES:
                raise InvalidJobStateError(
                    f"任务当前状态为 {status}，无法标记取消",
                    details={"job_id": job_id, "status": status},
                )
            if clean_worker is not None:
                if status != JOB_STATUS_RUNNING:
                    raise InvalidJobStateError(
                        f"任务当前状态为 {status}，worker 无法标记取消",
                        details={"job_id": job_id, "status": status},
                    )
                self._check_owner(row, worker_id=clean_worker, attempt=attempt, action="取消")
            elif attempt is not None:
                self._check_owner(row, worker_id=None, attempt=attempt, action="取消")

            _, now_iso = self._now()
            self._close_running_stages(
                conn,
                job_id,
                STAGE_STATUS_CANCELLED,
                now_iso,
                message=message,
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
                self._job_event_payload(updated, action="cancelled", message=message),
            )
            return self._job_with_stages(conn, updated)
