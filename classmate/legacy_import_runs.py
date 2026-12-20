"""Import legacy video/run folders into sources/media/courses/episodes/notes."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .core import append_event, now_iso
from .legacy_import_common import (
    _exists,
    _file_hash,
    _hash,
    _rel,
    _save_source,
    _stored_source,
    _video_entries,
    _videos_hash,
)

_COURSE_SUFFIX_RE = re.compile(r"\s+p\d+.*$", re.IGNORECASE)
_PAGE_RE = re.compile(r"[?&]p=(\d+)")
_VIDEOS_SOURCE = "videos"


def _platform(url: str) -> str:
    host = (urlparse(url).hostname or "").lower() if url else ""
    if "bilibili" in host or host.endswith("b23.tv"):
        return "bilibili"
    if "youtube" in host or host.endswith("youtu.be"):
        return "youtube"
    return "url" if url else "local"


def _course_title(title: str, timeline: dict[str, Any]) -> str:
    explicit = str(timeline.get("course") or "").strip()
    if explicit:
        return explicit
    stripped = _COURSE_SUFFIX_RE.sub("", str(title or "").strip()).strip()
    return stripped or "我的课程"


def _page_num(url: str, title: str, video_id: str) -> int:
    match = _PAGE_RE.search(url or "")
    if match:
        digits = match.group(1)
        return int(digits) if len(digits) <= 9 else 0
    match = re.search(r"_p(\d+)$", str(video_id or ""), re.IGNORECASE)
    if match:
        digits = match.group(1)
        return int(digits) if len(digits) <= 9 else 0
    return 0


def _validate_run_fields(
    folder_name: str,
    timeline: dict[str, Any],
    state: dict[str, Any],
    warnings: list[str],
) -> dict[str, Any] | None:
    """Validate fields used by the importer; bad entries are skipped with a warning."""
    text_fields: dict[str, Any] = {}
    for key in ("title", "course", "source_url", "bvid", "video_id", "local_video", "video_path"):
        value = timeline.get(key)
        if value is None or value == "":
            text_fields[key] = ""
        elif not isinstance(value, str):
            warnings.append(f"{folder_name}/timeline.json 字段 {key} 类型异常，已跳过该视频")
            return None
        else:
            text_fields[key] = value.strip()
    for key in ("source", "status"):
        value = state.get(key)
        if value is None or value == "":
            text_fields[key] = ""
        elif not isinstance(value, str):
            warnings.append(f"{folder_name}/run.json 字段 {key} 类型异常，已跳过该视频")
            return None
        else:
            text_fields[key] = value.strip()

    duration_raw = timeline.get("duration")
    if duration_raw is None or duration_raw == "":
        duration = 0.0
    else:
        if isinstance(duration_raw, bool):
            warnings.append(f"{folder_name}/timeline.json duration 类型异常，已跳过该视频")
            return None
        try:
            duration = float(duration_raw)
        except (TypeError, ValueError):
            warnings.append(f"{folder_name}/timeline.json duration 类型异常，已跳过该视频")
            return None
        if not math.isfinite(duration) or duration < 0:
            warnings.append(f"{folder_name}/timeline.json duration 数值异常，已跳过该视频")
            return None
    return {**text_fields, "duration": duration}


def _load_json_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    try:
        parsed = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _is_b2_source_metadata(raw: Any) -> bool:
    meta = _load_json_dict(raw)
    return "capabilities" in meta and "subtitle_tracks" in meta


def _is_b2_media_metadata(raw: Any) -> bool:
    meta = _load_json_dict(raw)
    return "source_key" in meta or "platform" in meta


def _owned_runs_from_summary(summary: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    raw = summary.get("runs")
    if not isinstance(raw, dict):
        return out
    for run_id, meta in raw.items():
        if not isinstance(run_id, str) or not isinstance(meta, dict):
            continue
        owned_raw = meta.get("owned")
        owned = {}
        for key in ("source", "media", "episode", "note"):
            value = owned_raw.get(key) if isinstance(owned_raw, dict) else None
            # Older summaries predate ownership flags: those rows were all
            # created by the legacy importer.
            owned[key] = True if value is None else bool(value)
        item: dict[str, Any] = {
            key: str(meta.get(key) or "")
            for key in ("media_id", "episode_id", "note_id", "source_id", "course_id")
        }
        item["owned"] = owned
        out[run_id] = item
    return out


def _upsert_run_media(
    conn,
    *,
    source_id: str,
    run_id: str,
    title: str,
    duration: float,
    local_video: str,
    status: str,
    course_id: str,
    course_title: str,
    page: int,
    prev_media_ids: set[str],
    prev_meta: dict[str, Any] | None,
    now: str,
    counts: dict[str, int],
) -> tuple[str, str, dict[str, bool]]:
    """Upsert media/course/episode for one legacy run, reusing a B2 row."""
    legacy_meta = {"run_id": run_id}
    prev_owned = prev_meta.get("owned") if isinstance(prev_meta, dict) else None
    prev_media_id = str(prev_meta.get("media_id") or "") if isinstance(prev_meta, dict) else ""
    prev_episode_id = str(prev_meta.get("episode_id") or "") if isinstance(prev_meta, dict) else ""

    existing_by_key = conn.execute(
        "SELECT id, media_key, title, duration, local_path, status, metadata_json "
        "FROM media WHERE media_key = ?",
        (run_id,),
    ).fetchone()
    if existing_by_key is not None:
        media_id = str(existing_by_key["id"])
        media_owned = bool(prev_owned.get("media", True)) if prev_owned is not None else True
        merged_meta = _load_json_dict(existing_by_key["metadata_json"])
        merged_meta.update(legacy_meta)
        conn.execute(
            "UPDATE media SET source_id=?, title=?, duration=?, local_path=?, status=?, "
            "metadata_json=?, updated_at=? WHERE id=?",
            (source_id, title, duration, local_video, status,
             json.dumps(merged_meta, ensure_ascii=False), now, media_id),
        )
    else:
        # A B2 source adapter may have created this media row first using the
        # same source_id; reuse it instead of duplicating the source. Rows from
        # a previous legacy run (e.g. a renamed folder mapping to the same
        # source_id) are not reused unless they are this same run's previous
        # row; those other rows are pruned by the caller.
        rows = conn.execute(
            "SELECT id, media_key, title, duration, local_path, status, metadata_json "
            "FROM media WHERE source_id = ? ORDER BY created_at",
            (source_id,),
        ).fetchall()
        reusable = next(
            (
                row for row in rows
                if str(row["id"]) == prev_media_id or str(row["id"]) not in prev_media_ids
            ),
            None,
        )
        if reusable is not None:
            media_id = str(reusable["id"])
            same_run_row = media_id == prev_media_id
            if same_run_row and prev_owned is not None:
                media_owned = bool(prev_owned.get("media", True))
            else:
                media_owned = False
            merged_meta = _load_json_dict(reusable["metadata_json"])
            merged_meta.update(legacy_meta)
            if same_run_row:
                new_title, new_duration = title, duration
                new_local = local_video or str(reusable["local_path"] or "")
                new_status = status
            else:
                # Reused B2-owned row: keep canonical B2 title/duration/status,
                # local path, media_key and metadata; only fill missing bits.
                new_title = str(reusable["title"] or "").strip() or title
                existing_duration = float(reusable["duration"] or 0)
                new_duration = existing_duration if existing_duration > 0 else duration
                new_local = str(reusable["local_path"] or "") or local_video
                new_status = str(reusable["status"] or "").strip() or status
            conn.execute(
                "UPDATE media SET source_id=?, title=?, duration=?, local_path=?, "
                "status=?, metadata_json=?, updated_at=? WHERE id=?",
                (source_id, new_title, new_duration, new_local, new_status,
                 json.dumps(merged_meta, ensure_ascii=False), now, media_id),
            )
        else:
            media_id = f"media_{_hash(run_id)}"
            media_owned = True
            conn.execute(
                "INSERT INTO media (id, source_id, media_key, title, duration, local_path, status, metadata_json, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (media_id, source_id, run_id, title, duration, local_video, status,
                 json.dumps(legacy_meta, ensure_ascii=False), now, now),
            )
            counts["media"] += 1

    course_row = conn.execute("SELECT source, title FROM courses WHERE id = ?", (course_id,)).fetchone()
    if course_row is None:
        counts["courses"] += 1
        conn.execute(
            "INSERT INTO courses (id, title, subtitle, cover_path, source, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
            (course_id, course_title, "", "", "legacy", now, now),
        )
    else:
        preserve_title = str(course_row["source"] or "") != "legacy" and str(course_row["title"] or "").strip()
        if not preserve_title:
            conn.execute(
                "UPDATE courses SET title=?, updated_at=? WHERE id=?",
                (course_title, now, course_id),
            )
    existing_ep = conn.execute(
        "SELECT id, title FROM course_episodes WHERE course_id = ? AND media_id = ? LIMIT 1",
        (course_id, media_id),
    ).fetchone()
    if existing_ep is not None:
        ep_id = str(existing_ep["id"])
        if prev_meta is not None and ep_id == prev_episode_id and prev_owned is not None:
            episode_owned = bool(prev_owned.get("episode", True))
        else:
            episode_owned = False
        if episode_owned:
            conn.execute(
                "UPDATE course_episodes SET position=?, title=? WHERE id=?",
                (page, title, ep_id),
            )
        elif not str(existing_ep["title"] or "").strip():
            conn.execute("UPDATE course_episodes SET title=? WHERE id=?", (title, ep_id))
    else:
        ep_id = f"ep_{_hash(course_id + '|' + run_id)}"
        existing_by_id = conn.execute(
            "SELECT title FROM course_episodes WHERE id = ?", (ep_id,)
        ).fetchone()
        if existing_by_id is not None:
            episode_owned = bool(prev_owned.get("episode", True)) if prev_meta is not None else False
            if episode_owned:
                conn.execute(
                    "UPDATE course_episodes SET course_id=?, media_id=?, position=?, title=? WHERE id=?",
                    (course_id, media_id, page, title, ep_id),
                )
            elif not str(existing_by_id["title"] or "").strip():
                conn.execute("UPDATE course_episodes SET title=? WHERE id=?", (title, ep_id))
        else:
            episode_owned = True
            conn.execute(
                "INSERT INTO course_episodes (id, course_id, media_id, position, title, created_at) VALUES (?,?,?,?,?,?)",
                (ep_id, course_id, media_id, page, title, now),
            )
            counts["course_episodes"] += 1
    return media_id, ep_id, {"media": media_owned, "episode": episode_owned}


def _upsert_run_source(
    conn,
    *,
    source_id: str,
    source_key: str,
    title: str,
    url: str,
    platform: str,
    bvid: str,
    video_id: str,
    page: int,
    existing_source,
    prev_meta: dict[str, Any] | None,
    prev_owned: dict[str, Any] | None,
    prev_runs: dict[str, dict[str, Any]],
    now: str,
    counts: dict[str, int],
) -> bool:
    source_existed = existing_source is not None
    if not source_existed:
        source_owned = True
    elif prev_meta is not None:
        source_owned = bool(prev_owned.get("source", True)) if prev_owned is not None else True
    elif any(
        meta.get("source_id") == source_id and bool((meta.get("owned") or {}).get("source", True))
        for meta in prev_runs.values()
    ):
        source_owned = True
    else:
        source_owned = False
    legacy_source_meta = {"bvid": bvid, "video_id": video_id, "page": page}
    if source_existed:
        existing_meta = _load_json_dict(existing_source["metadata_json"])
        is_b2_source = _is_b2_source_metadata(existing_meta)
        merged_source_meta = dict(existing_meta)
        if is_b2_source:
            # Never let a legacy run with missing fields blank out canonical
            # B2 metadata (bvid/video_id/page).
            for key, value in legacy_source_meta.items():
                if key == "page":
                    if int(value or 0) > 0 or key not in merged_source_meta:
                        merged_source_meta[key] = value
                elif str(value or "").strip():
                    merged_source_meta[key] = value
            source_title = str(existing_source["title"] or "").strip() or title
            source_url = str(existing_source["url"] or "").strip() or url
            source_meta_obj = merged_source_meta
        else:
            merged_source_meta.update(legacy_source_meta)
            source_title, source_url = title, url
            source_meta_obj = legacy_source_meta
    else:
        source_title, source_url, source_meta_obj = title, url, legacy_source_meta
    conn.execute(
        "INSERT INTO sources (id, source_key, platform, kind, url, title, metadata_json, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(source_key) DO UPDATE SET "
        "title=excluded.title, url=excluded.url, metadata_json=excluded.metadata_json, updated_at=excluded.updated_at",
        (source_id, source_key, platform, "url" if url else "local", source_url, source_title,
         json.dumps(source_meta_obj, ensure_ascii=False), now, now),
    )
    if not source_existed:
        counts["sources"] += 1
    return source_owned


def _prune_previous_run_rows(
    conn,
    *,
    prev_runs: dict[str, dict[str, Any]],
    existing_folders: set[str],
    current_runs: dict[str, dict[str, Any]],
    current_course_ids: set[str],
    current_source_ids: set[str],
    prev_course_ids: set[str],
    prev_source_ids: set[str],
) -> None:
    # Prune rows owned by a previous legacy import whose folder disappeared
    # (rename/delete). A folder that still exists but failed validation keeps
    # its previously imported rows, so a transient bad file does not erase data.
    for old_run_id, meta in prev_runs.items():
        owned = meta.get("owned") or {}
        if old_run_id in existing_folders:
            if (
                old_run_id in current_runs
                and meta.get("note_id")
                and meta["note_id"] != current_runs[old_run_id].get("note_id")
                and owned.get("note", True)
            ):
                conn.execute("DELETE FROM notes WHERE id = ?", (meta["note_id"],))
            continue
        if meta.get("note_id") and owned.get("note", True):
            conn.execute("DELETE FROM notes WHERE id = ?", (meta["note_id"],))
        b2_linked_media = False
        if meta.get("media_id") and owned.get("media", True):
            media_row = conn.execute(
                "SELECT metadata_json FROM media WHERE id = ?", (meta["media_id"],)
            ).fetchone()
            if media_row is not None and _is_b2_media_metadata(media_row["metadata_json"]):
                b2_linked_media = True
        if not b2_linked_media:
            if meta.get("episode_id") and owned.get("episode", True):
                conn.execute("DELETE FROM course_episodes WHERE id = ?", (meta["episode_id"],))
            if meta.get("media_id") and owned.get("media", True):
                conn.execute("DELETE FROM media WHERE id = ?", (meta["media_id"],))
    for old_run_id, meta in prev_runs.items():
        if old_run_id in existing_folders and old_run_id not in current_runs:
            current_runs[old_run_id] = meta
            if meta.get("course_id"):
                current_course_ids.add(meta["course_id"])
            if meta.get("source_id"):
                current_source_ids.add(meta["source_id"])
    for course_id in sorted(prev_course_ids - current_course_ids):
        conn.execute(
            "DELETE FROM courses WHERE id = ? AND source = 'legacy' "
            "AND NOT EXISTS (SELECT 1 FROM course_episodes WHERE course_id = ?)",
            (course_id, course_id),
        )
    owned_prev_sources = {
        meta.get("source_id")
        for meta in prev_runs.values()
        if meta.get("source_id") and (meta.get("owned") or {}).get("source", True)
    }
    for source_id in sorted(prev_source_ids - current_source_ids):
        if source_id not in owned_prev_sources:
            continue
        source_row = conn.execute(
            "SELECT metadata_json FROM sources WHERE id = ?", (source_id,)
        ).fetchone()
        if source_row is not None and _is_b2_source_metadata(source_row["metadata_json"]):
            continue
        conn.execute(
            "DELETE FROM sources WHERE id = ? AND NOT EXISTS (SELECT 1 FROM media WHERE source_id = ?)",
            (source_id, source_id),
        )


def _import_runs(
    conn, root: Path, data_dir: Path, warnings: list[str], counts: dict[str, int],
    *, safe_json, importer_version: int, force: bool = False, failures: list[str] | None = None,
) -> None:
    videos = data_dir / "videos"
    failures_before = len(failures) if failures is not None else 0
    file_hash = _videos_hash(root, data_dir)
    stored_hash, prev = _stored_source(conn, _VIDEOS_SOURCE)
    if (
        not force
        and stored_hash == file_hash
        and prev.get("importer_version") == importer_version
    ):
        return

    now = now_iso()
    prev_runs = _owned_runs_from_summary(prev)
    prev_course_ids = {str(x) for x in prev.get("course_ids", []) if isinstance(x, str)}
    prev_source_ids = {str(x) for x in prev.get("source_ids", []) if isinstance(x, str)}

    if not videos.is_dir():
        # A removed/renamed videos directory means there are no current runs;
        # fall through to prune rows owned by the previous legacy import.
        folders: list[Path] = []
    else:
        try:
            folders = sorted(videos.iterdir(), key=lambda p: p.name)
        except OSError as exc:
            warnings.append(f"videos 目录读取失败：{exc}")
            if failures is not None:
                failures.append("videos 目录读取失败")
            return
    candidate_folders: list[Path] = []
    for folder in folders:
        try:
            is_dir = folder.is_dir()
        except OSError:
            continue
        if not is_dir or ".bak-" in folder.name or folder.name.startswith("."):
            continue
        candidate_folders.append(folder)
    existing_folders = {folder.name for folder in candidate_folders}

    prev_media_ids = {
        str(meta.get("media_id"))
        for meta in prev_runs.values()
        if meta.get("media_id") and (meta.get("owned") or {}).get("media", True)
    }
    current_runs: dict[str, dict[str, str]] = {}
    current_course_ids: set[str] = set()
    current_source_ids: set[str] = set()

    for folder in candidate_folders:
        timeline = safe_json(folder / "timeline.json", warnings, f"{folder.name}/timeline.json", failures)
        state = safe_json(folder / "run.json", warnings, f"{folder.name}/run.json", failures)
        if timeline is None and state is None:
            continue
        timeline = timeline or {}
        state = state or {}
        fields = _validate_run_fields(folder.name, timeline, state, warnings)
        if fields is None:
            continue
        run_id = folder.name
        prev_meta = prev_runs.get(run_id)
        prev_owned = prev_meta.get("owned") if isinstance(prev_meta, dict) else None
        title = fields["title"] or fields["source"] or run_id
        url = fields["source_url"] or fields["source"] or ""
        bvid = fields["bvid"]
        video_id = fields["video_id"]
        page = _page_num(url, title, video_id)
        key = f"bilibili:{bvid}:p{page}" if bvid else (f"url:{url}" if url.startswith("http") else f"run:{run_id}")
        source_id = f"src_{_hash(key)}"
        course_title = _course_title(title, timeline)
        course_key = bvid or course_title
        course_id = f"course_{_hash(course_key)}"
        local_video = fields["local_video"] or fields["video_path"]
        if local_video:
            try:
                if Path(local_video).exists():
                    local_video = _rel(Path(local_video), root)
            except OSError:
                pass
        status = fields["status"] or "ready"

        existing_source = conn.execute(
            "SELECT id, title, url, metadata_json FROM sources WHERE source_key = ? LIMIT 1",
            (key,),
        ).fetchone()
        source_owned = _upsert_run_source(
            conn,
            source_id=source_id,
            source_key=key,
            title=title,
            url=url,
            platform=_platform(url),
            bvid=bvid,
            video_id=video_id,
            page=page,
            existing_source=existing_source,
            prev_meta=prev_meta,
            prev_owned=prev_owned,
            prev_runs=prev_runs,
            now=now,
            counts=counts,
        )
        current_source_ids.add(source_id)

        media_id, ep_id, media_owned_flags = _upsert_run_media(
            conn,
            source_id=source_id,
            run_id=run_id,
            title=title,
            duration=float(fields["duration"]),
            local_video=local_video,
            status=status,
            course_id=course_id,
            course_title=course_title,
            page=page,
            prev_media_ids=prev_media_ids,
            prev_meta=prev_meta,
            now=now,
            counts=counts,
        )
        current_course_ids.add(course_id)

        note_id = ""
        note = folder / "note.md"
        if note.is_file():
            note_id = f"note_{_hash(run_id)}"
            note_existed = _exists(conn, "notes", "id", note_id)
            conn.execute(
                "INSERT INTO notes (id, media_id, run_id, version, path, title, status, created_at, updated_at) "
                "VALUES (?,?,?,1,?,?,'published',?,?) ON CONFLICT(id) DO UPDATE SET "
                "path=excluded.path, title=excluded.title, status=excluded.status, updated_at=excluded.updated_at",
                (note_id, media_id, run_id, _rel(note, root), title, now, now),
            )
            if not note_existed:
                counts["notes"] += 1
        current_runs[run_id] = {
            "media_id": media_id,
            "episode_id": ep_id,
            "note_id": note_id,
            "source_id": source_id,
            "course_id": course_id,
            "owned": {
                "source": source_owned,
                "media": bool(media_owned_flags.get("media", False)),
                "episode": bool(media_owned_flags.get("episode", False)),
                "note": True,
            },
        }

    _prune_previous_run_rows(
        conn,
        prev_runs=prev_runs,
        existing_folders=existing_folders,
        current_runs=current_runs,
        current_course_ids=current_course_ids,
        current_source_ids=current_source_ids,
        prev_course_ids=prev_course_ids,
        prev_source_ids=prev_source_ids,
    )

    runs_failed = failures is not None and len(failures) > failures_before
    if not runs_failed:
        # Do not record this hash as imported when a video file failed to read;
        # the next boot must retry instead of treating the source as complete.
        _save_source(
            conn,
            _VIDEOS_SOURCE,
            file_hash,
            {
                "runs": current_runs,
                "course_ids": sorted(current_course_ids),
                "source_ids": sorted(current_source_ids),
                "importer_version": importer_version,
            },
            now,
        )
