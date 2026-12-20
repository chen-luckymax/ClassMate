"""Evidence anchor search: FTS5 trigram + substring ranking + playhead window."""

from __future__ import annotations

import re
from typing import Any

from ..core import Database
from ..utils import format_timestamp
from .anchor_sync import (
    _clean_media_id,
    _cue_dict,
    _finite,
    _safe_subtitle_file,
    index_cues,
    load_cues_from_run,
    sync_media_cues,
)
from .anchor_text import (
    _content_chunks,
    _fts_query,
    _fts_terms,
    _is_cjk,
    _like_terms,
    _singular,
    _term_in_text,
    has_meaningful_query,
    is_relevant_cue,
    query_relevance,
)

_LIKE_ESCAPE_RE = re.compile(r"([\\%_])")


def _row_to_anchor(row: Any, source: str) -> dict[str, Any]:
    start = float(row["start"])
    end = float(row["end"])
    return {
        "id": int(row["id"]) if "id" in row.keys() else 0,
        "start": start,
        "end": end,
        "timecode": format_timestamp(start),
        "text": str(row["text"] or ""),
        "section_title": str(row["section_title"] or ""),
        "source": source,
    }


def _like_candidates(conn: Any, media_id: str, terms: list[str]) -> list[Any]:
    where = " OR ".join(["text LIKE ? ESCAPE '\\'" for _ in terms])
    params: list[str] = []
    for term in terms:
        escaped = _LIKE_ESCAPE_RE.sub(r"\\\1", term)
        params.append(f"%{escaped}%")
    return conn.execute(
        f"SELECT id, start, end, text, section_title FROM transcript_cues "
        f"WHERE media_id = ? AND ({where}) ORDER BY start LIMIT 200",
        [media_id, *params],
    ).fetchall()


def search_anchors(db: Database, media_id: str, query: str, *, limit: int = 5) -> list[dict[str, Any]]:
    """Search media transcript cues with FTS5 trigram + substring-hit ranking."""
    clean_id = _clean_media_id(media_id)
    limit = max(1, min(int(limit or 5), 20))
    query = str(query or "").strip()
    if not query:
        return []
    like_terms = [term.strip() for term in _like_terms(query) if term.strip()]
    if not like_terms:
        return []
    with db.read() as conn:
        fts_rows: list[Any] = []
        fts = _fts_query(query)
        if fts:
            try:
                fts_rows = conn.execute(
                    "SELECT c.id, c.start, c.end, c.text, c.section_title "
                    "FROM transcript_cues_fts f JOIN transcript_cues c ON c.id = f.rowid "
                    "WHERE transcript_cues_fts MATCH ? AND c.media_id = ? "
                    "ORDER BY bm25(transcript_cues_fts), c.start LIMIT 60",
                    (fts, clean_id),
                ).fetchall()
            except Exception:
                fts_rows = []
        like_rows = _like_candidates(conn, clean_id, like_terms)
    rows_by_id: dict[int, Any] = {}
    fts_rank: dict[int, int] = {}
    for rank, row in enumerate(fts_rows):
        rows_by_id[int(row["id"])] = row
        fts_rank[int(row["id"])] = rank
    for row in like_rows:
        rows_by_id.setdefault(int(row["id"]), row)
    if not rows_by_id:
        return []
    lowered = [term.lower() for term in like_terms]

    def matched_hits(row: Any) -> int:
        text = str(row["text"] or "").lower()
        return sum(1 for term in lowered if _term_in_text(term, text))

    def coverage(row: Any) -> float:
        return query_relevance(query, str(row["text"] or ""))[0]

    candidates = [
        row for row in rows_by_id.values()
        if matched_hits(row) > 0 and is_relevant_cue(query, str(row["text"] or ""))
    ]

    def score(row: Any) -> tuple[float, int, int, float]:
        return (-round(coverage(row), 3), -matched_hits(row), fts_rank.get(int(row["id"]), 999), float(row["start"]))

    ordered = sorted(candidates, key=score)[:limit]
    return [
        _row_to_anchor(row, "fts" if int(row["id"]) in fts_rank else "like")
        for row in ordered
    ]


def window_anchor(db: Database, media_id: str, playhead: float, *, radius: float = 12.0) -> dict[str, Any] | None:
    """Find the cue(s) around ``playhead``; returns a merged window anchor."""
    clean_id = _clean_media_id(media_id)
    position = _finite(playhead, "playhead")
    with db.read() as conn:
        rows = conn.execute(
            "SELECT id, start, end, text, section_title FROM transcript_cues "
            "WHERE media_id = ? AND start < ? + ? AND end > ? - ? ORDER BY start LIMIT 12",
            (clean_id, position, radius, position, radius),
        ).fetchall()
        if not rows:
            rows = conn.execute(
                "SELECT id, start, end, text, section_title FROM transcript_cues "
                "WHERE media_id = ? ORDER BY ABS(start - ?) LIMIT 1",
                (clean_id, position),
            ).fetchall()
    if not rows:
        return None
    start = min(float(r["start"]) for r in rows)
    end = max(float(r["end"]) for r in rows)
    text = " ".join(str(r["text"] or "").strip() for r in rows if str(r["text"] or "").strip())
    section = next((str(r["section_title"]) for r in rows if str(r["section_title"] or "").strip()), "")
    return {
        "id": int(rows[0]["id"]),
        "start": start,
        "end": end,
        "timecode": format_timestamp(start),
        "text": text[:2400],
        "section_title": section,
        "source": "playhead",
    }
