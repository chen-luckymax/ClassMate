"""Lightweight small-talk replies for the desktop pet.

Study questions still go through ``tutor.answer_question``; this module only
handles short non-course chat turns. When a text model is configured the pet
asks it once for a one- or two-line natural reply; otherwise, or on any
timeout / exception / empty answer, it falls back to rule-based lines.

The module is pure logic: it touches no Qt object and never opens a socket by
itself. A client can be injected so tests can exercise the model path
without real network calls.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# Short keyword rules kept as a deterministic fallback. The old rule reply
# led with a meta explanation ("这句和课程无关…"); that preamble is gone now.
_CHAT_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("你好", "嗨", "在吗"), "你好呀，今天听课顺不顺？"),
    (("谢谢", "感谢"), "不客气，有不懂的随时问我～"),
    (("晚安",), "晚安，好好休息～"),
    (("再见", "拜拜"), "再见啦，下次听课见～"),
    (("你是谁",), "我是陪你上课的小页，帮你盯字幕、讲难点。"),
    (("加油",), "加油，坚持听完这一段就赢啦～"),
    (("我累了", "累了"), "累了就歇两分钟，看看远处，再继续～"),
)

# Summons with no keyword match, e.g. "小夜 小夜".
_FALLBACK_REPLY = "我在呢，怎么啦？"

# Bounds for the lightweight model call.
CHAT_MAX_TOKENS = 180
CHAT_TEMPERATURE = 0.6
CHAT_TIMEOUT = 9.0


@dataclass(frozen=True)
class ChatReply:
    """One chat turn result.

    ``source`` matches the tutor source label shown next to the answer;
    ``from_model`` marks whether the text came from the configured model.
    """

    reply: str
    source: str
    from_model: bool


def fallback_chat_reply(question: str) -> str:
    """Deterministic rule reply for a chat turn (no model involved)."""
    normalized = str(question or "").lower()
    for keys, candidate in _CHAT_RULES:
        if any(key in normalized for key in keys):
            return candidate
    return _FALLBACK_REPLY


def build_chat_messages(question: str, *, course_title: str = "") -> list[dict[str, str]]:
    """Short system + user messages for the lightweight model call."""
    title = str(course_title or "").strip()
    title_line = f"当前课程：《{title}》。" if title else ""
    system = (
        "你是陪用户上课的一对一学习小助手，叫小页。"
        "课间闲聊时回复 1–2 句，简短自然、口语化，别长篇大论；"
        "不要一上来解释这句话和课程无关，直接回应对方。" + title_line
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": str(question or "").strip()},
    ]


def _default_client(settings: Any) -> Any:
    """Build the shared OpenAI-compatible client. Split out for monkeypatch."""
    from .llm import OpenAICompatibleClient

    return OpenAICompatibleClient(settings)


def _trim_model_reply(text: str) -> str:
    """Keep a model reply short: strip and drop extra paragraphs."""
    cleaned = str(text or "").strip()
    if not cleaned:
        return ""
    lines = [line.strip() for line in cleaned.splitlines() if line.strip()]
    return "\n".join(lines[:2])


def chat_reply(
    settings: Any,
    question: str,
    *,
    client: Any = None,
    course_title: str = "",
) -> ChatReply:
    """Produce a chat reply, falling back to rules on any failure.

    Never raises: timeouts, model errors and empty answers all degrade to the
    rule reply. When the model is not configured, no client is constructed.
    """
    if not bool(getattr(settings, "llm_configured", False)):
        return ChatReply(fallback_chat_reply(question), "通用", False)

    messages = build_chat_messages(question, course_title=course_title)
    own_client: Any = None
    try:
        if client is None:
            own_client = _default_client(settings)
            client = own_client
        text = client.chat(
            messages,
            max_tokens=CHAT_MAX_TOKENS,
            temperature=CHAT_TEMPERATURE,
            timeout=CHAT_TIMEOUT,
            retries=0,
        )
        reply = _trim_model_reply(text)
        if not reply:
            return ChatReply(fallback_chat_reply(question), "通用", False)
        return ChatReply(reply, "通用", True)
    except Exception:
        return ChatReply(fallback_chat_reply(question), "通用", False)
    finally:
        if own_client is not None:
            try:
                own_client.close()
            except Exception:
                pass
