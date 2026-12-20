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
    (("听得到", "听得见", "能听到", "能听见", "听到我说话", "听见我说话", "在听吗"), "听得到呀，我在呢。怎么啦？"),
    (("你好", "嗨", "在吗"), "我在呢，怎么啦？"),
    (("谢谢", "感谢"), "不客气，有不懂的随时问我～"),
    (("晚安",), "晚安，好好休息～"),
    (("再见", "拜拜"), "再见啦，下次听课见～"),
    (("你是谁",), "我是陪你上课的小页，帮你盯字幕、讲难点。"),
    (("加油",), "加油，坚持听完这一段就赢啦～"),
    (("我累了", "累了", "有点累", "好累", "好困", "困了"), "累了就歇两分钟，看看远处，再继续～"),
    (("别讲笔记", "别背笔记", "别老讲", "别只顾着", "不用讲笔记", "没让你讲", "谁让你讲", "别念了", "别讲了"), "好，先不讲笔记。你想聊什么，或者想让我做什么，直接说。"),
    (("停一下", "先停"), "好，先停。需要我做什么你直接说。"),
    (("我只是", "我刚才", "并没有", "没干什么", "没干嘛", "不是那个意思", "误会", "想多了"), "原来是这样，我刚才想多了 😅 你说，我听着。"),
    (("没听懂", "听不懂", "没看懂", "看不懂", "有点懵", "好懵"), "哪里没懂？把那句或那一小段圈出来，我换个更直白的说法。"),
    (("在干嘛", "在干什么", "干嘛呢", "干什么呢", "干啥呢"), "我在陪你上课呀，顺便等你随时叫我。怎么啦？"),
    (("好饿", "饿了"), "饿了就先垫两口，别硬撑～"),
    (("好无聊", "无聊", "好烦", "烦死", "崩溃了", "服了", "无语"), "怎么啦？想吐槽就吐槽，我听着。"),
    (("表演", "才艺", "唱首歌", "唱个歌", "唱一首", "跳个舞", "讲个故事", "卖个萌", "撒个娇", "整活", "逗我"),
     "那我给你表演个「秒懂」：你一指，我就答～ 还想看什么才艺？"),
)

# Summons with no keyword match, e.g. "小夜 小夜".
_FALLBACK_REPLY = "我在呢，怎么啦？"

# Bounds for the lightweight model call.
CHAT_MAX_TOKENS = 120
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
    """Short system + user messages for the lightweight model call.

    Deliberately excludes the current course title: injecting it made small
    talk ("表演一个才艺") snap back to the Go lesson and read notes aloud.
    """
    _ = course_title  # kept in the signature for callers; never prompt the course here
    system = (
        "你是陪用户上课的一对一学习小助手，叫小页。"
        "当前是课间闲聊或普通对话：回复 1–2 句，最多 45 个字，简短自然、口语化；"
        "不要提当前课程、不要背笔记、不要讲专业术语；"
        "用户让你表演才艺、聊天、吐槽或调侃时，就顺着接住，可以俏皮一点，"
        "不要拒绝，也不要说自己只负责讲课程。"
        "如果用户只是问你能不能听到、在不在，就简短回答听得到、我在，别主动提课程。"
        "不要一上来解释这句话和课程无关，直接回应对方。"
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": str(question or "").strip()},
    ]


def _default_client(settings: Any) -> Any:
    """Return the shared OpenAI-compatible client. Split out for monkeypatch."""
    from .llm import get_shared_client

    return get_shared_client(settings)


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
    on_delta: Any = None,
) -> ChatReply:
    """Produce a chat reply, falling back to rules on any failure.

    Never raises: timeouts, model errors and empty answers all degrade to the
    rule reply. When the model is not configured, no client is constructed.
    ``on_delta`` receives streamed text pieces so the card can render as the
    model speaks; the returned reply is still the trimmed final text.
    """
    if not bool(getattr(settings, "llm_configured", False)):
        return ChatReply(fallback_chat_reply(question), "通用", False)

    messages = build_chat_messages(question, course_title=course_title)
    try:
        if client is None:
            client = _default_client(settings)
        if on_delta is not None and hasattr(client, "chat_stream"):
            pieces: list[str] = []
            for piece in client.chat_stream(
                messages,
                max_tokens=CHAT_MAX_TOKENS,
                temperature=CHAT_TEMPERATURE,
                timeout=CHAT_TIMEOUT,
                retries=0,
            ):
                if not piece:
                    continue
                pieces.append(piece)
                try:
                    on_delta(piece)
                except Exception:
                    pass
            text = "".join(pieces)
        else:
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
