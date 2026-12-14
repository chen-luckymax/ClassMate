"""Explain the exact video segment a student paused on.

The unit of confusion is not "the lecture" and not "the section title". It is a
short run of subtitle cues around the playhead. This module resolves that run,
keeps the answer inside it, and writes the result back into the note as a dated
patch — the same artifact the live path produces.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .patches import append_patch, append_patch_to_note, refresh_docx
from .utils import format_timestamp, read_json, truncate_text


# A section is usually 2-4 minutes. When the student is inside it, keep the
# window narrow enough that the model cannot drift into the whole lecture.
WINDOW_SECONDS = 100.0


def _sections(work_dir: str | Path) -> list[dict[str, Any]]:
    data = read_json(Path(work_dir) / "sections.json", []) or []
    return data if isinstance(data, list) else []


def _section_at(sections: list[dict[str, Any]], t: float) -> dict[str, Any] | None:
    for section in sections:
        if float(section.get("start", 0)) <= t <= float(section.get("end", 0)):
            return section
    if not sections:
        return None
    return min(sections, key=lambda s: abs(float(s.get("start", 0)) - t))


def _cue_time(cue: dict[str, Any], key: str) -> float:
    try:
        return float(cue.get(key, 0) or 0)
    except (TypeError, ValueError):
        return 0.0


def segment_window(work_dir: str | Path, t: float) -> dict[str, Any]:
    """Resolve the subtitle run around the playhead.

    Returns a dict with `ok`, `section`, `cues`, `start`, `end`, `text`, `title`.
    The caller can show the range before spending a model call, which matters:
    the student should see "这一段 03:12–04:20" and know what will be read.
    """
    sections = _sections(work_dir)
    if not sections:
        return {"ok": False, "error": "这次运行没有 sections.json，无法定位到具体段落。重新跑一次视频即可。"}
    section = _section_at(sections, float(t))
    if not section:
        return {"ok": False, "error": "没有找到当前播放位置对应的段落。"}
    cues = [cue for cue in section.get("cues", []) if isinstance(cue, dict) and str(cue.get("text", "")).strip()]
    if not cues:
        return {"ok": False, "error": "这一节没有字幕，无法按段解释。可以改用右侧助教提问。"}

    section_start = _cue_time(cues[0], "start")
    section_end = _cue_time(cues[-1], "end") or section_start
    # If the playhead is at the section boundary (the usual case when the user
    # clicked a chapter), the whole section is the segment. If they are inside
    # a long section, keep a window around the playhead.
    if float(t) <= section_start + 5 or section_end - section_start <= WINDOW_SECONDS:
        chosen = cues
    else:
        lo = max(section_start, float(t) - WINDOW_SECONDS / 2)
        hi = min(section_end, float(t) + WINDOW_SECONDS / 2)
        chosen = [cue for cue in cues if lo <= _cue_time(cue, "start") <= hi]
        if len(chosen) < 3:
            chosen = cues

    start = _cue_time(chosen[0], "start")
    end = _cue_time(chosen[-1], "end") or _cue_time(chosen[-1], "start")
    text = "\n".join(str(cue.get("text", "")).strip() for cue in chosen if str(cue.get("text", "")).strip())
    return {
        "ok": True,
        "section": section,
        "cues": chosen,
        "start": start,
        "end": end,
        "text": text,
        "title": str(section.get("title_hint") or section.get("title") or ""),
    }


def explain_segment(
    *,
    work_dir: str | Path,
    t: float,
    settings: Any,
    question: str = "",
    video_title: str = "",
    client: Any = None,
) -> dict[str, Any]:
    """One press of "this part": explain the resolved window, save a patch."""
    from .llm import OpenAICompatibleClient
    from .prompts import SEGMENT_HELP_SYSTEM, segment_help_user_prompt

    work = Path(work_dir)
    window = segment_window(work, t)
    if not window.get("ok"):
        return window
    text = str(window.get("text", ""))
    if len(text) < 20:
        return {"ok": False, "error": "这一段的字幕太少，定位不到具体内容。"}

    timeline = read_json(work / "timeline.json", {}) or {}
    title = video_title.strip() or str(timeline.get("title", "") or "这节课")
    start_label = format_timestamp(float(window["start"]))
    end_label = format_timestamp(float(window["end"]))
    playhead = format_timestamp(float(t))

    owns_client = client is None
    if client is None:
        client = OpenAICompatibleClient(settings)
    try:
        answer = client.chat(
            [
                {"role": "system", "content": SEGMENT_HELP_SYSTEM},
                {
                    "role": "user",
                    "content": segment_help_user_prompt(
                        video_title=title,
                        section_title=str(window.get("title", "")),
                        segment_start=start_label,
                        segment_end=end_label,
                        playhead=playhead,
                        transcript=text,
                        question=question,
                    ),
                },
            ],
            model=settings.text_model,
            max_tokens=1200,
            temperature=0.2,
            timeout=90,
            retries=1,
        )
    finally:
        if owns_client:
            try:
                client.close()
            except Exception:
                pass

    source = f"{start_label}–{end_label}"
    patch_path = append_patch(work, answer, question, source=source)
    note_path = append_patch_to_note(
        work,
        answer,
        question,
        source=source,
        heading="### 这一段没懂",
    )
    refresh_docx(note_path)
    return {
        "ok": True,
        "answer": answer,
        "patch": str(patch_path),
        "note": str(note_path) if note_path else "",
        "segment": {
            "start": start_label,
            "end": end_label,
            "playhead": playhead,
            "title": str(window.get("title", "")),
            "text": truncate_text(text, 1200),
        },
    }
