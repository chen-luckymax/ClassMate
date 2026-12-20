"""Prepare and upsert a resolved SourceDescriptor into normalized tables.

Kept separate from :mod:`classmate.sources.service` so each step (validation,
source, media, course, episode) is small, testable and easy to reason about.
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from dataclasses import dataclass
from typing import Any

from ..core import ValidationError
from .models import SourceDescriptor


def _legacy_id(prefix: str, value: str) -> str:
    """Match legacy_import's ID shape so both writers share the same rows."""
    return f"{prefix}_{hashlib.sha1(value.encode('utf-8')).hexdigest()[:12]}"


def _sanitize_metadata(value: Any, *, depth: int = 0) -> Any:
    if depth > 12:
        raise ValidationError("metadata 嵌套过深", details={"field": "metadata"})
    if value is None or isinstance(value, (bool, str, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValidationError("metadata 包含非法数值", details={"field": "metadata"})
        return value
    if isinstance(value, dict):
        if len(value) > 2000:
            raise ValidationError("metadata 字段过多", details={"field": "metadata"})
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValidationError("metadata 键必须是字符串", details={"field": "metadata"})
            cleaned[key] = _sanitize_metadata(item, depth=depth + 1)
        return cleaned
    if isinstance(value, (list, tuple)):
        if len(value) > 2000:
            raise ValidationError("metadata 数组过长", details={"field": "metadata"})
        return [_sanitize_metadata(item, depth=depth + 1) for item in value]
    raise ValidationError("metadata 含不可序列化的值", details={"field": "metadata"})


def _dump_json(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True)
    except (TypeError, ValueError) as exc:
        raise ValidationError("metadata 不是合法的 JSON 数据", details={"field": "metadata"}) from exc


@dataclass(frozen=True)
class DescriptorPlan:
    clean_metadata: dict[str, Any]
    source_payload: dict[str, Any]
    source_meta_json: str
    media_meta_json: str
    course_id: str
    explicit_course_title: str
    source_id_candidate: str


def prepare_descriptor(descriptor: SourceDescriptor) -> DescriptorPlan:
    if not isinstance(descriptor, SourceDescriptor):
        raise ValidationError("descriptor 类型不合法")
    if not math.isfinite(descriptor.duration) or descriptor.duration < 0:
        raise ValidationError("duration 不合法", details={"field": "duration"})
    clean_metadata = _sanitize_metadata(dict(descriptor.metadata))
    source_payload = {
        "source_key": descriptor.source_key,
        "platform": descriptor.platform,
        "kind": descriptor.kind,
        "url": descriptor.url,
        "title": descriptor.title,
        "course_key": descriptor.course_key,
        "page": descriptor.page,
    }
    source_meta = dict(clean_metadata)
    if descriptor.uploader:
        source_meta.setdefault("uploader", descriptor.uploader)
    source_meta["capabilities"] = {str(k): bool(v) for k, v in descriptor.capabilities.items()}
    source_meta["subtitle_tracks"] = [track.to_dict() for track in descriptor.subtitle_tracks]
    media_meta = {
        "source_key": descriptor.source_key,
        "platform": descriptor.platform,
        "video_id": descriptor.video_id,
        "bvid": descriptor.bvid,
        "page": descriptor.page,
    }
    explicit_course_title = str(clean_metadata.get("course_title") or clean_metadata.get("series_title") or "").strip()
    course_id_key = descriptor.bvid or descriptor.course_key
    return DescriptorPlan(
        clean_metadata=clean_metadata,
        source_payload=source_payload,
        source_meta_json=_dump_json(source_meta),
        media_meta_json=_dump_json(media_meta),
        course_id=_legacy_id("course", course_id_key),
        explicit_course_title=explicit_course_title,
        source_id_candidate=_legacy_id("src", descriptor.source_key),
    )


def upsert_source(
    conn: sqlite3.Connection, descriptor: SourceDescriptor, plan: DescriptorPlan, now: str
) -> tuple[str, bool]:
    existing = conn.execute(
        "SELECT id, platform, kind, url, title, metadata_json FROM sources WHERE source_key = ?",
        (descriptor.source_key,),
    ).fetchone()
    changed = existing is None or (
        str(existing["platform"]) != descriptor.platform
        or str(existing["kind"]) != descriptor.kind
        or str(existing["url"]) != descriptor.url
        or str(existing["title"]) != descriptor.title
        or str(existing["metadata_json"]) != plan.source_meta_json
    )
    conn.execute(
        "INSERT INTO sources (id, source_key, platform, kind, url, title, metadata_json, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(source_key) DO UPDATE SET platform=excluded.platform, kind=excluded.kind, "
        "url=excluded.url, title=excluded.title, metadata_json=excluded.metadata_json, updated_at=excluded.updated_at",
        (
            plan.source_id_candidate,
            descriptor.source_key,
            descriptor.platform,
            descriptor.kind,
            descriptor.url,
            descriptor.title,
            plan.source_meta_json,
            now,
            now,
        ),
    )
    source_id = str(conn.execute("SELECT id FROM sources WHERE source_key = ?", (descriptor.source_key,)).fetchone()[0])
    return source_id, changed


def upsert_media(
    conn: sqlite3.Connection, descriptor: SourceDescriptor, plan: DescriptorPlan, source_id: str, now: str
) -> tuple[str, str, bool]:
    existing = conn.execute(
        "SELECT id, media_key, source_id, title, duration, local_path, status, metadata_json "
        "FROM media WHERE source_id = ? ORDER BY created_at LIMIT 1",
        (source_id,),
    ).fetchone()
    if existing is None:
        existing = conn.execute(
            "SELECT id, media_key, source_id, title, duration, local_path, status, metadata_json "
            "FROM media WHERE media_key = ? LIMIT 1",
            (descriptor.source_key,),
        ).fetchone()
    if existing is not None:
        media_id = str(existing["id"])
        changed = (
            str(existing["source_id"] or "") != source_id
            or str(existing["title"]) != descriptor.title
            or float(existing["duration"] or 0) != descriptor.duration
            or str(existing["local_path"] or "") != descriptor.local_path
            or str(existing["status"] or "") != "ready"
            or str(existing["metadata_json"] or "") != plan.media_meta_json
        )
        conn.execute(
            "UPDATE media SET source_id=?, title=?, duration=?, local_path=?, status='ready', "
            "metadata_json=?, updated_at=? WHERE id=?",
            (source_id, descriptor.title, descriptor.duration, descriptor.local_path, plan.media_meta_json, now, media_id),
        )
        return media_id, str(existing["media_key"] or descriptor.source_key), changed
    media_id = _legacy_id("media", descriptor.source_key)
    conn.execute(
        "INSERT INTO media (id, source_id, media_key, title, duration, local_path, status, metadata_json, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?, 'ready', ?,?,?)",
        (
            media_id,
            source_id,
            descriptor.source_key,
            descriptor.title,
            descriptor.duration,
            descriptor.local_path,
            plan.media_meta_json,
            now,
            now,
        ),
    )
    return media_id, descriptor.source_key, True


def upsert_course(
    conn: sqlite3.Connection, descriptor: SourceDescriptor, plan: DescriptorPlan, now: str
) -> tuple[str, bool]:
    existing = conn.execute("SELECT id, title FROM courses WHERE id = ?", (plan.course_id,)).fetchone()
    # Keep the first page's title for a multi-part course unless the caller
    # provides an explicit course/series title.
    course_title = plan.explicit_course_title or (
        str(existing["title"]) if existing is not None and str(existing["title"] or "").strip() else descriptor.title
    )
    changed = existing is None or str(existing["title"]) != course_title
    conn.execute(
        "INSERT INTO courses (id, title, subtitle, cover_path, source, created_at, updated_at) "
        "VALUES (?,?, '', '', 'ingestion', ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET title=excluded.title, updated_at=excluded.updated_at",
        (plan.course_id, course_title, now, now),
    )
    return plan.course_id, changed


def upsert_episode(
    conn: sqlite3.Connection, descriptor: SourceDescriptor, course_id: str, media_id: str, media_key: str, now: str
) -> tuple[str, bool]:
    existing = conn.execute(
        "SELECT id, position, title FROM course_episodes WHERE course_id = ? AND media_id = ? LIMIT 1",
        (course_id, media_id),
    ).fetchone()
    if existing is not None:
        episode_id = str(existing["id"])
        changed = (
            int(existing["position"] or 0) != descriptor.page
            or str(existing["title"] or "") != descriptor.title
        )
        conn.execute(
            "UPDATE course_episodes SET position=?, title=? WHERE id=?",
            (descriptor.page, descriptor.title, episode_id),
        )
        return episode_id, changed
    episode_id = _legacy_id("ep", f"{course_id}|{media_key}")
    conn.execute(
        "INSERT INTO course_episodes (id, course_id, media_id, position, title, created_at) "
        "VALUES (?,?,?,?,?,?)",
        (episode_id, course_id, media_id, descriptor.page, descriptor.title, now),
    )
    return episode_id, True