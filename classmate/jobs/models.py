"""Domain models, constants and errors for the local job queue."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from ..core.errors import ClassMateError, ConflictError, NotFoundError, ValidationError


JOB_STATUS_QUEUED = "queued"
JOB_STATUS_RUNNING = "running"
JOB_STATUS_SUCCEEDED = "succeeded"
JOB_STATUS_FAILED = "failed"
JOB_STATUS_CANCELLED = "cancelled"

JOB_STATUSES: frozenset[str] = frozenset(
    {
        JOB_STATUS_QUEUED,
        JOB_STATUS_RUNNING,
        JOB_STATUS_SUCCEEDED,
        JOB_STATUS_FAILED,
        JOB_STATUS_CANCELLED,
    }
)
TERMINAL_JOB_STATUSES: frozenset[str] = frozenset(
    {JOB_STATUS_SUCCEEDED, JOB_STATUS_FAILED, JOB_STATUS_CANCELLED}
)

STAGE_STATUS_RUNNING = "running"
STAGE_STATUS_SUCCEEDED = "succeeded"
STAGE_STATUS_FAILED = "failed"
STAGE_STATUS_CANCELLED = "cancelled"

STAGE_STATUSES: frozenset[str] = frozenset(
    {
        STAGE_STATUS_RUNNING,
        STAGE_STATUS_SUCCEEDED,
        STAGE_STATUS_FAILED,
        STAGE_STATUS_CANCELLED,
    }
)
TERMINAL_STAGE_STATUSES: frozenset[str] = frozenset(
    {STAGE_STATUS_SUCCEEDED, STAGE_STATUS_FAILED, STAGE_STATUS_CANCELLED}
)

EVENT_JOB_CREATED = "job.created"
EVENT_JOB_UPDATED = "job.updated"
EVENT_JOB_STAGE = "job.stage"
EVENT_JOB_COMPLETED = "job.completed"
EVENT_JOB_FAILED = "job.failed"


class JobError(ClassMateError):
    """Base error for job domain failures."""

    code = "job_error"
    status_code = 400


class JobNotFoundError(NotFoundError):
    code = "job_not_found"


class StageNotFoundError(NotFoundError):
    code = "stage_not_found"


class InvalidJobStateError(ConflictError):
    code = "invalid_job_state"


class UnknownJobKindError(ValidationError):
    code = "unknown_job_kind"


class CancelledJob(Exception):
    """Cooperative cancellation signal raised at a safe boundary."""

    def __init__(self, job_id: str = "", *, stage: str = "", message: str = "任务已取消"):
        self.job_id = str(job_id or "")
        self.stage = str(stage or "")
        self.message = str(message or "任务已取消")
        super().__init__(self.message)


class JobHandlerError(Exception):
    """Optional error a handler can raise to control retry/code metadata."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "",
        retryable: bool = False,
        details: Any = None,
    ):
        self.message = str(message or "任务执行失败")
        self.code = str(code or "")
        self.retryable = bool(retryable)
        self.details = details
        super().__init__(self.message)


def error_to_dict(error: Any) -> dict[str, Any]:
    """Normalize an exception/mapping/text into a JSON-safe error object."""
    if error is None:
        return {}
    if isinstance(error, dict):
        data: dict[str, Any] = dict(error)
    elif isinstance(error, BaseException):
        data = {"type": type(error).__name__, "message": str(error) or type(error).__name__}
        code = getattr(error, "code", "")
        if code:
            data["code"] = str(code)
        details = getattr(error, "details", None)
        if details is not None:
            data["details"] = details
    else:
        data = {"message": str(error)}

    try:
        # Guarantee the object can be embedded in an event payload and SQLite JSON.
        return json.loads(json.dumps(data, ensure_ascii=False, default=str))
    except Exception:
        return {"type": "Error", "message": str(error)}


@dataclass(frozen=True)
class JobStage:
    id: int
    job_id: str
    name: str
    status: str = STAGE_STATUS_RUNNING
    progress: float | None = None
    message: str = ""
    error: dict[str, Any] | None = None
    started_at: str | None = None
    finished_at: str | None = None
    created_at: str = ""
    updated_at: str = ""

    @property
    def is_terminal(self) -> bool:
        return self.status in TERMINAL_STAGE_STATUSES

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "job_id": self.job_id,
            "name": self.name,
            "status": self.status,
            "progress": self.progress,
            "message": self.message,
            "error": self.error,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class Job:
    id: str
    kind: str
    status: str = JOB_STATUS_QUEUED
    payload: dict[str, Any] = field(default_factory=dict)
    result: Any = field(default_factory=dict)
    error: dict[str, Any] = field(default_factory=dict)
    progress: float = 0.0
    attempt: int = 0
    max_attempts: int = 3
    cancel_requested: bool = False
    worker_id: str = ""
    lease_expires_at: str | None = None
    idempotency_key: str | None = None
    created_at: str = ""
    started_at: str | None = None
    finished_at: str | None = None
    updated_at: str = ""
    stages: tuple[JobStage, ...] = ()

    @property
    def is_terminal(self) -> bool:
        return self.status in TERMINAL_JOB_STATUSES

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "status": self.status,
            "idempotency_key": self.idempotency_key,
            "payload": self.payload,
            "result": self.result,
            "error": self.error,
            "progress": self.progress,
            "attempt": self.attempt,
            "max_attempts": self.max_attempts,
            "cancel_requested": self.cancel_requested,
            "worker_id": self.worker_id,
            "lease_expires_at": self.lease_expires_at,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "updated_at": self.updated_at,
            "stages": [stage.to_dict() for stage in self.stages],
        }