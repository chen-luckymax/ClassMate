"""Focus-flow state machine and preference normalization for the tutor.

This module is pure Python (no Qt, no model calls) so the desktop layer can
import it directly. It owns:

- focus kinds (video / code / text / screen) and strategy options,
- the L1–L4 explanation depth ladder and its per-level actions,
- normalization of focus context and explanation preferences,
- preference updates driven by a learner verdict.

All functions are side-effect free: they validate and return plain dicts /
strings, and raise :class:`ValidationError` only for malformed input.
"""

from __future__ import annotations

import re
from typing import Any

from ..core import ValidationError

STRATEGY_KEYS: tuple[str, ...] = ("what", "why", "plain", "example")
LEVELS: tuple[str, ...] = ("L1", "L2", "L3", "L4")
VERDICTS: tuple[str, ...] = ("understood", "not_yet")
FOCUS_KINDS: tuple[str, ...] = ("video", "code", "text", "screen")

# P6-B: per-level answer length contract (characters counted on stripped text).
# No ``level`` keeps the legacy global ceiling owned by the service layer.
LEVEL_LIMITS: dict[str, int] = {"L1": 80, "L2": 180, "L3": 360, "L4": 700}
L1_MAX_SENTENCES = 2

_SENTENCE_RE = re.compile(r"[。！？!?；;\n]+")


def answer_limit(level: str) -> int | None:
    """Hard character ceiling for one level, or ``None`` when level is unset."""
    return LEVEL_LIMITS.get(level or "")


def count_sentences(text: Any) -> int:
    """Count non-empty sentence-like segments (Chinese/English punctuation + lines)."""
    raw = str(text or "").strip()
    if not raw:
        return 0
    return len([part for part in _SENTENCE_RE.split(raw) if part.strip()])


def over_limit(text: Any, level: str, hard_limit: int) -> bool:
    """Whether the answer breaks the level contract (or the global ceiling)."""
    raw = str(text or "").strip()
    limit = LEVEL_LIMITS.get(level or "")
    if limit is None:
        return len(raw) > hard_limit
    if len(raw) > limit:
        return True
    if level == "L1" and count_sentences(raw) > L1_MAX_SENTENCES:
        return True
    return False


def trim_to_contract(text: Any, level: str) -> tuple[str, bool]:
    """Cut an answer to the level contract at sentence boundaries.

    Returns ``(answer, trimmed)``. A single sentence that already exceeds the
    limit is hard-truncated; otherwise whole sentences are kept until adding
    the next one would cross the ceiling. L1 is additionally capped at
    :data:`L1_MAX_SENTENCES` sentences.
    """
    raw = str(text or "").strip()
    limit = LEVEL_LIMITS.get(level or "")
    if not limit:
        return raw, False
    max_sentences = L1_MAX_SENTENCES if level == "L1" else None
    if len(raw) <= limit and (max_sentences is None or count_sentences(raw) <= max_sentences):
        return raw, False
    sentences = [part.strip() for part in _SENTENCE_RE.split(raw) if part.strip()]
    if not sentences:
        return "", False
    kept: list[str] = []
    total = 0
    for sentence in sentences:
        if len(sentence) > limit:
            sentence = sentence[:limit]
        add = len(sentence) + (1 if kept else 0)
        if kept and total + add > limit:
            break
        if max_sentences is not None and len(kept) >= max_sentences:
            break
        kept.append(sentence)
        total += add
    if not kept:
        kept = [sentences[0][:limit]]
    out = "。".join(kept)
    return out, out != raw

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_CODE_RE = re.compile(
    r"```|`|\{|\}|;|\bdef\b|\bclass\b|\breturn\b|\bimport\b|\bfrom\b|"
    r"\bfunc\b|\bfn\b|->|=>|:=|\bfloat\b|\bint\b|\bstr\b|\bvar\b|\blet\b",
    re.IGNORECASE,
)

_CONTENT_LIMIT = 1200
_SIDE_LINE_LIMIT = 200
_SIDE_LINES = 2


def _clean_text(value: Any, name: str, limit: int) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValidationError(f"{name} 必须是字符串")
    text = value.strip()
    if _CONTROL_RE.search(text):
        raise ValidationError(f"{name} 含非法控制字符")
    if len(text) > limit:
        raise ValidationError(f"{name} 太长（最多 {limit} 字）")
    return text


def guess_focus_kind(text: Any) -> str:
    """Return ``"code"`` when the text carries code-shaped cues, else ``"text"``."""
    if text is None:
        return "text"
    raw = str(text or "").strip()
    if not raw:
        return "text"
    return "code" if _CODE_RE.search(raw) else "text"


def strategy_options(kind: str = "text") -> list[dict[str, str]]:
    """The four fixed strategy choices, with labels adapted to the focus kind."""
    if kind == "screen":
        what_label = "这张图在讲什么"
        why_label = "哪里有问题"
    elif kind == "code":
        what_label = "这行在干嘛"
        why_label = "为什么这样"
    else:
        what_label = "这段在干嘛"
        why_label = "为什么这样"
    return [
        {"key": "what", "label": what_label},
        {"key": "why", "label": why_label},
        {"key": "plain", "label": "换个说法"},
        {"key": "example", "label": "举个例子"},
    ]


def build_strategy_question(strategy: str, kind: str = "text") -> str:
    """Turn a strategy key into a natural Chinese question for the tutor."""
    if kind == "screen":
        if strategy == "what":
            return "这张截图里在讲什么？请先描述图里实际能看到的内容，再点出关键信息。"
        if strategy == "why":
            return "这张截图里哪里有问题、报错或最容易看不懂？请指出关键位置和原因。"
        if strategy == "plain":
            return "请换一个更通俗的说法，把这张截图里的内容讲清楚，短一点。"
        if strategy == "example":
            return "请结合这张截图给一个最小、能照着做或照着敲的例子。"
        raise ValueError(f"未知策略：{strategy}")
    line = "这一行" if kind == "code" else "这一段"
    if strategy == "what":
        return f"{line}在干嘛？它具体做了什么、表达了什么？"
    if strategy == "why":
        return "这里为什么要这样做？如果不这样做会怎样？"
    if strategy == "plain":
        return "请换一个更通俗的说法，把这一小段再讲一遍。"
    if strategy == "example":
        return "请给一个最小的例子，能照着做、照着敲。"
    raise ValueError(f"未知策略：{strategy}")


def level_actions(level: str) -> list[dict[str, str]]:
    """Available action keys/labels for one explanation depth level."""
    if level == "L1":
        return [
            {"key": "enough", "label": "够了"},
            {"key": "simplify", "label": "再说简单点"},
            {"key": "example", "label": "给例子"},
        ]
    if level == "L2":
        return [
            {"key": "enough", "label": "够了"},
            {"key": "example", "label": "给例子"},
            {"key": "upgrade", "label": "完整讲一遍"},
        ]
    if level == "L3":
        return [
            {"key": "enough", "label": "够了"},
            {"key": "upgrade", "label": "完整讲一遍"},
        ]
    if level == "L4":
        return [{"key": "enough", "label": "够了"}]
    raise ValueError(f"未知层级：{level}")


# Action -> next level when the learner did not find the answer sufficient.
# Only actions exposed by ``level_actions`` are resolvable; anything else stays
# ``None``.
_AFTER_MISS: dict[tuple[str, str], str] = {
    ("L1", "simplify"): "L2",
    ("L1", "example"): "L3",
    ("L2", "example"): "L3",
    ("L2", "upgrade"): "L4",
    ("L3", "upgrade"): "L4",
}


def level_action_result(level: str, action: str) -> dict[str, Any] | None:
    """Resolve an action on a level.

    Returns ``None`` when the action is not offered for this level; otherwise
    a result dict with ``done``, ``verdict`` and ``next_level``.
    """
    offered = {item["key"] for item in level_actions(level)}
    if action not in offered:
        return None
    if action == "enough":
        return {"done": True, "verdict": "understood", "next_level": ""}
    next_level = _AFTER_MISS.get((level, action), "")
    return {"done": False, "verdict": "", "next_level": next_level}


def escalate_after_miss(level: str, misses: int) -> str:
    """Jump straight to ``L4`` after two misses; otherwise stay at the level."""
    if level not in LEVELS:
        raise ValueError(f"未知层级：{level}")
    try:
        count = int(misses)
    except (TypeError, ValueError):
        count = 0
    count = max(0, count)
    if count >= 2 and level != "L4":
        return "L4"
    return level


def level_instruction(level: str) -> str:
    """Hard length/shape instruction for the model at one depth level."""
    if level == "L1":
        return (
            "只给一句话直答：先点出结论，说明这一小段在干什么；"
            "最多两句、不超过 80 字；不要展开推导、不要罗列背景，只保留结论和最直接依据。"
        )
    if level == "L2":
        return (
            "换一种更通俗的说法再讲一遍：可以用生活化比喻帮助理解，"
            "但不超过 180 字；先讲结论，再说卡点。"
        )
    if level == "L3":
        return (
            "给一个最小、能照着做或照着敲的例子：代码三到六行、对照原句逐句对应；"
            "不超过 360 字；例子要能直接跑通或直接照做，不要贴大段背景代码。"
        )
    if level == "L4":
        return (
            "做一个完整的 worked example：先分步推导，再给可照做的完整例子，"
            "最后点出新手常见误区；不超过 700 字；每一步都要对应到学生圈出的原句。"
        )
    return ""


def _side_lines(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        lines = [value]
    elif isinstance(value, (list, tuple)):
        lines = [str(item) for item in value]
    else:
        return []
    out: list[str] = []
    for raw in lines[:_SIDE_LINES]:
        cleaned = _CONTROL_RE.sub("", str(raw)).strip()
        if cleaned:
            out.append(cleaned[:_SIDE_LINE_LIMIT])
    return out


def normalize_focus_context(
    kind: str = "text",
    content: str = "",
    *,
    timecode: str = "",
    section: str = "",
    before_after: Any = None,
) -> dict[str, Any]:
    """Validate and normalize a focus context dict.

    Returns ``{"kind", "content", "timecode", "section", "before_after"}``;
    an invalid ``kind`` falls back to ``"text"``.
    """
    if kind not in FOCUS_KINDS:
        kind = "text"
    content = _clean_text(content, "content", _CONTENT_LIMIT)
    timecode = _clean_text(timecode, "timecode", 40)
    section = _clean_text(section, "section", 80)

    before: list[str] = []
    after: list[str] = []
    if isinstance(before_after, dict):
        before = _side_lines(before_after.get("before"))
        after = _side_lines(before_after.get("after"))
    elif isinstance(before_after, (list, tuple)):
        flattened = [str(item) for item in before_after]
        before = _side_lines(flattened[:_SIDE_LINES])
        after = _side_lines(flattened[_SIDE_LINES : _SIDE_LINES * 2])

    return {
        "kind": kind,
        "content": content,
        "timecode": timecode,
        "section": section,
        "before_after": {"before": before, "after": after},
    }


def normalize_explanation_prefs(prefs: Any) -> dict[str, Any]:
    """Read learner explanation preferences, falling back to defaults on dirty values."""
    raw = prefs if isinstance(prefs, dict) else {}
    style = raw.get("explanation.style", "conclusion_first")
    if style not in {"conclusion_first", "derivation_first"}:
        style = "conclusion_first"
    analogy = raw.get("explanation.analogy", False)
    analogy = bool(analogy) if isinstance(analogy, bool) else False
    length = raw.get("explanation.length", "brief")
    if length not in {"brief", "normal", "detailed"}:
        length = "brief"
    return {"style": style, "analogy": analogy, "length": length}


def preference_update_for_verdict(level: str, verdict: str) -> dict[str, str]:
    """Preference keys to persist after a learner verdict."""
    if verdict == "understood" and level in {"L1", "L2"}:
        return {"explanation.length": "brief"}
    if verdict == "understood" and level in {"L3", "L4"}:
        return {"explanation.length": "normal"}
    if verdict == "not_yet":
        return {"explanation.length": "detailed"}
    return {}
