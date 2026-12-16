"""旁听：不贴链接，直接听电脑正在放的声音。"""

from __future__ import annotations

import html
import importlib.util
from pathlib import Path

import streamlit as st

from classmate import live as live_mod
from classmate import runner
from classmate.docx_export import export_docx_for_note

from .context import settings
from .panels import SCENARIO_HELP, SCENARIO_OPTIONS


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
    st.session_state["live_scenario"] = scenario or "course"
    st.rerun()


def _render_how_to_use(expanded: bool = False) -> None:
    with st.expander("怎么用（第一次看这里）", expanded=expanded):
        st.markdown(
            "1. 打开你要听的课或会议，用电脑正常播放声音（外放或耳机都行，旁听抓的是系统正在播放的声音，不录麦克风）。\n"
            "2. 下面填一个「听课主题」（比如 Go 并发、高数第 3 章），用来认专业词和起笔记标题；不填也能跑。\n"
            "3. 扬声器环回设备保持「默认扬声器」即可；每段秒数先用 90 秒。\n"
            "4. 点「开始旁听」。页面每 2 秒刷新一次，每 90 秒把刚听到的一段转成文字，下面「最近一段转写」能直接看到。\n"
            "5. 哪一段没听懂，点「这里没懂 · 生成补丁」，AI 只看最近三分钟转写，用大白话讲给你听。\n"
            "6. 听完有两种停法：「只停止（先不出笔记）」只保存转写文字；「停止并生成笔记」会再花一次模型调用把整段转写成笔记。"
            "就算先点了只停止，之后也可以点「用已听到的内容生成笔记」补出来。"
        )
        st.caption("隐私：只抓系统声音，不录音；不点「没懂」不截屏；换会话前会先停掉正在跑的旁听进程。")


def _render_start_form() -> None:
    has_whisper = importlib.util.find_spec("faster_whisper") is not None
    has_soundcard = importlib.util.find_spec("soundcard") is not None
    if not has_whisper:
        st.warning("旁听需要本地转写：`.venv\\Scripts\\python.exe -m pip install faster-whisper`。装上后重启。")
    if not has_soundcard:
        st.error("缺少 soundcard：`.venv\\Scripts\\python.exe -m pip install soundcard`。")
    with st.container(border=True):
        with st.form("live_start"):
            subject = st.text_input(
                "听课主题 / 课程名",
                value=str(st.session_state.get("live_subject", "")),
                placeholder="比如：Go 并发 / 高数第 3 章（不填就叫“旁听”）",
                help="只用来认专业词和起笔记标题，不用很准。",
            )
            scenario_labels = list(SCENARIO_OPTIONS)
            stored_scenario = str(st.session_state.get("live_scenario", "course"))
            current_label = next(
                (label for label, value in SCENARIO_OPTIONS.items() if value == stored_scenario),
                scenario_labels[0],
            )
            scenario_label = st.selectbox(
                "产出类型",
                scenario_labels,
                index=scenario_labels.index(current_label),
                key="live_scenario_label",
            )
            scenario = SCENARIO_OPTIONS[scenario_label]
            st.caption(SCENARIO_HELP.get(scenario, ""))
            c1, c2 = st.columns(2)
            with c1:
                chunk_seconds = st.slider("每段多少秒", 30, 180, 90, 15, help="越短越及时，但每段残句也越多。先试 90 秒。")
            with c2:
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
                scenario=scenario,
            )


def render() -> None:
    st.markdown('<div class="hero-kicker">Live capture</div>', unsafe_allow_html=True)
    st.markdown('<h2 style="margin:.2rem 0 .4rem;">旁听</h2>', unsafe_allow_html=True)
    st.caption("不贴链接。听电脑正在放的声音，每隔一段落一次转写；没听懂点「这里没懂」，听完可以只停止，也可以顺手出笔记。")

    out_dir = str(st.session_state.get("live_dir", "") or "")
    if not out_dir:
        _render_how_to_use(expanded=True)
        _render_start_form()
        st.caption("第一次用 faster-whisper 会下载模型，可能等几分钟；之后都是本地转写。")
        return

    _render_how_to_use(expanded=False)
    _render_live_panel(out_dir)


@st.fragment(run_every=2.0)
def _render_live_panel(out_dir: str) -> None:
    info = runner.live_status(settings(), out_dir)
    status = str(info.get("status", "unknown"))
    job = info.get("job") or {}
    subject = str(job.get("subject") or st.session_state.get("live_subject") or "旁听")
    labels = {
        "running": "正在采集系统声音",
        "stopped": "已停止",
        "error": "出错了",
        "unknown": "启动中",
    }
    color = {"running": "#b3261e", "error": "#b3261e", "stopped": "#116b63"}.get(status, "#9a5b16")
    chunks = int(info.get("chunks", 0) or 0)
    st.markdown(
        f'<span style="color:{color};font-size:1.1rem;">●</span> '
        f'<b>{labels.get(status, status)}</b> · 已转写 {chunks} 段 · {html.escape(subject)}',
        unsafe_allow_html=True,
    )
    if info.get("note_building"):
        st.info("正在用已经听到的转写生成笔记，通常几十秒；可以先看下面的转写。")
    st.caption(f"输出目录：{out_dir}")

    c1, c2, c3 = st.columns([1.6, 1.5, 1.0])
    with c1:
        if st.button("这里没懂 · 生成补丁", type="primary", use_container_width=True, key=f"live_ask_{out_dir}"):
            st.session_state["live_ask_open"] = True
    with c2:
        running = status == "running"
        stop_only_col, stop_note_col = st.columns(2)
        with stop_only_col:
            if st.button(
                "只停止",
                use_container_width=True,
                key=f"live_stop_only_{out_dir}",
                disabled=not running,
                help="只停掉采集，不出笔记；已经转写的段落会保留，之后还能再点生成笔记。",
            ):
                runner.stop_live_job(out_dir, note=False)
                st.info("已发送停止信号，最多一两秒就会停；转写内容会保留。")
        with stop_note_col:
            if st.button(
                "停止并出笔记",
                use_container_width=True,
                key=f"live_stop_note_{out_dir}",
                disabled=not running,
                help="停掉采集后，立刻用全部转写生成一篇笔记。",
            ):
                runner.stop_live_job(out_dir, note=True)
                st.info("已发送停止信号，停完会自动生成笔记。")
    with c3:
        if st.button("换一个会话", use_container_width=True, key=f"live_reset_{out_dir}"):
            if info.get("alive"):
                # Never leave the old recorder running in the background.
                runner.stop_live_job(out_dir, note=False)
                st.warning("已先停掉正在跑的旁听；等上方显示「已停止」后再点一次「换一个会话」即可开新的。")
            else:
                for key in ("live_dir", "live_ask_open", "last_patch"):
                    st.session_state.pop(key, None)
                st.rerun()

    if status == "stopped" and not info.get("note") and not info.get("note_building") and chunks > 0:
        st.markdown("#### 还没出笔记")
        st.caption("转写内容都在。想现在整理成笔记就点下面；想继续听就开一个新会话。")
        if st.button("用已听到的内容生成笔记", type="primary", use_container_width=True, key=f"live_make_note_{out_dir}"):
            runner.start_live_note_job(
                settings(),
                out_dir=Path(out_dir),
                subject=subject,
                scenario=job.get("scenario") or None,
            )
            st.rerun()
    if info.get("note_error"):
        st.error(f"笔记没生成成功：{info['note_error']}")
        note_log = (info.get("note_job") or {}).get("log", "")
        if note_log:
            with st.expander("生成笔记的日志", expanded=False):
                st.code(runner.read_log_tail(note_log, 6000) or "（没有日志）", language="text")

    if st.session_state.get("live_ask_open"):
        st.markdown("#### 哪里没懂")
        st.caption("AI 只看最近三分钟的转写，用大白话讲；答案会写进补丁，出笔记时一起带上。")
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

    with st.expander(f"最近一段转写（共 {chunks} 段）", expanded=status == "running"):
        st.code(info.get("latest") or "（还没有转写到文字）", language="text")
        if info.get("transcript"):
            st.download_button(
                "下载完整转写（txt）",
                info.get("transcript", ""),
                file_name=f"{subject}_转写.txt",
                mime="text/plain",
                use_container_width=True,
            )

    if info.get("note"):
        st.success("笔记已生成")
        note_path = Path(info["note"])
        docx_path = export_docx_for_note(note_path)
        d1, d2 = st.columns([1.4, 1.0])
        with d1:
            if docx_path is not None:
                st.download_button(
                    "下载 Word 笔记（.docx）",
                    docx_path.read_bytes(),
                    file_name=f"{subject}.docx",
                    mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    use_container_width=True,
                    key=f"live_docx_{out_dir}",
                )
            else:
                st.caption("Word 导出失败，可先用右侧的纯文本版。")
        with d2:
            st.download_button(
                "Markdown 纯文本",
                info.get("note_text", ""),
                file_name=f"{subject}.md",
                mime="text/markdown",
                use_container_width=True,
                key=f"live_md_{out_dir}",
            )
        with st.expander("看笔记"):
            st.markdown(info.get("note_text", ""))

    if info.get("patches_text"):
        with st.expander("所有补丁"):
            st.markdown(info["patches_text"])

    if status == "error":
        st.error(str(info.get("state", {}).get("error") or "旁听进程退出了"))
        st.code(runner.read_log_tail(info.get("log", ""), 6000) or "（没有日志）", language="text")