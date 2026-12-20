"""Idempotent import of legacy ClassMate files into the SQLite local core.

Only reads the old JSON/Markdown files; never modifies them. Re-running is safe:
rows use stable keys and ``legacy_imports`` records a content hash of the whole
legacy bundle plus per-source hashes/ownership for the files that can change
independently (learner/review/focus/videos).

The per-source importers live in :mod:`classmate.legacy_import_record` and
:mod:`classmate.legacy_import_runs`; this module keeps the public orchestrator
and the test patch points ``_safe_json`` / ``_IMPORTER_VERSION``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .core import Database, append_event, now_iso
from .legacy_import_common import _bundle_hash
from .legacy_import_record import (
    _import_focus as _import_focus_impl,
    _import_learner as _import_learner_impl,
    _import_review as _import_review_impl,
)
from .legacy_import_runs import _import_runs as _import_runs_impl, _page_num

# Bump when an importer's interpretation of unchanged legacy files changes so
# already-imported rows are refreshed once without requiring force=True.
_IMPORTER_VERSION = 3


def _safe_json(
    path: Path,
    warnings: list[str],
    label: str,
    failures: list[str] | None = None,
) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        warnings.append(f"{label} 读取失败：{exc}")
        if failures is not None:
            failures.append(f"{label} 读取失败")
        return None
    except ValueError as exc:
        warnings.append(f"{label} 读取失败：{exc}")
        return None
    if not isinstance(data, dict):
        warnings.append(f"{label} 不是 JSON 对象，已跳过")
        return None
    return data


def _import_learner(conn, root: Path, warnings: list[str], counts: dict[str, int], **kwargs: Any) -> None:
    _import_learner_impl(
        conn, root, warnings, counts, safe_json=_safe_json, importer_version=_IMPORTER_VERSION, **kwargs
    )


def _import_review(conn, data_dir: Path, warnings: list[str], counts: dict[str, int], **kwargs: Any) -> None:
    _import_review_impl(
        conn, data_dir, warnings, counts, safe_json=_safe_json, importer_version=_IMPORTER_VERSION, **kwargs
    )


def _import_focus(conn, data_dir: Path, warnings: list[str], counts: dict[str, int], **kwargs: Any) -> None:
    _import_focus_impl(
        conn, data_dir, warnings, counts, safe_json=_safe_json, importer_version=_IMPORTER_VERSION, **kwargs
    )


def _import_runs(
    conn, root: Path, data_dir: Path, warnings: list[str], counts: dict[str, int], **kwargs: Any
) -> None:
    _import_runs_impl(
        conn,
        root,
        data_dir,
        warnings,
        counts,
        safe_json=_safe_json,
        importer_version=_IMPORTER_VERSION,
        **kwargs,
    )


def import_legacy_data(db: Database, settings: Any, *, data_dir: str | Path | None = None, force: bool = False) -> dict[str, Any]:
    """Import legacy JSON/run data into the SQLite core; returns a report dict."""
    root = Path(getattr(settings, "root", Path.cwd())).resolve()
    data_path = Path(data_dir) if data_dir else Path(settings.data_dir)
    db.initialize()
    bundle_hash = _bundle_hash(root, data_path)
    warnings: list[str] = []
    failures: list[str] = []
    counts = {
        "learner_profile": 0, "concepts": 0, "pitfalls": 0, "review_items": 0,
        "focus_sessions": 0, "sources": 0, "media": 0, "courses": 0, "course_episodes": 0, "notes": 0,
    }
    with db.read() as conn:
        row = conn.execute(
            "SELECT source_hash, summary_json FROM legacy_imports WHERE source_name = 'bundle'"
        ).fetchone()
    bundle_summary: dict[str, Any] = {}
    if row:
        try:
            parsed = json.loads(row["summary_json"] or "{}")
            if isinstance(parsed, dict):
                bundle_summary = parsed
        except (TypeError, ValueError):
            bundle_summary = {}
    if (
        row
        and row["source_hash"] == bundle_hash
        and not force
        and bundle_summary.get("importer_version") == _IMPORTER_VERSION
    ):
        return {"ok": True, "unchanged": True, "bundle_hash": bundle_hash, "imported": counts, "warnings": []}

    with db.transaction() as conn:
        _import_learner(conn, root, warnings, counts, force=force, failures=failures)
        _import_review(conn, data_path, warnings, counts, force=force, failures=failures)
        _import_focus(conn, data_path, warnings, counts, force=force, failures=failures)
        _import_runs(conn, root, data_path, warnings, counts, force=force, failures=failures)
        now = now_iso()
        if not failures:
            # Only mark the bundle as imported when every source was readable;
            # transient I/O failures should be retried on the next boot.
            conn.execute(
                "INSERT INTO legacy_imports (source_name, source_hash, imported_at, summary_json) VALUES ('bundle', ?, ?, ?) "
                "ON CONFLICT(source_name) DO UPDATE SET source_hash=excluded.source_hash, imported_at=excluded.imported_at, summary_json=excluded.summary_json",
                (
                    bundle_hash,
                    now,
                    json.dumps(
                        {"counts": counts, "warnings": warnings, "importer_version": _IMPORTER_VERSION},
                        ensure_ascii=False,
                    ),
                ),
            )
        append_event(
            conn,
            "legacy.imported",
            "bundle",
            "legacy",
            {
                "counts": counts,
                "warnings": len(warnings),
                "failures": failures,
                "complete": not failures,
            },
            source="legacy_import",
        )
    result = {
        "ok": True,
        "unchanged": False,
        "bundle_hash": bundle_hash,
        "imported": counts,
        "warnings": warnings,
    }
    if failures:
        result["degraded"] = True
        result["failures"] = failures
    return result


def ensure_legacy_imported(db: Database, settings: Any) -> dict[str, Any]:
    return import_legacy_data(db, settings)
