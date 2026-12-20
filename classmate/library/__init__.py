"""Read models for the local web shell (today / courses / notes / prefs)."""

from .service import get_note, get_preferences, get_today, list_courses, patch_preferences, resolve_run_asset

__all__ = [
    "get_note",
    "get_preferences",
    "get_today",
    "list_courses",
    "patch_preferences",
    "resolve_run_asset",
]