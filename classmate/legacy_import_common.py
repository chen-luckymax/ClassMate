"""Shared filesystem hashing and legacy_imports bookkeeping helpers."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def _hash(text: str, length: int = 12) -> str:
    return hashlib.sha1(str(text).encode("utf-8")).hexdigest()[:length]


def _file_hash(path: Path) -> str:
    if not path.is_file():
        return ""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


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


def _rel(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        return str(path)


def _video_entries(data_dir: Path) -> list[Path]:
    """Candidate video folders and their import-relevant files, deterministic."""
    videos = data_dir / "videos"
    entries: list[Path] = []
    if not videos.is_dir():
        return entries
    try:
        folders = sorted(videos.iterdir(), key=lambda p: p.name)
    except OSError:
        return entries
    for folder in folders:
        try:
            is_dir = folder.is_dir()
        except OSError:
            continue
        if not is_dir or ".bak-" in folder.name or folder.name.startswith("."):
            continue
        entries.append(folder)
        for name in ("run.json", "timeline.json", "note.md"):
            entries.append(folder / name)
    return entries


def _hash_entries(root: Path, entries: list[Path]) -> str:
    digest = hashlib.sha256()
    for path in sorted(entries, key=lambda p: _rel(p, root)):
        rel = _rel(path, root)
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        try:
            is_file = path.is_file()
        except OSError:
            is_file = False
        if is_file:
            digest.update(b"F")
            try:
                digest.update(path.read_bytes())
            except OSError:
                digest.update(b"E")
        else:
            digest.update(b"M")
        digest.update(b"\0")
    return digest.hexdigest()


def _bundle_hash(root: Path, data_dir: Path) -> str:
    entries: list[Path] = [
        root / "learner.json",
        data_dir / "pet_review.json",
        data_dir / "pet_focus_log.json",
    ]
    entries.extend(_video_entries(data_dir))
    return _hash_entries(root, entries)


def _videos_hash(root: Path, data_dir: Path) -> str:
    return _hash_entries(root, _video_entries(data_dir))


def _stored_source(conn, name: str) -> tuple[str | None, dict[str, Any]]:
    row = conn.execute(
        "SELECT source_hash, summary_json FROM legacy_imports WHERE source_name = ?",
        (name,),
    ).fetchone()
    if not row:
        return None, {}
    summary: dict[str, Any] = {}
    try:
        parsed = json.loads(row["summary_json"] or "{}")
        if isinstance(parsed, dict):
            summary = parsed
    except (TypeError, ValueError):
        summary = {}
    return str(row["source_hash"] or ""), summary


def _save_source(conn, name: str, source_hash: str, summary: dict[str, Any], now: str) -> None:
    conn.execute(
        "INSERT INTO legacy_imports (source_name, source_hash, imported_at, summary_json) VALUES (?,?,?,?) "
        "ON CONFLICT(source_name) DO UPDATE SET source_hash=excluded.source_hash, "
        "imported_at=excluded.imported_at, summary_json=excluded.summary_json",
        (name, source_hash, now, json.dumps(summary, ensure_ascii=False)),
    )


def _exists(conn, table: str, key_col: str, key: Any) -> bool:
    return conn.execute(
        f"SELECT 1 FROM {table} WHERE {key_col} = ? LIMIT 1",
        (key,),
    ).fetchone() is not None


def _note_key(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("must be string")
    return value.strip()


def _optional_text(item: dict[str, Any], key: str, *, label: str, idx: int, warnings: list[str]) -> tuple[str, bool]:
    """Return (text, ok); a present non-string field is skipped with a warning."""
    value = item.get(key)
    if value is None:
        return "", True
    if not isinstance(value, str):
        warnings.append(f"{label}[{idx}].{key} 字段类型异常，已跳过该条")
        return "", False
    return value.strip(), True
