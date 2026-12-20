"""B1 read services: aggregate legacy runs and new DB data for the new shell."""

from __future__ import annotations

import json
import math
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from ..core import ClassMateError, Database, NotFoundError, ValidationError, append_event, now_iso
from ..core.migrations import LATEST_VERSION
from ..study_stats import get_study_stats
from ..desktop_runs import load_runs, read_ui_t, write_desktop_command
from ..learner.concepts import clean_concept_name
from ..note_sections import build_sections, episode_display_title
from ..note_glossary import build_glossary
from ..note_text import normalize_note_markdown
from ..pet_prefs import load_pet_ui, pet_ui_edit
from ..run_index import video_group_key
from ..tutor.anchor_sync import load_cues_from_run
from ..utils import read_json

_KEY_RE = re.compile(r"^[A-Za-z0-9._-]{1,160}$")
_COURSE_SUFFIX_RE = re.compile(r"\s+p\d+.*$", re.IGNORECASE)
_PREF_BOOLS = ("dnd", "sound", "reduced_motion", "bubble", "pinned")
_AUTO_POLICIES = {"whitelist_auto", "ask", "off"}
_UI_PREF_KEYS = set(_PREF_BOOLS) | {"size"}
_INTERNAL_PREF_KEYS = {"pet_review_state"}


def _ensure_db(settings: Any, db: Database | None) -> Database:
    local = db if db is not None else Database.from_settings(settings)
    if not Path(local.path).exists():
        local.initialize()
        return local
    try:
        current_version = int(local.version())
    except Exception:
        current_version = 0
    if current_version < LATEST_VERSION:
        local.initialize()
    return local


def _modified_iso(value: Any) -> str:
    try:
        return datetime.fromtimestamp(float(value or 0)).isoformat(timespec="seconds")
    except (TypeError, ValueError, OSError):
        return ""


def _course_title(run: dict[str, Any]) -> str:
    timeline = read_json(Path(str(run.get("work_dir") or "")) / "timeline.json", {}) or {}
    explicit = str(timeline.get("course") or "").strip() if isinstance(timeline, dict) else ""
    if explicit:
        return explicit
    title = str(run.get("title") or "").strip()
    if not title:
        return "我的课程"
    stripped = _COURSE_SUFFIX_RE.sub("", title).strip()
    return stripped or title


def _profile_name(db: Database | None) -> str:
    """Best real learner address: name first, nickname second, otherwise empty.

    An empty profile must surface "" rather than a generic label, so the web
    shell can fall back to a neutral greeting without inventing an address.
    """
    if db is not None:
        try:
            with db.read() as conn:
                row = conn.execute("SELECT data_json FROM learner_profile WHERE id = 1").fetchone()
            if row:
                data = json.loads(row["data_json"] or "{}")
                if isinstance(data, dict):
                    for field in ("name", "nickname"):
                        value = str(data.get(field) or "").strip()
                        if value:
                            return value
        except Exception:
            pass
    return ""


def _finite_float(value: Any, default: float = 0.0, *, maximum: float = 1e12) -> float:
    if isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number) or number < 0 or number > maximum:
        return default
    return number


def _concept_mastery_map(db: Database) -> dict[str, float]:
    """Cleaned concept name → mastery, best-effort for glossary enrichment."""
    mastery: dict[str, float] = {}
    try:
        with db.read() as conn:
            rows = conn.execute("SELECT name, mastery FROM concepts").fetchall()
        for row in rows:
            cleaned = clean_concept_name(str(row["name"] or ""))
            if not cleaned:
                continue
            try:
                mastery[cleaned] = float(row["mastery"] or 0.0)
            except (TypeError, ValueError):
                mastery[cleaned] = 0.0
    except Exception:
        return {}
    return mastery


def _run_progress(settings: Any, run: dict[str, Any]) -> float:
    run_id = str(run.get("run_id") or "")
    timeline = read_json(Path(str(run.get("work_dir") or "")) / "timeline.json", {}) or {}
    raw_duration = run.get("duration") or (timeline.get("duration") if isinstance(timeline, dict) else 0) or 0
    duration = _finite_float(raw_duration)
    if duration <= 0 or not run_id:
        return 0.0
    try:
        position = _finite_float(read_ui_t(settings, run_id).get("t"))
    except Exception:
        position = 0.0
    return round(max(0.0, min(1.0, position / duration)), 4)


def _continue_payload(settings: Any, run: dict[str, Any], db: Database | None = None) -> dict[str, Any]:
    run_id = str(run.get("run_id") or "")
    timeline = read_json(Path(str(run.get("work_dir") or "")) / "timeline.json", {}) or {}
    raw_duration = run.get("duration") or (timeline.get("duration") if isinstance(timeline, dict) else 0) or 0
    duration = _finite_float(raw_duration)
    try:
        position = _finite_float(read_ui_t(settings, run_id).get("t"))
    except Exception:
        position = 0.0
    progress = _run_progress(settings, run)
    title = str(run.get("title") or run_id)
    course = _course_title(run)
    return {
        "run_id": run_id,
        "media_id": run_id,
        "title": title,
        "course": course,
        "display_title": episode_display_title(course, title),
        "progress": round(progress, 4),
        "position": round(position, 2),
        "duration": round(duration, 2),
        "note_path": str(run.get("note") or ""),
        "last_seen_at": _modified_iso(run.get("modified")),
        "href": f"/classroom?run={run_id}",
    }


def _stats(db: Database) -> dict[str, Any]:
    due = 0
    try:
        with db.read() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM review_items WHERE last_result != 'mastered'"
            ).fetchone()
            due = int(row[0] or 0)
    except Exception:
        pass
    # Focus minutes and streak merge legacy manual focus blocks with study
    # heartbeats (manual + auto) via the shared study statistics module.
    stats = get_study_stats(db)
    return {
        "focus_minutes_today": stats["today_minutes"],
        "streak_days": stats["streak_days"],
        "due_review_count": due,
        "week_minutes": stats["week_minutes"],
        "days": stats["days"],
        "breakdown": stats["breakdown"],
    }


def get_today(settings: Any, db: Database | None = None) -> dict[str, Any]:
    local_db = _ensure_db(settings, db)
    runs = load_runs(settings)
    continue_item = _continue_payload(settings, runs[0], local_db) if runs else None
    name = _profile_name(local_db)
    if continue_item:
        # The continue card already shows the course eyebrow + leaf episode
        # title; keep the greeting free of the long course name so it is not
        # repeated three times on the same screen.
        subtitle = "今天接着把这一节学完吧"
        plan = [
            {"id": "continue", "label": "接着上次的位置继续学", "done": False, "href": continue_item["href"]},
            {"id": "note", "label": "把没弄懂的一段交给小页讲明白", "done": False, "href": continue_item["href"]},
            {"id": "review", "label": "做完今天的错题复习", "done": False, "href": "/review"},
        ]
    else:
        subtitle = "还没有课程，先把第一节课带进来吧"
        plan = [
            {"id": "import", "label": "导入第一节课（链接或本地文件）", "done": False, "href": "/import"},
            {"id": "class", "label": "听课时让小页陪你记笔记", "done": False, "href": "/classroom"},
            {"id": "review", "label": "学完做一道随堂题", "done": False, "href": "/review"},
        ]
    courses = list_courses(settings, local_db)
    pet_message = "我在这儿，今天也一起把这一节学完吧～" if continue_item else "带第一节课来，我陪你一起学。"
    return {
        "greeting": {"name": name, "subtitle": subtitle},
        "continue": continue_item,
        "courses": courses,
        "plan": plan,
        "pet": {"mood": "idle", "message": pet_message},
        "stats": _stats(local_db),
    }


def list_courses(settings: Any, db: Database | None = None) -> list[dict[str, Any]]:
    local_db = _ensure_db(settings, db)
    grouped: dict[str, dict[str, Any]] = {}
    for run in load_runs(settings):
        title = _course_title(run)
        key = str(run.get("bvid") or title or video_group_key(run))
        entry = grouped.setdefault(
            key,
            {"id": key, "title": title, "episode_count": 0, "completed_count": 0, "_modified": 0.0, "episodes": []},
        )
        progress = _run_progress(settings, run)
        entry["episode_count"] += 1
        if progress >= 0.99:
            entry["completed_count"] += 1
        entry["_modified"] = max(entry["_modified"], float(run.get("modified") or 0.0))
        episode_title = str(run.get("title") or "")
        entry["episodes"].append(
            {
                "run_id": str(run.get("run_id") or ""),
                "title": episode_title,
                "display_title": episode_display_title(title, episode_title),
                "status": str(run.get("status") or ""),
                "has_note": bool(run.get("note")),
                "progress": progress,
                "updated_at": _modified_iso(run.get("modified")),
                "href": f"/classroom?run={run.get('run_id') or ''}",
            }
        )
    courses = []
    for entry in grouped.values():
        modified = entry.pop("_modified")
        entry["updated_at"] = _modified_iso(modified)
        entry["episodes"] = sorted(entry["episodes"], key=lambda item: item["updated_at"], reverse=True)
        entry["latest_display_title"] = entry["episodes"][0]["display_title"] if entry["episodes"] else ""
        courses.append(entry)
    courses.sort(key=lambda item: item["updated_at"], reverse=True)
    return courses


_MAX_CUES = 500
_MAX_CUE_TEXT = 500


def _load_note_cues(settings: Any, db: Database, media_id: str) -> list[dict[str, Any]]:
    """Read transcript cues from the DB first, then the run folder; best-effort.

    Any missing subtitle / unreadable file must yield an empty list rather than
    break the note read: the web shell distinguishes "no locatable subtitles"
    from a load failure, and the screen-capture entry stays available either way.
    """
    cues: list[dict[str, Any]] = []
    try:
        with db.read() as conn:
            rows = conn.execute(
                "SELECT start, end, text, section_title FROM transcript_cues "
                "WHERE media_id = ? ORDER BY start, id LIMIT ?",
                (media_id, _MAX_CUES),
            ).fetchall()
        for row in rows:
            text = str(row["text"] or "").strip()
            if not text:
                continue
            start = _finite_float(row["start"])
            end = _finite_float(row["end"])
            cues.append(
                {
                    "start": start,
                    "end": end,
                    "text": text[:_MAX_CUE_TEXT],
                    "section_title": str(row["section_title"] or "").strip()[:120],
                }
            )
    except Exception:
        cues = []
    if not cues:
        try:
            for cue in load_cues_from_run(settings, media_id)[:_MAX_CUES]:
                text = str(cue.get("text") or "").strip()
                if not text:
                    continue
                cues.append(
                    {
                        "start": _finite_float(cue.get("start")),
                        "end": _finite_float(cue.get("end")),
                        "text": text[:_MAX_CUE_TEXT],
                        "section_title": str(cue.get("section_title") or "").strip()[:120],
                    }
                )
        except Exception:
            cues = []
    return cues


def get_note(settings: Any, db: Database | None, key: str) -> dict[str, Any]:
    local_db = _ensure_db(settings, db)
    run_id = str(key or "").strip()
    if not run_id or run_id in {".", ".."} or not _KEY_RE.fullmatch(run_id):
        raise ValidationError("run_id 不合法", details={"run_id": run_id})
    videos_root = (Path(settings.data_dir) / "videos").resolve()
    work = videos_root / run_id
    try:
        resolved_work = work.resolve()
    except OSError as exc:
        raise NotFoundError("找不到这篇笔记", details={"media_id": run_id}) from exc
    if not resolved_work.is_relative_to(videos_root) or not resolved_work.is_dir():
        raise NotFoundError("找不到这篇笔记", details={"media_id": run_id})
    note_path = resolved_work / "note.md"
    try:
        resolved_note = note_path.resolve()
    except OSError as exc:
        raise NotFoundError("找不到这篇笔记", details={"media_id": run_id}) from exc
    if not resolved_note.is_relative_to(resolved_work) or not resolved_note.is_file():
        raise NotFoundError("找不到这篇笔记", details={"media_id": run_id})
    timeline = read_json(resolved_work / "timeline.json", {}) or {}
    state = read_json(resolved_work / "run.json", {}) or {}
    if not isinstance(timeline, dict):
        timeline = {}
    if not isinstance(state, dict):
        state = {}
    sections_raw = timeline.get("sections") if isinstance(timeline, dict) else []
    if not isinstance(sections_raw, list):
        sections_raw = []
    try:
        markdown = resolved_note.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise ClassMateError(
            "无法读取笔记文件",
            code="note_unreadable",
            status_code=422,
            details={"media_id": run_id},
        ) from exc
    # The learner's rule is shared by every renderer: code as text, result as
    # picture. Older notes already contain both halves, so normalize at read
    # time instead of making the React view re-implement the rule.
    markdown = normalize_note_markdown(markdown)
    cues = _load_note_cues(settings, local_db, run_id)
    duration = _finite_float(timeline.get("duration") or state.get("duration"))
    course = _course_title({"work_dir": str(work), "title": timeline.get("title") or ""})
    title = str(timeline.get("title") or state.get("source") or run_id)
    sections = build_sections(markdown, cues, duration=duration, timeline_sections=sections_raw)
    glossary = build_glossary(markdown, mastery_by_term=_concept_mastery_map(local_db))
    return {
        "media_id": run_id,
        "run_id": run_id,
        "title": title,
        "course": course,
        "display_title": episode_display_title(course, title),
        "markdown": markdown,
        "sections": sections,
        "glossary": glossary,
        "cues": cues,
        "has_subtitles": bool(cues),
        "note_path": str(resolved_note),
        "status": str(state.get("status") or ""),
    }


_ASSET_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}


def resolve_run_asset(settings: Any, run_id: str, asset_path: str) -> Path:
    """Resolve a note figure under the run directory, never outside it."""
    key = str(run_id or "").strip()
    if not key or key in {".", ".."} or not _KEY_RE.fullmatch(key):
        raise ValidationError("run_id 不合法", details={"run_id": run_id})
    rel = str(asset_path or "").replace("\\", "/").strip().lstrip("/")
    if not rel or ".." in Path(rel).parts:
        raise ValidationError("asset_path 不合法", details={"asset_path": asset_path})
    videos_root = (Path(settings.data_dir) / "videos").resolve()
    work = (videos_root / key).resolve()
    if not work.is_relative_to(videos_root) or not work.is_dir():
        raise NotFoundError("找不到这篇笔记", details={"run_id": key})
    candidate = (work / rel).resolve()
    try:
        candidate.relative_to(work)
    except ValueError as exc:
        raise ValidationError("asset_path 不合法", details={"asset_path": asset_path}) from exc
    if candidate.suffix.lower() not in _ASSET_SUFFIXES or not candidate.is_file():
        raise NotFoundError("找不到这张配图", details={"run_id": key, "asset_path": rel})
    return candidate


def _db_preferences(db: Database) -> dict[str, Any]:
    try:
        with db.read() as conn:
            rows = conn.execute("SELECT key, value_json FROM learner_prefs").fetchall()
    except Exception:
        return {}
    out: dict[str, Any] = {}
    for row in rows:
        try:
            out[str(row["key"])] = json.loads(row["value_json"])
        except (TypeError, ValueError):
            pass
    return out


def _file_preferences(settings: Any) -> dict[str, Any]:
    ui = load_pet_ui(settings)
    prefs: dict[str, Any] = {}
    for name in _PREF_BOOLS:
        value = ui.get(name)
        if isinstance(value, bool):
            prefs[name] = value
    if isinstance(ui.get("size"), int):
        prefs["size"] = ui["size"]
    return prefs


def get_preferences(settings: Any, db: Database | None = None) -> dict[str, Any]:
    local_db = _ensure_db(settings, db)
    # pet_ui.json is also written by the desktop process; its UI fields are the
    # source of truth when present so a desktop toggle is not masked by stale DB.
    merged = _db_preferences(local_db)
    merged.update(_file_preferences(settings))
    for key in _INTERNAL_PREF_KEYS:
        merged.pop(key, None)
    merged.setdefault("auto_ingest_policy", "whitelist_auto")
    merged.setdefault("auto_ingest_whitelist", ["bilibili.com", "b23.tv", "youtube.com", "youtu.be"])
    return merged


def patch_preferences(settings: Any, db: Database | None, patch: dict[str, Any]) -> dict[str, Any]:
    local_db = _ensure_db(settings, db)
    if not isinstance(patch, dict) or not patch:
        raise ValidationError("没有要更新的偏好字段")
    allowed = set(_PREF_BOOLS) | {"size", "auto_ingest_policy", "auto_ingest_whitelist"}
    unknown = sorted(k for k in patch if k not in allowed)
    if unknown:
        raise ValidationError("包含不支持的偏好字段", details={"unknown": unknown})
    clean: dict[str, Any] = {}
    for key, value in patch.items():
        if key in _PREF_BOOLS:
            if not isinstance(value, bool):
                raise ValidationError(f"{key} 必须是布尔值", details={"field": key})
            clean[key] = value
        elif key == "size":
            if not isinstance(value, int) or isinstance(value, bool) or not (72 <= value <= 320):
                raise ValidationError("size 必须是 72–320 的整数", details={"field": key})
            clean[key] = value
        elif key == "auto_ingest_policy":
            if value not in _AUTO_POLICIES:
                raise ValidationError("auto_ingest_policy 不合法", details={"allowed": sorted(_AUTO_POLICIES)})
            clean[key] = value
        elif key == "auto_ingest_whitelist":
            if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
                raise ValidationError("auto_ingest_whitelist 必须是字符串数组", details={"field": key})
            clean[key] = sorted({v.strip().lower() for v in value})
    now = now_iso()
    ui_changes = {key: value for key, value in clean.items() if key in _UI_PREF_KEYS}
    try:
        with pet_ui_edit(settings) as apply_ui:
            with local_db.transaction() as conn:
                for key, value in clean.items():
                    conn.execute(
                        "INSERT INTO learner_prefs (key, value_json, updated_at) VALUES (?,?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                        (key, json.dumps(value, ensure_ascii=False), now),
                    )
                append_event(conn, "preferences.updated", "learner_prefs", "me", {"keys": sorted(clean)}, source="library")
                if ui_changes:
                    apply_ui(ui_changes)
    except (OSError, TimeoutError) as exc:
        raise ClassMateError(
            "偏好文件写入失败",
            code="preferences_write_failed",
            status_code=503,
            details={"fields": sorted(ui_changes)},
        ) from exc
    if ui_changes:
        try:
            # One live-sync command carries the whole batch: the desktop pet
            # polls a single command file, so writing one per field would drop
            # all but the last toggle when the user flips several quickly.
            write_desktop_command(settings, "apply_prefs", prefs=ui_changes)
        except OSError:
            pass
    return get_preferences(settings, local_db)