"""FastAPI local boundary for the B1 web shell (``/api/v1``)."""

from .app import create_app

__all__ = ["create_app"]