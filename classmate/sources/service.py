"""Persist a resolved SourceDescriptor into sources/media/courses/episodes."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Sequence

from ..core import Database, ValidationError, append_event, now_iso
from .adapters import resolve_source
from .descriptor_store import (
    _sanitize_metadata,
    prepare_descriptor,
    upsert_course,
    upsert_episode,
    upsert_media,
    upsert_source,
)
from .models import SourceDescriptor


def store_source_descriptor(db: Database, descriptor: SourceDescriptor) -> dict[str, Any]:
    """Upsert one descriptor and return the stored row ids.

    All writes happen in one transaction; a ``source.resolved`` event is only
    emitted when a row actually changed (re-resolving is idempotent).
    """
    plan = prepare_descriptor(descriptor)
    now = now_iso()
    with db.transaction() as conn:
        source_id, source_changed = upsert_source(conn, descriptor, plan, now)
        media_id, media_key, media_changed = upsert_media(conn, descriptor, plan, source_id, now)
        course_id, course_changed = upsert_course(conn, descriptor, plan, now)
        episode_id, episode_changed = upsert_episode(conn, descriptor, course_id, media_id, media_key, now)

        if source_changed or media_changed or course_changed or episode_changed:
            append_event(
                conn,
                "source.resolved",
                "source",
                source_id,
                {**plan.source_payload, "media_id": media_id, "course_id": course_id, "episode_id": episode_id},
                source="sources",
            )
    descriptor_dict = descriptor.to_dict()
    descriptor_dict["metadata"] = plan.clean_metadata
    return {
        "descriptor": descriptor_dict,
        "source_id": source_id,
        "media_id": media_id,
        "course_id": course_id,
        "episode_id": episode_id,
    }


def resolve_and_store_source(
    db: Database,
    source: str,
    *,
    metadata: dict[str, Any] | None = None,
    allowed_roots: Sequence[Path] | None = None,
) -> dict[str, Any]:
    if metadata is not None:
        if not isinstance(metadata, dict):
            raise ValidationError("metadata 必须是对象", details={"field": "metadata"})
        _sanitize_metadata(metadata)
    clean_source = source.strip() if isinstance(source, str) else source
    if isinstance(clean_source, str) and not allowed_roots:
        is_url = bool(re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", clean_source))
        try:
            is_local_file = not is_url and Path(clean_source).expanduser().is_file()
        except OSError:
            is_local_file = False
        if is_local_file:
            raise ValidationError("本地来源必须提供 allowed_roots", details={"field": "source"})
    descriptor = resolve_source(source, metadata, allowed_roots=allowed_roots)
    return store_source_descriptor(db, descriptor)