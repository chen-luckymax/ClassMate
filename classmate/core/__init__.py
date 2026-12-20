"""Local backend core: database, migrations, errors and event envelopes."""

from .clock import new_id, now_iso
from .db import Database
from .errors import (
    ClassMateError,
    ConflictError,
    MigrationError,
    NotFoundError,
    SchemaVersionError,
    StorageError,
    ValidationError,
)
from .events import append_event, latest_event_id, list_events, row_to_event

__all__ = [
    "ClassMateError",
    "ConflictError",
    "Database",
    "MigrationError",
    "NotFoundError",
    "SchemaVersionError",
    "StorageError",
    "ValidationError",
    "append_event",
    "latest_event_id",
    "list_events",
    "new_id",
    "now_iso",
    "row_to_event",
]