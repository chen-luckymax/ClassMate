from __future__ import annotations

from pathlib import Path


def _read_version() -> str:
    """VERSION is the single source of truth for this number.

    It used to be a hardcoded "0.1.0" that nobody bumped while the release script
    read VERSION, so the two disagreed for four releases. Reading the file keeps
    one number, and a packaged copy carries the file with it.
    """
    version_file = Path(__file__).resolve().parents[1] / "VERSION"
    try:
        return version_file.read_text(encoding="utf-8-sig").strip() or "0.0.0"
    except OSError:
        return "0.0.0"


__version__ = _read_version()
