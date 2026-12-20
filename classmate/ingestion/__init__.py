"""Video ingestion: API-level job creation and source resolution (B2)."""

from .service import (
    INGESTION_JOB_KIND,
    MAX_IDEMPOTENCY_KEY_LENGTH,
    MAX_SOURCE_LENGTH,
    create_ingestion_job,
    normalize_idempotency_key,
    resolve_idempotency_key,
    validate_source,
)

__all__ = [
    "INGESTION_JOB_KIND",
    "MAX_IDEMPOTENCY_KEY_LENGTH",
    "MAX_SOURCE_LENGTH",
    "create_ingestion_job",
    "normalize_idempotency_key",
    "resolve_idempotency_key",
    "validate_source",
]