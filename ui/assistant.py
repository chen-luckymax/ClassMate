"""课伴：坐在旁边一起上课的答疑面板。

学生看视频时不用先写“从第几秒到第几秒”——课伴自己按当前播放头取附近字幕，
再加上当前打开的笔记块；可以打字，也可以按住麦克风说一句，语音在本机转成文字。
"""

from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path
from typing import Any

import streamlit as st

from classmate import desktop_runs, pet_prefs, segment_help, voice_input
from classmate.llm import LLMError, OpenAICompatibleClient
from classmate.profile import ProfileStore
from classmate.prompts import CHAT_SYSTEM
from classmate.tutor import DEFAULT_ASK, QUICK_QUESTIONS
from classmate.tutor import build_prompt as _build_tutor_prompt
from classmate.utils import chat_link, format_timestamp, truncate_text

from .context import settings


def _open_key(run_id: str) -> str:
    return f"assistant_open_{run_id}"


def _pending_key(run_id: str) -> str:
    return f"pending_question_{run_id}"


def _chat_key(run_id: str) -> str:
    return f"chat_{run_id}"


def is_open(run_id: str) -> bool:
    return bool(st.session_state.get(_open_key(run_id)))


def has_pending(run_id: str) -> bool:
    return bool(str(st.session_state.get(_pending_key(run_id)) or "").strip())


def current_playhead(run_id: str, fallback: float) -> float:
    """Read the bridge when the button callback fires; page args may be minutes old."""
    try:
        live = desktop_runs.read_ui_t(settings(), run_id)
    except Exception:
        live = {}
    if str(live.get("source")) == "player":
        try:
            return max(0.0, float(live.get("t", fallback)))
        except (TypeError, ValueError):
            return float(fallback)
    return float(fallback)


def request(run_id: str, question: str, at: float) -> None:
    """Button callback: open the panel and queue one question at the live playhead."""
    st.session_state[_open_key(run_id)] = True
    st.session_state[_pending_key(run_id)] = question
    st.session_state[f"assistant_t_{run_id}"] = current_playhead(run_id, at)


def close(run_id: str) -> None:
    st.session_state[_open_key(run_id)] = False


def _learner_excerpt() -> str:
    try:
        store = ProfileStore(settings())
        try:
            learner = store.get()
        finally:
            store.close()
        return truncate_text(str(learner), 1200) if learner else ""
    except Exception:
        return ""


def build_prompt(
    work_dir: Path,
    timeline: dict[str, Any],
    playhead: float,
    note_markdown: str,
    question: str,
) -> str:
    """Everything the tutor sees for one question: nearby captions + open note."""
    return _build_tutor_prompt(
        work_dir,
        timeline,
        playhead,
        note_markdown,
        question,
        learner_excerpt=_learner_excerpt(),
    )


def _answer(run_id: str, work_dir: Path, timeline: dict[str, Any], playhead: float, note_markdown: str, question: str) -> None:
    chat = st.session_state.setdefault(_chat_key(run_id), [])
    chat.append({"role": "user", "content": question})
    if not settings().llm_configured:
        chat.append({"role": "assistant", "content": "还没配置文本模型，请先到「设置」检查模型地址和密钥，再来问我。"})
        return
    payload = [{"role": "system", "content": CHAT_SYSTEM}]
    for message in chat[:-1][-8:]:
        payload.append({"role": message["role"], "content": truncate_text(str(message["content"]), 1200)})
    payload.append(
        {
            "role": "user",
            "content": build_prompt(work_dir, timeline, playhead, note_markdown, question),
        }
    )
    client = OpenAICompatibleClient(settings())
    try:
        with st.spinner("课伴在看字幕和笔记…"):
            answer = client.chat(payload, max_tokens=1000, temperature=0.2, timeout=120, retries=1)
    except LLMError as exc:
        chat.append({"role": "assistant", "content": f"课伴暂时没回应：{exc}"})
        return
    finally:
        client.close()
    chat.append({"role": "assistant", "content": answer})


def _render_messages(run_id: str, chat: list[dict[str, str]]) -> None:
    if not chat:
        st.caption("这里会自动带上你正看到的字幕和笔记。直接问，或者按下面的话筒说一句。")
        return
    for message in chat[-16:]:
        with st.chat_message(message["role"]):
            if message["role"] == "assistant":
                st.markdown(chat_link(str(message["content"]), run_id), unsafe_allow_html=True)
            else:
                st.markdown(str(message["content"]))


def render_panel(
    run_id: str,
    work_dir: Path,
    timeline: dict[str, Any],
    playhead: float,
    note_markdown: str,
) -> None:
    chat = st.session_state.setdefault(_chat_key(run_id), [])
    with st.container(border=True, key="assistant"):
        head, shut = st.columns([4.2, 1.0], vertical_alignment="center")
        with head:
            st.markdown("#### 课伴")
        with shut:
            st.button("收起", key=f"assistant_close_{run_id}", use_container_width=True, on_click=close, args=(run_id,))
        window = segment_help.segment_window(work_dir, playhead)
        if window.get("ok"):
            st.caption(
                f"正在陪你听 {format_timestamp(playhead)} · 它能看到这一段字幕 "
                f"{format_timestamp(float(window.get('start', 0)))}–{format_timestamp(float(window.get('end', 0)))}"
            )
            with st.expander("它看到的字幕", expanded=False):
                st.code(str(window.get("text", "")), language="text")
        else:
            st.caption(f"正在陪你听 {format_timestamp(playhead)} · {window.get('error', '暂无字幕')}")

        # 先看对话：点“这一段没懂”后，答案就在上下文正下方，不用先翻过输入框。
        _render_messages(run_id, chat)
        if has_pending(run_id):
            pending_preview = str(st.session_state.get(_pending_key(run_id)) or "").strip()
            with st.chat_message("user"):
                st.markdown(pending_preview)

        st.markdown('<div class="assistant-divider"></div>', unsafe_allow_html=True)
        cols = st.columns(2)
        for index, (label, preset) in enumerate(QUICK_QUESTIONS):
            with cols[index % 2]:
                st.button(
                    label,
                    key=f"assistant_quick_{run_id}_{index}",
                    use_container_width=True,
                    on_click=_queue,
                    args=(run_id, preset, playhead),
                )

        with st.form(key=f"assistant_form_{run_id}", clear_on_submit=True, border=False):
            typed = st.text_input(
                "打字问课伴",
                key=f"assistant_text_{run_id}",
                placeholder="比如：为什么这里要加 omitempty？",
                label_visibility="collapsed",
            )
            sent = st.form_submit_button("发送", type="primary", use_container_width=True)
        if sent and typed.strip():
            st.session_state[_pending_key(run_id)] = typed.strip()
            st.session_state[f"assistant_t_{run_id}"] = float(playhead)

        if not pet_prefs.web_voice_enabled(settings()):
            st.caption("🤫 勿扰模式中：网页端暂停麦克风录音与语音转写，打字提问照常可用。可在「设置 → 桌面课伴」关闭勿扰。")
        elif importlib.util.find_spec("faster_whisper") is not None:
            st.caption("也可以点话筒直接说，说完再点停止，自动转成文字。")
            audio = st.audio_input("语音问课伴", key=f"assistant_voice_{run_id}", label_visibility="collapsed")
            if audio is not None:
                data = audio.getvalue()
                digest = hashlib.sha1(data).hexdigest()
                if digest != st.session_state.get(f"assistant_voice_digest_{run_id}"):
                    st.session_state[f"assistant_voice_digest_{run_id}"] = digest
                    try:
                        with st.spinner("正在把语音转成文字…"):
                            text = voice_input.transcribe_wav(data, settings())
                    except Exception as exc:
                        st.warning(f"语音转文字失败：{exc}")
                    else:
                        if text:
                            st.session_state[_pending_key(run_id)] = text
                            st.session_state[f"assistant_t_{run_id}"] = float(playhead)
                        else:
                            st.warning("没听清，再说一次试试。")
        else:
            st.caption("当前环境没装 faster-whisper，语音提问暂不可用；可以打字问。")

        pending = str(st.session_state.pop(_pending_key(run_id), "") or "").strip()
        if pending:
            at_t = float(st.session_state.pop(f"assistant_t_{run_id}", playhead))
            _answer(run_id, work_dir, timeline, at_t, note_markdown, pending)
            st.rerun()


def _queue(run_id: str, question: str, at: float) -> None:
    st.session_state[_pending_key(run_id)] = question
    st.session_state[f"assistant_t_{run_id}"] = current_playhead(run_id, at)