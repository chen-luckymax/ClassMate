"""Pick the runs a learner should actually see.

Test runs and retries accumulate in ``data/videos`` under hash-like names and
duplicate titles. The picker should not become a dump of those attempts: group
runs that mean the same lesson (same BVID + page, same local file, or same
normalized title) and keep the most useful one. The ranking is deliberately
small and explicit rather than a hidden heuristic.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

BV_RE = re.compile(r"\bBV[0-9A-Za-z]{10}\b")
PLACEHOLDER_TITLE_RE = re.compile(r"^BV[0-9A-Za-z]{10}(?:_p\d+)?$")
PAGE_SUFFIX_RE = re.compile(r"_p(\d+)$", re.IGNORECASE)
PUNCT_RE = re.compile(r"[\s\-—_|·:：,，.。!！?？()（）\[\]【】<>《》\"'“”‘’/\\]+")


def normalize_title(text: str) -> str:
    return PUNCT_RE.sub("", str(text or "").strip().lower())


def is_placeholder_title(title: str) -> bool:
    """True for labels like ``BV14Cetz4E43_p17`` produced when no title was parsed."""
    return bool(PLACEHOLDER_TITLE_RE.match(str(title or "").strip()))


def _page_number(source_url: str, title: str, video_id: str) -> str:
    try:
        query = parse_qs(urlparse(source_url).query)
        if query.get("p"):
            return str(query["p"][0]).strip()
    except Exception:
        pass
    for value in (title, video_id):
        match = PAGE_SUFFIX_RE.search(str(value or "").strip())
        if match:
            return str(match.group(1))
    return ""


def video_group_key(run: dict[str, Any]) -> str:
    """Identity of the lesson a run belongs to."""
    title = str(run.get("title") or "")
    source_url = str(run.get("source_url") or "")
    video_id = str(run.get("video_id") or "")
    bvid = str(run.get("bvid") or "").strip()
    if not bvid:
        match = BV_RE.search(source_url) or BV_RE.search(title)
        if match:
            bvid = match.group(0)
    bvid = bvid.lower()
    if bvid:
        page = _page_number(source_url, title, video_id)
        return f"bvid:{bvid}|p{page}"
    local = str(run.get("local_video") or "").strip()
    if local:
        return "local:" + normalize_title(Path(local).name)
    normalized = normalize_title(title)
    if normalized:
        return "title:" + normalized
    return "run:" + str(run.get("run_id") or "")


def _rank(run: dict[str, Any]) -> tuple[int, int, int, int, float]:
    status = str(run.get("status") or "")
    active = 1 if status in {"running", "starting"} else 0
    completed = 1 if status == "completed" else 0
    has_note = 1 if run.get("note") else 0
    readable_title = 0 if is_placeholder_title(str(run.get("title") or "")) else 1
    try:
        modified = float(run.get("modified") or 0.0)
    except (TypeError, ValueError):
        modified = 0.0
    return (active, completed, has_note, readable_title, modified)


def pick_best_runs(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One run per lesson, newest first.

    A running job outranks an older completed attempt (the learner is waiting
    on it); completed beats failed; a readable title beats ``BV..._p17``;
    then the newest wins.
    """
    best: dict[str, dict[str, Any]] = {}
    for run in runs:
        key = video_group_key(run)
        current = best.get(key)
        if current is None or _rank(run) > _rank(current):
            best[key] = run
    chosen = list(best.values())
    chosen.sort(key=lambda item: float(item.get("modified") or 0.0), reverse=True)
    return chosen