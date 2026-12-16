"""旁听：不贴链接，直接听电脑正在放的声音。"""

from __future__ import annotations

import html
import importlib.util
from pathlib import Path
from typing import Any

import streamlit as st

from classmate import live as live_mod
from classmate import runner

from .context import settings
from .panels import SCENARIO_OPTIONS


def _loopback_device_names() -> list[str]:
    try:
        return [str(d["name"]) for d in live_mod.list_loopback_devices()]
    except Exception:
        return []


def _start_live(subject: str, chunk_seconds: int, device: str | None, scenario: str | None = None) -> None:
    job = runner.start_live_job(
        settings(),
        subject=subject,
        chunk_seconds=float(chunk_seconds),
        device=device,
        scenario=scenario,
    )
    st.session_state["live_dir"] = job["out_dir"]
    st.session_state["live_subject"] = subject
    st.rerun()


def render() -> None:
    st.markdown('<div class="hero-kicker">Live capture</div>', unsafe_allow_html=True)
    st.markdown('<h2 style="margin:.2rem 0 .4rem;">旁听</h2>', unsafe_allow_html=True)
    st.caption("不贴链接。抓电脑正在放的声音，每 90 秒落一段转写；按「这里没懂」就出一段能贴进笔记的补丁。")

    out_dir = str(st.session_state.get("live_dir", "") or "")
    if not out_dir:
        has_whisper = importlib.util.find_spec("faster_whisper") is not None
        has_soundcard = importlib.util.find_spec("soundcard") is not None
        if not has_whisper:
            st.warning("旁听需要本地转写：`.venv\\Scripts\\python.exe -m pip install faster-whisper`。装上后重启。")
        if not has_soundcard:
            st.error("缺少 soundcard：`.venv\\Scripts\\python.exe -m pip install soundcard`。")
        with st.container(border=True):
            with st.form("live_start"):
                subject = st.text_input(
                    "课程名", value=str(st.session_state.get("live_subject", "Go")), help="用于热词和补丁标题，不用很准。"
                )
                chunk_seconds = st.slider("每段多少秒", 30, 180, 90, 15)
                devices = _loopback_device_names()
                device_label = st.selectbox("扬声器环回设备", ["（默认扬声器）", *devices])
                started = st.form_submit_button(
                    "开始旁听",
                    type="primary",
                    use_container_width=True,
                    disabled=not (has_whisper and has_soundcard),
                )
            if started:
                _start_live(
                    subject.strip() or "旁听",
                    int(chunk_seconds),
                    None if device_label == "（默认扬声器）" else device_label,
                    scenario=SCENARIO_OPTIONS.get(str(st.session_state.get("note_scenario_label", "课程笔记")), "course"),
                )
        st.info("隐私：只抓系统声音，不录麦克风；不按「没懂」不截屏；停止后不再读音频。")
        st.caption("第一次用 faster-whisper 会下载模型，可能等几分钟；之后是本地转写。")
        return

    _render_live_panel(out_dir)


@st.fragment(run_every=2.0)
def _render_live_panel(out_dir: str) -> None:
    info = runner.live_status(settings(), out_dir)
    status = str(info.get("status", "unknown"))
    subject = str(info.get("job", {}).get("subject") or st.session_state.get("live_subject") or "旁听")
    labels = {
        "running": "正在采集系统声音",
        "stopped": "已停止",
        "error": "出错了",
        "unknown": "启动中",
    }
    color = {"running": "#b3261e", "error": "#b3261e", "stopped": "#116b63"}.get(status, "#9a5b16")
    st.markdown(
        f'<span style="color:{color};font-size:1.1rem;">●</span> '
        f'<b>{labels.get(status, status)}</b> · {info.get("chunks", 0)} 段 · {html.escape(subject)}',
        unsafe_allow_html=True,
    )
    st.caption(f"输出：{out_dir}")

    c1, c2, c3 = st.columns([2, 1, 1])
    with c1:
        if st.button("这里没懂 · 生成补丁", type="primary", use_container_width=True, key=f"live_ask_{out_dir}"):
            st.session_state["live_ask_open"] = True
    with c2:
        stop = st.button("停止并出笔记", use_container_width=True, key=f"live_stop_{out_dir}", disabled=status != "running")
        if stop:
            runner.stop_live_job(out_dir)
            st.info("已发送停止信号，等当前段收尾。")
    with c3:
        if st.button("换一个会话", use_container_width=True, key=f"live_reset_{out_dir}"):
            for key in ("live_dir", "live_ask_open", "last_patch"):
                st.session_state.pop(key, None)
            st.rerun()

    if st.session_state.get("live_ask_open"):
        question = st.text_input(
            "哪里没懂（可不填）",
            key=f"live_q_{out_dir}",
            placeholder="例：为什么 i++ 和 i += 2 不一样？",
        )
        if st.button("让助教看最近三分钟", key=f"live_help_{out_dir}", use_container_width=True):
            with st.spinner("看最近三分钟的字幕…"):
                result = live_mod.explain_last(
                    out_dir=Path(out_dir),
                    settings=settings(),
                    question=question,
                    subject=subject,
                )
            if result.get("ok"):
                st.session_state["last_patch"] = result.get("answer", "")
                st.rerun()
            else:
                st.warning(result.get("error", "补丁生成失败"))

    if st.session_state.get("last_patch"):
        st.markdown("**刚生成的补丁**")
        st.markdown(st.session_state["last_patch"])

    with st.expander(f"最近一段转写（{info.get('chunks', 0)} 段）", expanded=status == "running"):
        st.code(info.get("latest") or "（还没有转写到文字）", language="text")
        if info.get("transcript"):
            st.download_button(
                "下载完整转写",
                info.get("transcript", ""),
                file_name="live_transcript.txt",
                mime="text/plain",
                use_container_width=True,
            )

    if info.get("note"):
        st.success("笔记已生成")
        d1, d2 = st.columns(2)
        with d1:
            st.download_button(
                "下载 note.md",
                info.get("note_text", ""),
                file_name="live_note.md",
                mime="text/markdown",
                use_container_width=True,
            )
        with d2:
            docx_path = Path(out_dir) / "note.docx"
            if docx_path.exists():
                st.download_button(
                    "下载 note.docx",
                    docx_path.read_bytes(),
                    file_name="live_note.docx",
                    mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    use_container_width=True,
                )
        with st.expander("看笔记"):
            st.markdown(info.get("note_text", ""))

    if info.get("patches_text"):
        with st.expander("所有补丁"):
            st.markdown(info["patches_text"])

    if status == "error":
        st.error(str(info.get("state", {}).get("error") or "旁听进程退出了"))
        st.code(runner.read_log_tail(info.get("log", ""), 6000) or "（没有日志）", language="text")
