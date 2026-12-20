"""Clean short concept labels: reject sentences, questions and ASR filler.

A concept label is a short term or identifier (``json.Marshal``, ``结构体 tag``,
``omitempty``, ``值接收者``). Anything that reads like a full ASR sentence, a
user question, a quiz title or a filler-filled utterance must be rejected so the
learner graph never stores polluted labels.
"""

from __future__ import annotations

import re

_PREFIX_RE = re.compile(r"^\s*(怎么写\s*\|\s*|第\s*\d+\s*(?:段|节|章)|怎么写\s*[:：]?\s*)")
_SPACE_RE = re.compile(r"\s+")
_PUNCT_RE = re.compile(r"[，。！？!；;、,/|：:？?！]+")
_QUESTION_RE = re.compile(r"[？?]")
_FILLER_PREFIXES = (
    "好 ", "好，", "好的", "好、", "那么", "对吧", "啊", "哎", "哦", "嗯", "唉",
    "这个", "那个", "我们", "大家", "然后", "就是", "其实", "直接", "一般来说",
    "一般", "然后呢", "其实呢", "那么呢", "对对", "是吧", "哦对",
)
_QUESTION_WORDS = (
    "怎么", "为什么", "什么", "如何", "怎样", "哪些", "是不是", "有没有",
    "是不是", "吗", "呢", "为何", "怎么回事",
)
_FILLER_TOKENS = ("对吧", "啊", "哎", "哦", "嗯", "唉", "对对", "是吧")


def clean_concept_name(value: Any, *, limit: int = 24) -> str:
    """Return a clean short label, or ``""`` when the value cannot be purified.

    Strips known prefixes (``怎么写 | ``, ``第 N 段``, ...) and collapses
    whitespace; sentences, questions, filler and over-long labels are rejected
    outright rather than truncated.
    """
    if value is None or not isinstance(value, str):
        return ""
    text = value.strip()
    text = _PREFIX_RE.sub("", text)
    text = _SPACE_RE.sub(" ", text).strip(" -·|")
    if not text:
        return ""
    if _QUESTION_RE.search(text) or _PUNCT_RE.search(text):
        return ""
    if any(word in text for word in _QUESTION_WORDS):
        return ""
    if text.startswith(_FILLER_PREFIXES):
        return ""
    if any(token in text for token in _FILLER_TOKENS):
        return ""
    if len(text) > limit:
        return ""
    return text


def is_clean_concept(value: Any) -> bool:
    """Whether ``value`` is already an accepted clean concept label."""
    if not isinstance(value, str):
        return False
    cleaned = clean_concept_name(value)
    return bool(cleaned) and cleaned == value.strip()
