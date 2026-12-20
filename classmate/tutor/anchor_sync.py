"""Transcript cue indexing and legacy subtitle loading for tutor anchors."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

from ..core import Database, ValidationError, now_iso

_SAFE_MEDIA_RE = re.compile(r"^[A-Za-z0-9._-]{1,160}$")
_MAX_SUBTITLE_BYTES = 5 * 1024 * 1024


def _clean_media_id(media_id: Any) -> str:
    text = str(media_id or "").strip()
    if not text or len(text) > 160 or not _SAFE_MEDIA_RE.fullmatch(text) or text in {".", ".."}:
        raise ValidationError("media_id 格式不合法")
    return text


def _finite(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise ValidationError(f"{name} 必须是数字")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{name} 必须是数字") from exc
    if not math.isfinite(number) or number < 0 or number > 1e7:
        raise ValidationError(f"{name} 超出范围")
    return number


def _cue_dict(item: Any) -> dict[str, Any]:
    if isinstance(item, dict):
        start, end, text = item.get("start"), item.get("end"), item.get("text")
        section = item.get("section_title") or item.get("section") or ""
    else:
        start = getattr(item, "start", None)
        end = getattr(item, "end", None)
        text = getattr(item, "text", None)
        section = getattr(item, "section_title", "")
    text = str(text or "").strip()
    if not text:
        raise ValidationError("字幕文本不能为空")
    if len(text) > 2000:
        text = text[:2000]
    start_f = _finite(start, "start")
    end_f = _finite(end, "end")
    if end_f < start_f:
        raise ValidationError("字幕 end 不能小于 start")
    return {"start": start_f, "end": end_f, "text": text, "section_title": str(section or "").strip()[:120]}


def index_cues(db: Database, media_id: str, cues: list[Any], *, section_title: str = "") -> int:
    """Insert cues idempotently and sync the FTS5 index via triggers."""
    clean_id = _clean_media_id(media_id)
    if not isinstance(cues, list):
        raise ValidationError("cues 必须是数组")
    if len(cues) > 50000:
        raise ValidationError("字幕条数过多")
    clean = []
    for item in cues:
        cue = _cue_dict(item)
        if section_title and not cue["section_title"]:
            cue["section_title"] = str(section_title).strip()[:120]
        clean.append(cue)
    now = now_iso()
    inserted = 0
    with db.transaction() as conn:
        for cue in clean:
            cur = conn.execute(
                "INSERT OR IGNORE INTO transcript_cues (media_id, start, end, text, section_title, created_at) "
                "VALUES (?,?,?,?,?,?)",
                (clean_id, cue["start"], cue["end"], cue["text"], cue["section_title"], now),
            )
            inserted += max(0, cur.rowcount)
    return inserted


def _safe_subtitle_file(run_dir: Path, name: str) -> Path | None:
    try:
        path = (run_dir / name).resolve()
        if not path.is_relative_to(run_dir) or not path.is_file():
            return None
        if path.stat().st_size > _MAX_SUBTITLE_BYTES:
            return None
    except OSError:
        return None
    return path


def load_cues_from_run(settings: Any, media_id: str) -> list[dict[str, Any]]:
    """Read subtitle cues for a legacy run folder without leaving videos root."""
    clean_id = _clean_media_id(media_id)
    videos_root = (Path(settings.data_dir) / "videos").resolve()
    run_dir = (videos_root / clean_id).resolve()
    if not run_dir.is_relative_to(videos_root) or not run_dir.is_dir():
        return []
    subtitle_json = _safe_subtitle_file(run_dir, "subtitle.json")
    if subtitle_json is not None:
        try:
            raw = json.loads(subtitle_json.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = None
        cues = raw.get("cues") if isinstance(raw, dict) else raw if isinstance(raw, list) else None
        if isinstance(cues, list):
            out = []
            for item in cues[:50000]:
                if isinstance(item, dict):
                    try:
                        out.append(_cue_dict(item))
                    except ValidationError:
                        continue
            return out
    for name in ("subtitle.srt", "subtitle.vtt"):
        path = _safe_subtitle_file(run_dir, name)
        if path is not None:
            try:
                from ..scanner import parse_srt_vtt

                parsed = parse_srt_vtt(path.read_text(encoding="utf-8-sig", errors="replace"))
                return [
                    {"start": float(cue.start), "end": float(cue.end), "text": cue.text, "section_title": ""}
                    for cue in parsed[:50000]
                    if str(cue.text).strip()
                ]
            except Exception:
                return []
    return []


def sync_media_cues(settings: Any, db: Database, media_id: str) -> int:
    """Index cue file for ``media_id`` when DB has no cues yet; best-effort."""
    clean_id = _clean_media_id(media_id)
    with db.read() as conn:
        row = conn.execute(
            "SELECT 1 FROM transcript_cues WHERE media_id = ? LIMIT 1", (clean_id,)
        ).fetchone()
    if row is not None:
        return 0
    cues = load_cues_from_run(settings, clean_id)
    if not cues:
        return 0
    return index_cues(db, clean_id, cues)
