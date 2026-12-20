"""Ingestion job creation service (B2 step 1).

The API layer stays thin: this module validates the request, normalizes the
idempotency key and creates a durable ``ingestion`` job through the existing
JobRepository. The actual source adapters attach to the job in B2 step 2.
"""

from __future__ import annotations

from typing import Any

from ..core import ClassMateError, Database, ValidationError
from ..jobs import Job, JobRepository
from ..scenarios import SCENARIOS

INGESTION_JOB_KIND = "ingestion"
MAX_SOURCE_LENGTH = 2048
MAX_IDEMPOTENCY_KEY_LENGTH = 128
_ALLOWED_MODES = {"run", "quick"}


def validate_source(value: Any) -> str:
    """Trim and validate a URL or local path; rejects empty/control input."""
    if not isinstance(value, str):
        raise ValidationError("source 必须是字符串", details={"field": "source"})
    source = value.strip()
    if not source:
        raise ValidationError("source 不能为空", details={"field": "source"})
    if len(source) > MAX_SOURCE_LENGTH:
        raise ValidationError(
            "source 过长", details={"field": "source", "max_length": MAX_SOURCE_LENGTH}
        )
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in source):
        raise ValidationError("source 不能包含控制字符", details={"field": "source"})
    return source


def normalize_idempotency_key(value: Any) -> str | None:
    """Return a stripped key or None; keys must be short printable text."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValidationError("idempotency_key 必须是字符串", details={"field": "idempotency_key"})
    key = value.strip()
    if not key:
        return None
    if len(key) > MAX_IDEMPOTENCY_KEY_LENGTH:
        raise ValidationError(
            "idempotency_key 过长",
            details={"field": "idempotency_key", "max_length": MAX_IDEMPOTENCY_KEY_LENGTH},
        )
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in key):
        raise ValidationError(
            "idempotency_key 不能包含控制字符", details={"field": "idempotency_key"}
        )
    return key


def resolve_idempotency_key(header_value: Any, body_value: Any) -> str | None:
    """Prefer the HTTP header; reject header/body values that disagree."""
    header = normalize_idempotency_key(header_value)
    body = normalize_idempotency_key(body_value)
    if header is not None and body is not None and header != body:
        raise ValidationError(
            "Idempotency-Key 与请求体 idempotency_key 不一致",
            details={"field": "idempotency_key"},
        )
    return header if header is not None else body


def normalize_scenario(value: Any) -> str | None:
    """Validate an optional scenario key; omitted keeps legacy worker default."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValidationError("scenario 必须是字符串", details={"field": "scenario"})
    key = value.strip().lower()
    if not key:
        return None
    if key not in SCENARIOS:
        raise ValidationError(
            "scenario 不合法",
            details={"field": "scenario", "allowed": sorted(SCENARIOS)},
        )
    return key


def create_ingestion_job(
    db: Database,
    *,
    source: str,
    mode: str = "run",
    idempotency_key: str | None = None,
    scenario: str | None = None,
) -> Job:
    """Create (or idempotently return) an ``ingestion`` job."""
    clean_source = validate_source(source)
    clean_mode = str(mode or "").strip().lower()
    if clean_mode not in _ALLOWED_MODES:
        raise ValidationError(
            "mode 不合法", details={"field": "mode", "allowed": sorted(_ALLOWED_MODES)}
        )
    clean_key = normalize_idempotency_key(idempotency_key)
    clean_scenario = normalize_scenario(scenario)
    payload: dict[str, Any] = {"source": clean_source, "mode": clean_mode}
    if clean_scenario is not None:
        payload["scenario"] = clean_scenario
    job = JobRepository(db).create(INGESTION_JOB_KIND, payload, idempotency_key=clean_key)
    if clean_key is not None and job.payload != payload:
        raise ClassMateError(
            "Idempotency-Key 已用于不同的导入请求",
            code="idempotency_conflict",
            status_code=409,
            details={"idempotency_key": clean_key, "job_id": job.id},
        )
    return job