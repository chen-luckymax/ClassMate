"""P6.3: locate the current note section for a tutor explanation.

The desktop / web shell can pause at a playhead or circle a snippet that lives in
an open note. This module reads ``note.md`` from the matching run folder, builds
the section list via :mod:`classmate.note_sections`, and picks the section the
student is asking about. The resulting ``note_context`` goes to the model as a
second evidence source alongside subtitle cues; it is never written back to
``note.md``.

It also owns the follow-up command grammar: phrases like "请用一句话直答",
"举个例子", "换个说法", "考考我", "为什么" describe *how* to answer, not
*what* the question is about. They must not be fed to subtitle retrieval as the
search subject; the real subject comes from ``focus_text`` / ``focus_context`` /
the current section instead.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .. import note_sections
from ..utils import truncate_text

MAX_NOTE_CONTEXT = 1800

# Phrases that only shape the answer (length, tone, example, quiz) rather than
# name the topic. Kept deliberately broad so a follow-up never turns into a
# subtitle FTS query.
FOLLOWUP_COMMAND_RE = re.compile(
    r"(请用一句话直答|用一句话(直答|总结|说|回答)|一句话(直答|总结|回答)|"
    r"举个例子|举个例子说明|给一个最小(可照做|能照着做)?的?例子|出一道(检查|练习)题|"
    r"考考我|考我|换个说法|换一种(更通俗)?的说法|再讲一遍|再说简单点|说人话|大白话|"
    r"为什么|为啥|怎么读|什么意思|什么样|怎么办|怎么避开|有什么坑|有什么区别|"
    r"这样做|这么做|这样|这么|怎么做|如何做|怎么写|"
    r"请结合当前课程内容|请根据|讲了什么内容|当前课程内容|当前这一段|这一段|这段)"
)

_COMMAND_ONLY = re.compile(
    r"^(?:[\s，。！？!?；;、的吗呢吧啊呀哦了请帮我你他她它]+)*$"
)


def strip_followup_commands(question: str) -> str:
    """Remove follow-up command phrases; the leftover is the real subject."""
    text = str(question or "")
    text = FOLLOWUP_COMMAND_RE.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip("，。！？!?；;、 ")


def is_followup_command_only(question: str) -> bool:
    """True when the question is just an answer-shaping command, no topic."""
    return not strip_followup_commands(question)


def _read_note_markdown(run_dir: Path) -> str:
    try:
        return (run_dir / "note.md").read_text(encoding="utf-8")
    except OSError:
        return ""


def _as_float(value: Any) -> float | None:
    try:
        if isinstance(value, bool):
            return None
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")) or number < 0:
        return None
    return number


def _select_section(
    sections: list[dict[str, Any]],
    *,
    playhead: float | None,
    section_id: str,
    section_title: str,
    section_start: Any,
    section_end: Any,
) -> dict[str, Any] | None:
    if not sections:
        return None
    if section_id:
        for sec in sections:
            if str(sec.get("id") or "") == section_id:
                return sec
    if section_title:
        title = section_title.strip()
        for sec in sections:
            if title and title in str(sec.get("title") or ""):
                return sec
    start = _as_float(section_start)
    end = _as_float(section_end)
    if start is not None or end is not None:
        lo = start if start is not None else end
        hi = end if end is not None else start
        if lo is not None:
            overlapping: list[dict[str, Any]] = []
            for sec in sections:
                sec_start = _as_float(sec.get("start"))
                sec_end = _as_float(sec.get("end"))
                if sec_start is None or sec_end is None:
                    continue
                if lo <= sec_end and hi >= sec_start:
                    overlapping.append(sec)
            pool = overlapping or sections
            return min(
                pool,
                key=lambda s: abs((_as_float(s.get("start")) or 0.0) - lo),
            )
    if playhead is not None:
        for sec in sections:
            sec_start = _as_float(sec.get("start"))
            sec_end = _as_float(sec.get("end"))
            if sec_start is not None and sec_end is not None and sec_start <= playhead <= sec_end:
                return sec
        return min(sections, key=lambda s: abs((_as_float(s.get("start")) or 0.0) - playhead))
    return sections[0]


def resolve_note_context(
    settings: Any,
    *,
    media_id: str,
    playhead: float | None,
    focus_context: dict[str, Any] | None,
) -> dict[str, Any]:
    """Resolve the current note section for one explanation.

    Returns a plain dict with ``note_context``, ``section_title``,
    ``section_id`` and ``has_note``. Missing / empty notes yield an empty
    ``note_context``; callers must still be able to answer from focus text or
    general knowledge instead of refusing.
    """
    empty = {"note_context": "", "section_title": "", "section_id": "", "has_note": False}
    if settings is None or not media_id:
        return empty
    data_dir = getattr(settings, "data_dir", None)
    if not data_dir:
        return empty
    videos_root = Path(data_dir, "videos").resolve()
    run_dir = Path(videos_root, media_id).resolve()
    try:
        if not run_dir.is_relative_to(videos_root) or not run_dir.is_dir():
            return empty
    except OSError:
        return empty
    markdown = _read_note_markdown(run_dir)
    if not markdown.strip():
        return empty

    from .anchor_sync import load_cues_from_run

    cues = load_cues_from_run(settings, media_id)
    sections = note_sections.build_sections(markdown, cues)
    ctx = focus_context if isinstance(focus_context, dict) else {}
    sec = _select_section(
        sections,
        playhead=playhead,
        section_id=str(ctx.get("section_id") or ""),
        section_title=str(ctx.get("section_title") or ctx.get("section") or ""),
        section_start=ctx.get("section_start"),
        section_end=ctx.get("section_end"),
    )
    if sec is None:
        return empty

    summary = str(sec.get("summary") or "").strip()
    body = str(sec.get("markdown") or "").strip()
    note_context = truncate_text("\n".join(part for part in (summary, body) if part), MAX_NOTE_CONTEXT)
    return {
        "note_context": note_context,
        "section_title": str(sec.get("title") or "").strip(),
        "section_id": str(sec.get("id") or ""),
        "has_note": bool(note_context),
    }
