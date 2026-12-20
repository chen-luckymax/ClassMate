"""Domain errors used by the local backend.

Repositories raise these explicitly instead of swallowing failures; the API
layer maps them to a single error envelope.
"""

from __future__ import annotations

from typing import Any


class ClassMateError(Exception):
    code = "internal_error"
    status_code = 500

    def __init__(self, message: str = "", *, details: Any = None, code: str | None = None, status_code: int | None = None):
        self.message = str(message or self.__class__.__name__)
        self.details = details
        if code:
            self.code = code
        if status_code is not None:
            self.status_code = status_code
        super().__init__(self.message)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details is not None:
            payload["details"] = self.details
        return payload


class ValidationError(ClassMateError):
    code = "validation_error"
    status_code = 400


class NotFoundError(ClassMateError):
    code = "not_found"
    status_code = 404


class ConflictError(ClassMateError):
    code = "conflict"
    status_code = 409


class StorageError(ClassMateError):
    code = "storage_error"
    status_code = 500


class MigrationError(StorageError):
    code = "migration_error"


class SchemaVersionError(MigrationError):
    code = "schema_version_unsupported"