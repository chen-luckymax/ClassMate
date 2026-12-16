"""Shared Q&A brain for the listening page and the desktop companion.

Both surfaces ask the same question: the learner paused at ``playhead``, here
are the nearby subtitle cues and the open note, answer like a classmate sitting
next to them. Desktop questions are ephemeral chat turns (not written back to
``note.md``): asking five follow-up questions must not bloat the note.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import segment_help
from .prompts import CHAT_SYSTEM
from .utils import format_timestamp, truncate_text

DEFAULT_ASK = "这一段我没太听懂，用大白话讲讲在说什么、为什么。"
QUICK_QUESTIONS: tuple[tuple[str, str], ...] = (
    ("说人话再讲一遍", "这里讲得太绕了，请用大白话再讲一遍，并配一个生活化的例子。"),
    ("举个例子", "请给一个最小、能照着敲的例子，帮我理解当前这一段。"),
    ("为什么这样？", "当前这一段为什么要这样做？不这样做会怎样？"),
    ("这里有什么坑？", "当前这一段里新手最容易踩什么坑？怎么避开？"),
)


def note_markdown(work_dir: str | Path, limit: int = 3500) -> str:
    try:
        text = (Path(work_dir) / "note.md").read_text(encoding="utf-8")
    except OSError:
        return ""
    return truncate_text(text, limit)


def build_prompt(
    work_dir: str | Path,
    timeline: dict[str, Any],
    playhead: float,
    note_text: str,
    question: str,
    *,
    learner_excerpt: str = "",
) -> str:
    title = str(timeline.get("title") or "这节课")
    window = segment_help.segment_window(work_dir, playhead)
    parts: list[str] = [f"学生正在看《{title}》，播放到 {format_timestamp(playhead)}。"]
    if window.get("ok"):
        start = format_timestamp(float(window.get("start", 0)))
        end = format_timestamp(float(window.get("end", 0)))
        parts.append(
            f"当前这一段字幕（{start}–{end}，节标题：{window.get('title', '')}）：\n"
            f"{truncate_text(str(window.get('text', '')), 3000)}"
        )
    else:
        parts.append(f"当前字幕定位失败：{window.get('error', '没有可用字幕')}")
    if note_text.strip():
        parts.append("学生当前的笔记内容：\n" + truncate_text(note_text, 3500))
    if learner_excerpt.strip():
        parts.append("学生画像：" + truncate_text(learner_excerpt, 1200))
    parts.append("学生问题：" + question)
    return "\n\n".join(parts)


def answer_question(
    settings: Any,
    *,
    work_dir: str | Path,
    timeline: dict[str, Any],
    playhead: float,
    question: str,
    note_text: str = "",
    history: list[dict[str, str]] | None = None,
    learner_excerpt: str = "",
    client: Any = None,
) -> str:
    """Answer one follow-up at the current playhead without touching note.md."""
    from .llm import LLMError, OpenAICompatibleClient

    if not getattr(settings, "llm_configured", True):
        raise RuntimeError("还没配置文本模型，请先到「设置」检查模型地址和密钥。")
    asked = question.strip() or DEFAULT_ASK
    payload: list[dict[str, str]] = [{"role": "system", "content": CHAT_SYSTEM}]
    for message in (history or [])[-8:]:
        role = str(message.get("role") or "")
        content = str(message.get("content") or "")
        if role in {"user", "assistant"} and content.strip():
            payload.append({"role": role, "content": truncate_text(content, 1200)})
    payload.append(
        {
            "role": "user",
            "content": build_prompt(work_dir, timeline, playhead, note_text, asked, learner_excerpt=learner_excerpt),
        }
    )
    owns_client = client is None
    if client is None:
        client = OpenAICompatibleClient(settings)
    try:
        return client.chat(payload, max_tokens=1000, temperature=0.2, timeout=120, retries=1)
    except LLMError:
        raise
    finally:
        if owns_client:
            try:
                client.close()
            except Exception:
                pass