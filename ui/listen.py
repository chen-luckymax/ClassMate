"""听课：video on the left, the note as the main stage, the tutor as a drawer.

The note is what the learner came for, so it gets the wide column and its own
card. Video, chapters and the per-section "懂了 / 没懂" sit beside it; the tutor
only takes space when it is opened.
"""

from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any

import streamlit as st
import streamlit.components.v1 as components

from classmate import api as api_mod
from classmate import desktop, runner, segment_help
from classmate.archive import Archive
from classmate.docx_export import export_docx_for_note
from classmate.llm import LLMError, OpenAICompatibleClient
from classmate.note_text import split_note_sections
from classmate.profile import ProfileStore, concept_from_title, normalize_concept
from classmate.prompts import CHAT_SYSTEM, PROFILE_EXTRACT_SYSTEM
from classmate.rendering import render_markdown, render_note
from classmate.utils import chat_link, format_timestamp, read_json, truncate_text

from . import practice
from .context import active_run_id, find_run, service, settings
from .panels import DIMENSION_LABELS


def hero() -> None:
    st.markdown(
        """<div class="hero">
        <div class="hero-kicker">Evidence-grounded video notes</div>
        <h1>不是把视频压成摘要，<br/>是把一节课写成你的笔记。</h1>
        <p>ClassMate 先把字幕切成节；讲师按所选骨架写（课程笔记 / 会议纪要 / 培训手册），质检员核对代码、报错原文和图注。配图有用率、误杀率不做假，留给第一质检员人工测量。</p>
        <p style="opacity:.75">抽帧默认关闭（<code>CLASSMATE_CAPTURE_FRAMES=true</code> 才启用）。默认配置下，图由笔记内容渲染，不读视频画面。</p>
        </div>""",
        unsafe_allow_html=True,
    )
    st.write("")
    c1, c2, c3 = st.columns(3)
    with c1:
        st.markdown("#### 1 · 粘链接或本地视频")
        st.caption("支持 B 站链接、本地 mp4，以及 srt/vtt/json 字幕。没字幕时会尝试 faster-whisper。")
    with c2:
        st.markdown("#### 2 · 读笔记、改代码")
        st.caption("笔记里的「试一试」可以直接提交：本机沙箱真实运行，对照题面批改。")
    with c3:
        st.markdown("#### 3 · 反馈会留下")
        st.caption("写一句“哪里不对”，下次生成就带着这条走；勾上长期规则则每节课都遵守。")
    st.info("用右上角的「＋ 新视频」开始；已有笔记在顶部「当前看的笔记」里切换。")


def section_at(timeline: dict[str, Any], t: float) -> dict[str, Any] | None:
    sections = timeline.get("sections", [])
    for section in sections:
        if float(section.get("start", 0)) <= t <= float(section.get("end", 0)):
            return section
    return min(sections, key=lambda s: abs(float(s.get("start", 0)) - t)) if sections else None


def jump_to(t: float) -> None:
    run_id = st.session_state.get("run_id", "")
    st.query_params["run"] = run_id
    st.query_params["t"] = str(int(t))
    desktop.write_ui_t(settings(), run_id, float(t), source="ui")
    # A help panel opened at the old playhead must not answer for the new one.
    for key in (f"seg_help_open_{run_id}", f"seg_help_t_{run_id}", f"seg_last_{run_id}"):
        st.session_state.pop(key, None)
    st.rerun()


def _open_segment_help(run_id: str, at: float) -> None:
    """Open the "this part" panel at one timestamp; the next render picks it up."""
    st.session_state[f"seg_help_open_{run_id}"] = True
    st.session_state[f"seg_help_t_{run_id}"] = float(at)
    st.session_state.pop(f"seg_last_{run_id}", None)
    desktop.write_ui_t(settings(), run_id, float(at), source="ui")


def _playhead(timeline: dict[str, Any]) -> float:
    try:
        t = float(st.query_params.get("t", 0) or 0)
    except (TypeError, ValueError):
        t = 0.0
    duration = float(timeline.get("duration", 0) or 0)
    if duration > 0:
        t = min(max(0.0, t), max(0.0, duration - 0.5))
    return t


@st.fragment(run_every=2.0)
def _render_waiting(run_id: str, work_dir: Path) -> None:
    info = service().get_status(run_id)
    st.markdown(f"### 正在处理 · {html.escape(run_id)}")
    st.progress(info["progress"], text=info["message"] or "启动中，等 ffmpeg / 模型响应…")
    if info["status"] == "failed":
        st.error(str(info["state"].get("error", "运行失败")))
    elif info["status"] == "completed":
        st.success("处理完成，正在刷新")
        st.rerun(scope="app")
    elif not info["alive"] and info["status"] not in {"completed"}:
        st.warning("后台进程已经退出，但没有写入完成状态。下面是日志最后一段。")
    with st.expander("运行日志（最后一段）", expanded=info["status"] == "failed"):
        st.code(runner.read_log_tail(info["log"], 6000) or "（还没有日志）", language="text")
    c1, c2 = st.columns([1, 4])
    with c1:
        if st.button("取消运行", use_container_width=True):
            if runner.stop_job(settings(), run_id):
                st.warning("已发送取消信号。")
            else:
                st.info("进程已经结束。")
    with c2:
        st.caption(f"日志：{info['log']}")


def _render_failed(run: dict[str, Any], work_dir: Path, run_id: str) -> None:
    state = read_json(work_dir / "run.json", {})
    st.error(f"这次运行失败：{state.get('error', 'unknown')}")
    info = service().get_status(run_id)
    with st.expander("运行日志（最后一段）", expanded=True):
        st.code(runner.read_log_tail(info["log"], 6000) or "（没有日志）", language="text")
    st.json(state)


def _short_title(text: str, limit: int = 24) -> str:
    clean = " ".join(str(text or "").split())
    return clean if len(clean) <= limit else clean[: limit - 1] + "…"


def _run_header(run: dict[str, Any], timeline: dict[str, Any], run_id: str) -> None:
    title = timeline.get("title", run_id)
    status_label = {"completed": "已完成", "running": "处理中", "failed": "没成功"}.get(str(run.get("status", "")), str(run.get("status", "")))
    duration = float(timeline.get("duration", 0) or 0)
    duration_badge = f'<span class="badge">{int(duration // 60)} 分钟</span>' if duration > 0 else ""
    st.markdown(
        f'<div class="hero-kicker">当前笔记</div>'
        f'<h2 style="margin:.2rem 0 .5rem;">{html.escape(str(title))}</h2>'
        f'<p class="muted" style="margin:0 0 1rem;">'
        f'<span class="badge badge-ok">{html.escape(status_label)}</span>'
        f"{duration_badge}"
        f'<span class="badge">{len(timeline.get("sections", []))} 节</span>'
        f'<span class="badge">{len(timeline.get("approved", []))} 张图</span>'
        f"</p>",
        unsafe_allow_html=True,
    )


def _player_html(run_id: str, base_url: str, start: float) -> str:
    template = (Path(__file__).resolve().parent / "player.html").read_text(encoding="utf-8")
    # Signed, because the media route no longer accepts any caller who guesses
    # a run id. The UI holds the token, so it can compute the signature.
    media_url = api_mod.media_url(settings(), run_id, base=base_url)
    return (
        template.replace("__API__", json.dumps(base_url))
        .replace("__TOKEN__", json.dumps(api_mod.load_api_token(settings())))
        .replace("__RUN_ID__", json.dumps(run_id))
        .replace("__START__", json.dumps(float(start)))
        .replace("__MEDIA__", json.dumps(media_url))
    )


def _render_video(timeline: dict[str, Any], run_id: str, t: float) -> None:
    video_path = Path(timeline.get("video_path", ""))
    if timeline.get("video_path") and video_path.exists():
        base_url = api_mod.ensure_server(settings(), service())
        if base_url:
            components.html(_player_html(run_id, base_url, float(t)), height=360, scrolling=False)
            st.caption("播放器会把真实 currentTime 写回本地桥接；悬浮窗按这个时间工作。")
            return
        # The bridge is an enhancement, not a prerequisite for watching. Say so
        # instead of pretending the playhead is live.
        try:
            st.video(str(video_path), start_time=int(t), format="video/mp4")
        except Exception:
            st.video(str(video_path), start_time=int(t))
        st.caption("播放头桥接未启动：当前只能按章节/秒数定位，悬浮窗不知道你实际播放到哪。")
    elif timeline.get("bvid"):
        bvid = str(timeline["bvid"])
        components.html(
            f'<iframe src="https://player.bilibili.com/player.html?bvid={bvid}&t={int(t)}&autoplay=0" '
            'width="100%" height="300" frameborder="0" allowfullscreen></iframe>',
            height=315,
        )
        st.caption("B 站外链播放器不提供跨域 currentTime；这次运行没有本地视频文件，因此没有实时播放头。")
    else:
        st.info("当前运行没有可嵌入的视频文件。")


def _render_side(work_dir: Path, timeline: dict[str, Any], run_id: str, t: float) -> None:
    with st.container(border=True, key="player"):
        st.markdown("#### 视频")
        _render_video(timeline, run_id, t)
        st.caption(f"页面定位：{format_timestamp(t)} · 播放器内显示实时时间")
        # A Streamlit button reruns this script before its handler. Read the
        # playhead here, not the stale query param, so "这段没懂" answers the second
        # the learner is actually looking at.
        live = desktop.read_ui_t(settings(), run_id)
        help_t = float(live.get("t", t)) if str(live.get("source")) == "player" else float(t)
        if st.button("这段没懂 · 让助教看这一段", key=f"seg_open_{run_id}", type="primary", use_container_width=True):
            st.session_state[f"seg_help_open_{run_id}"] = True
            st.session_state[f"seg_help_t_{run_id}"] = float(help_t)
            st.session_state.pop(f"seg_last_{run_id}", None)
            desktop.write_ui_t(settings(), run_id, float(help_t), source="ui")
        st.caption("先点章节定位，再按这个按钮：只读当前这一段字幕，不拿整节课糊弄你。")
        duration = float(timeline.get("duration", 0) or 0)
        if duration > 0:
            with st.expander("精确到秒"):
                seek = st.number_input(
                    "跳到第几秒",
                    min_value=0,
                    max_value=max(0, int(duration)),
                    value=min(max(0, int(t)), max(0, int(duration))),
                    step=5,
                    key=f"seek_{run_id}",
                )
                if st.button("跳转", key=f"seek_go_{run_id}", use_container_width=True):
                    jump_to(float(seek))

    sections = timeline.get("sections", [])
    if sections:
        with st.container(border=True, key="chapters"):
            st.markdown("#### 章节")
            current = section_at(timeline, t)
            for section in sections:
                active = current is not None and section.get("id") == current.get("id")
                raw_title = " ".join(str(section.get("title", "")).split())
                label = f"{'▶ ' if active else ''}{format_timestamp(float(section.get('start', 0)))}  {_short_title(raw_title, 22)}"
                jump_col, lost_col = st.columns([3.2, 1.0])
                with jump_col:
                    if st.button(label, key=f"jump_{run_id}_{section.get('id')}", use_container_width=True, help=raw_title or None):
                        jump_to(float(section.get("start", 0)))
                with lost_col:
                    if st.button(
                        "没懂",
                        key=f"ch_lost_{run_id}_{section.get('id')}",
                        use_container_width=True,
                        help="让 AI 只读这一节的字幕，用大白话讲一遍",
                    ):
                        _open_segment_help(run_id, float(section.get("start", 0)))
            _render_mastery(run_id, timeline, t)

    approved = timeline.get("approved", [])
    with st.expander(f"通过审核的图 · {len(approved)}", expanded=False):
        if approved:
            for frame in approved[:8]:
                path = Path(frame.get("path", ""))
                if path.exists():
                    st.image(str(path), caption=f"{frame.get('time', '')} · {frame.get('caption_hint', '')}", use_container_width=True)
                    st.caption(f"{frame.get('review_mode', '')} · {frame.get('reason', '')}")
        else:
            st.caption("没有图通过审核。")

    dropped = timeline.get("dropped", [])
    if dropped:
        with st.expander(f"被丢弃的帧 · {len(dropped)}", expanded=False):
            for decision in dropped[:12]:
                rel = decision.get("display_path", "")
                path = work_dir / rel if rel else Path("")
                st.markdown(
                    f"**{format_timestamp(float(decision.get('t', 0)))}** · {decision.get('verdict')} · {decision.get('review_mode')}"
                )
                st.caption(decision.get("reason", ""))
                if rel and path.exists():
                    st.image(str(path), use_container_width=True)
            if len(dropped) > 12:
                st.caption("只显示前 12 张；完整记录见 curation.json。")


def _render_mastery(run_id: str, timeline: dict[str, Any], t: float) -> None:
    """这一节到底懂没懂。It writes to the profile the next section reads."""
    sections = timeline.get("sections", [])
    current = section_at(timeline, t) or sections[0]
    ids = [s.get("id") for s in sections]
    chosen = st.selectbox(
        "这一节",
        options=ids,
        index=ids.index(current.get("id")) if current.get("id") in ids else 0,
        format_func=lambda x: next(
            (f"{format_timestamp(float(s.get('start', 0)))} {_short_title(s.get('title', ''))}" for s in sections if s.get("id") == x), x
        ),
        key=f"mastery_select_{run_id}",
    )
    chosen_section = next((s for s in sections if s.get("id") == chosen), current)
    c1, c2 = st.columns(2)
    with c1:
        if st.button("懂了", key=f"got_{run_id}_{chosen}", use_container_width=True):
            concept = _learn_concept(str(chosen_section.get("title", "")))
            store = ProfileStore(settings())
            try:
                store.add_learned_concept(concept)
            finally:
                store.close()
            with Archive(settings()) as archive:
                archive.upsert_concept(concept, status="learned", delta=0.2)
            st.success(f"已写入 learned_concepts：{concept}。下一节会读它。")
    with c2:
        if st.button("没懂", key=f"lost_{run_id}_{chosen}", use_container_width=True):
            title = str(chosen_section.get("title", ""))
            st.session_state[f"confused_{run_id}"] = True
            st.session_state[f"confused_section_{run_id}"] = title
            with Archive(settings()) as archive:
                archive.upsert_concept(concept_from_title(title), status="confused", delta=-0.2)
            _open_segment_help(run_id, float(chosen_section.get("start", 0)))
    st.caption("点「没懂」会打开上面的分段讲解：AI 只读这一节字幕，用大白话讲，还会给例子；听懂了再点「懂了」记进画像。")


_SEG_QUICK_QUESTIONS: tuple[tuple[str, str], ...] = (
    ("说人话再讲一遍", "太绕了，请用大白话把这一段重新讲一遍，最好配一个生活化的例子。"),
    ("举个例子", "请给一个最小、能照着敲的例子，帮我理解这一段。"),
    ("讲深一点", "这一段背后的原理再往深讲一点：为什么要这样，以及容易踩什么坑。"),
)


def _ask_segment_help(run_id: str, timeline: dict[str, Any], seg_t: float, question: str) -> None:
    if not settings().llm_configured:
        st.error("未配置文本模型，先填 CLASSMATE_LLM_BASE_URL / CLASSMATE_LLM_API_KEY。")
        return
    try:
        with st.spinner("只读这一小段字幕，正在用大白话解释…"):
            result = service().explain_segment(
                run_id,
                seg_t,
                question=question,
                video_title=str(timeline.get("title", "")),
            )
    except Exception as exc:
        st.error(f"这一段没解释成：{type(exc).__name__}: {exc}")
        return
    if result.get("ok"):
        st.session_state[f"seg_last_{run_id}"] = result
    else:
        st.warning(str(result.get("error", "这一段没有可用的字幕。")))


def _render_segment_help(work_dir: Path, timeline: dict[str, Any], run_id: str, t: float) -> None:
    """The patch panel for "this exact part", not the whole section."""
    open_key = f"seg_help_open_{run_id}"
    if not st.session_state.get(open_key):
        return
    seg_t = float(st.session_state.get(f"seg_help_t_{run_id}", t))
    window = segment_help.segment_window(work_dir, seg_t)
    with st.container(border=True, key="segment"):
        head, close_col = st.columns([4.6, 1.0], vertical_alignment="center")
        with head:
            st.markdown("#### 这一段没懂？让 AI 用大白话讲")
        with close_col:
            if st.button("收起", key=f"seg_close_{run_id}", use_container_width=True):
                st.session_state.pop(open_key, None)
                st.session_state.pop(f"seg_last_{run_id}", None)
                st.rerun()
        if not window.get("ok"):
            st.warning(window.get("error", "定位不到这一段。"))
            return

        start_label = format_timestamp(float(window["start"]))
        end_label = format_timestamp(float(window["end"]))
        st.caption(f"停在第 {format_timestamp(seg_t)} · AI 只读 {start_label}–{end_label} 的字幕，不会拿整节课糊弄你。")
        with st.expander("这一段字幕（模型只会看到这些）"):
            st.code(window.get("text", ""), language="text")

        quick_cols = st.columns(len(_SEG_QUICK_QUESTIONS))
        quick_question = ""
        for col, (label, preset) in zip(quick_cols, _SEG_QUICK_QUESTIONS):
            with col:
                if st.button(label, key=f"seg_quick_{run_id}_{label}", use_container_width=True):
                    quick_question = preset
        typed = st.text_input(
            "或者自己写一句哪里没懂（可不填）",
            key=f"seg_q_{run_id}",
            placeholder="例：为什么这里要取地址？",
        )
        ask = st.button("问 AI（只读这一段字幕）", type="primary", use_container_width=True, key=f"seg_explain_{run_id}")
        if quick_question or ask:
            _ask_segment_help(run_id, timeline, seg_t, quick_question or typed.strip())

        result = st.session_state.get(f"seg_last_{run_id}")
        if result and result.get("ok"):
            seg = result.get("segment", {})
            st.success(f"讲完了 · {seg.get('start', '')}–{seg.get('end', '')} · 已写进这篇笔记的「我卡住的地方」")
            st.markdown(str(result.get("answer", "")))
            st.caption("下次翻这篇笔记还能看到这段话；下载 Word 会一起带上。还想追问就直接再点上面的按钮。")


def _render_feedback(run_id: str, sections: list[dict[str, Any]]) -> None:
    """Free text in, durable preference out — without spending a single token.

    The rule is stored in the student's own words. Letting a model paraphrase it
    would make a broken key silently rewrite what they asked for, which is exactly
    the failure this panel exists to prevent.
    """
    ids = [str(s.get("id") or "") for s in sections]
    with st.container(border=True, key="feedback"):
        st.markdown("#### 对笔记提意见（不是交代码练习）")
        st.caption("交代码练习在笔记下方的「动手练习」。这里写的是“这条笔记本身哪里不对、想改成什么样”，下次重新生成会按你说的改。")
        with st.form(key=f"fb_{run_id}", clear_on_submit=True):
            c1, c2 = st.columns([1, 2])
            with c1:
                dimension = st.selectbox(
                    "改哪一块", list(DIMENSION_LABELS), format_func=DIMENSION_LABELS.get, key=f"fb_dim_{run_id}"
                )
            with c2:
                section_key = st.selectbox(
                    "具体哪一节（可不选）",
                    ["", *ids],
                    format_func=lambda x: "整篇都算"
                    if not x
                    else next(
                        (f"{format_timestamp(float(s.get('start', 0)))} {s.get('title', '')}" for s in sections if str(s.get("id")) == x),
                        x,
                    ),
                    key=f"fb_sec_{run_id}",
                )
            comment = st.text_area(
                "你想要的改法",
                placeholder="例：别先讲概念，先给一段能跑的例子，再回头解释为什么。",
                height=90,
                key=f"fb_txt_{run_id}",
            )
            pin = st.checkbox("定成长期规则（以后每节课都按这个来）", value=False, key=f"fb_pin_{run_id}")
            submitted = st.form_submit_button("保存意见（下次生成生效）", use_container_width=True)
        if not submitted:
            return
        text = comment.strip()
        if not text:
            st.warning("写一句再记。空话会把档案喂脏。")
            return
        with Archive(settings()) as archive:
            if not archive.available():
                st.error("档案库打不开，这条没写进去。")
                return
            fid = archive.add_feedback(run_id=run_id, section_key=section_key, comment=text, dimension=dimension)
            if pin and fid:
                archive.add_rule(text, dimension=dimension, scope="global", strength=0.7, evidence_ids=[fid], status="active")
        st.success("记下了：下一次生成会读到它。" + ("已同时设为长期规则。" if pin else "想让以后每节都遵守，勾上“定成长期规则”。"))


def _render_quality(work_dir: Path) -> None:
    report = read_json(work_dir / "report.json", {})
    with st.expander("自动质检详情 / 不伪造指标", expanded=False):
        st.markdown(f"**Critic 通过：** {report.get('critic', {}).get('pass', 0)}/{report.get('critic', {}).get('sections', 0)} 节")
        curation = report.get("curation", {})
        st.markdown(f"**审图 keep / drop / unreviewed：** {curation.get('keep', 0)} / {curation.get('drop', 0)} / {curation.get('unreviewed', 0)}")
        retry_rate = curation.get("retry_success_rate")
        st.markdown(f"**retry 成功率：** {retry_rate if retry_rate is not None else '暂无'}")
        pending = report.get("manual_metrics_pending", {})
        if pending:
            st.warning("配图有用率、误杀率、用户测试仍需人工测量，程序没有替你填数字。")
            st.json(pending)
        st.json({"critic": report.get("critic", {}), "warnings": report.get("warnings", [])})


def _note_stem(timeline: dict[str, Any], run_id: str) -> str:
    title = str(timeline.get("title") or "").strip() or run_id
    stem = re.sub(r'[\\/:*?"<>|\r\n]+', " ", title).strip()
    return stem[:60] or run_id


def _render_note_downloads(work_dir: Path, timeline: dict[str, Any], run_id: str, note_path: Path) -> None:
    """Word first (what a person actually opens), Markdown kept as plain text."""
    stem = _note_stem(timeline, run_id)
    docx_path = export_docx_for_note(note_path)
    word_col, md_col = st.columns([1.5, 1.0])
    with word_col:
        if docx_path is not None:
            st.download_button(
                "下载 Word 笔记（.docx）",
                docx_path.read_bytes(),
                file_name=f"{stem}.docx",
                mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                use_container_width=True,
                key=f"note_docx_{run_id}",
            )
        else:
            st.caption("Word 导出失败，可先用右侧的纯文本版。")
    with md_col:
        st.download_button(
            "Markdown 纯文本",
            note_path.read_text(encoding="utf-8"),
            file_name=f"{stem}.md",
            mime="text/markdown",
            use_container_width=True,
            key=f"note_md_{run_id}",
        )


def _render_note_reader(work_dir: Path, run_id: str, note_path: Path) -> None:
    """Read a long note one section at a time instead of scrolling 300+ lines."""
    text = note_path.read_text(encoding="utf-8")
    parts = split_note_sections(text)
    sections = parts["sections"] if isinstance(parts["sections"], list) else []
    if len(sections) < 2:
        st.markdown(render_note(note_path, run_id), unsafe_allow_html=True)
        return
    mode = st.radio(
        "怎么读这篇笔记",
        options=("一节一节看（推荐）", "整篇往下滑"),
        horizontal=True,
        key=f"note_mode_{run_id}",
        label_visibility="collapsed",
    )
    if mode == "整篇往下滑":
        st.markdown(render_note(note_path, run_id), unsafe_allow_html=True)
        return

    preamble = str(parts["preamble"] or "").strip()
    if preamble:
        st.markdown(render_markdown(preamble, base_dir=work_dir, run_id=run_id), unsafe_allow_html=True)

    titles = [str(section["title"]) for section in sections]
    sec_key = f"note_sec_{run_id}"
    if sec_key not in st.session_state or st.session_state[sec_key] not in titles:
        st.session_state[sec_key] = titles[0]

    def step(delta: int) -> None:
        current = st.session_state.get(sec_key, titles[0])
        index = titles.index(current) if current in titles else 0
        st.session_state[sec_key] = titles[(index + delta) % len(titles)]

    prev_col, select_col, next_col = st.columns([1, 4, 1], vertical_alignment="bottom")
    with prev_col:
        st.button("← 上一节", key=f"note_prev_{run_id}", on_click=step, args=(-1,), use_container_width=True)
    with select_col:
        chosen = st.selectbox(
            "选一节看",
            options=titles,
            format_func=lambda title: f"{titles.index(title) + 1}/{len(titles)} · {title}",
            key=sec_key,
        )
    with next_col:
        st.button("下一节 →", key=f"note_next_{run_id}", on_click=step, args=(1,), use_container_width=True)

    index = titles.index(chosen) if chosen in titles else 0
    st.caption(f"第 {index + 1} / {len(titles)} 节 · 文中 [mm:ss] 时间戳仍可点回视频对应的位置。")
    st.markdown(
        render_markdown(str(sections[index]["markdown"]), base_dir=work_dir, run_id=run_id),
        unsafe_allow_html=True,
    )


def _render_note(work_dir: Path, timeline: dict[str, Any], run_id: str, t: float) -> None:
    _render_segment_help(work_dir, timeline, run_id, t)
    note_path = work_dir / "note.md"
    if not note_path.exists():
        st.error("这次运行还没有生成 note.md。请查看 run.json / report.json。")
        return
    with st.container(border=True, key="note"):
        st.markdown("### 笔记")
        _render_note_downloads(work_dir, timeline, run_id, note_path)
        _render_note_reader(work_dir, run_id, note_path)
    practice.render_card(run_id, note_path)
    _render_feedback(run_id, timeline.get("sections", []))
    _render_quality(work_dir)


def _learn_concept(title: str) -> str:
    """Normalize a section title into a real concept label before saving it.

    Saving the raw heading ("05:30 什么是 map") makes later prompts quote a sentence
    as if it were a concept. One small model call fixes it; failure falls back.
    """
    if not settings().llm_configured:
        return concept_from_title(title)
    client = OpenAICompatibleClient(settings())
    try:
        return normalize_concept(
            title,
            lambda messages: client.chat(
                messages,
                model=settings().text_model,
                max_tokens=32,
                temperature=0.0,
                timeout=20,
                retries=0,
            ),
        )
    finally:
        client.close()


def render_chat(work_dir: Path, timeline: dict[str, Any], run_id: str, t: float) -> None:
    with st.container(border=True, key="tutor"):
        head, close = st.columns([3, 1])
        with head:
            st.markdown("#### 助教")
        with close:
            if st.button("收起", key=f"chat_close_{run_id}", use_container_width=True):
                st.session_state["show_chat"] = False
                st.rerun()
        current = section_at(timeline, t)
        if current:
            st.caption(f"当前节：{format_timestamp(float(current.get('start', 0)))} {current.get('title', '')}")
        key = f"chat_{run_id}"
        if key not in st.session_state:
            st.session_state[key] = []
        for message in st.session_state[key]:
            with st.chat_message(message["role"]):
                if message["role"] == "assistant":
                    st.markdown(chat_link(message["content"], run_id), unsafe_allow_html=True)
                else:
                    st.markdown(message["content"])
        if not settings().llm_configured:
            st.warning("未配置文本模型，助教不可用。先设置 CLASSMATE_LLM_BASE_URL / CLASSMATE_LLM_API_KEY。")
            return
        prompt = st.text_input(
            "就这一节追问…",
            key=f"chat_input_{run_id}",
            placeholder="例如：为什么 b := a 不影响 a？",
            label_visibility="collapsed",
        )
        send = st.button("发送", key=f"chat_send_{run_id}", use_container_width=True)
        if not send or not prompt.strip():
            return
        st.session_state[key].append({"role": "user", "content": prompt.strip()})
        with st.chat_message("user"):
            st.markdown(prompt)
        section_json = read_json(work_dir / "sections.json", [])
        section_cues: list[str] = []
        if current:
            for section in section_json:
                if section.get("id") == current.get("id"):
                    section_cues = [c.get("text", "") for c in section.get("cues", [])]
                    break
        transcript = "\n".join(section_cues)
        note_excerpt = ""
        note_path = work_dir / "note.md"
        if note_path.exists():
            note_excerpt = truncate_text(note_path.read_text(encoding="utf-8"), 7000)
        store = ProfileStore(settings())
        try:
            learner = store.get()
        finally:
            store.close()
        user_prompt = f"""学生画像：{json.dumps(learner, ensure_ascii=False)}
当前节：{current.get('title', '') if current else ''}（{format_timestamp(float(current.get('start', 0))) if current else ''}–{format_timestamp(float(current.get('end', 0))) if current else ''}）
本节字幕：
{truncate_text(transcript, 6000)}
笔记摘录：
{note_excerpt}
学生问题：{prompt}"""
        client = OpenAICompatibleClient(settings())
        try:
            with st.spinner("查字幕和笔记…"):
                answer = client.chat(
                    [{"role": "system", "content": CHAT_SYSTEM}, {"role": "user", "content": user_prompt}],
                    max_tokens=1200,
                    temperature=0.2,
                    timeout=120,
                    retries=1,
                )
        except LLMError as exc:
            answer = f"助教暂时不可用：{exc}"
        finally:
            client.close()
        st.session_state[key].append({"role": "assistant", "content": answer})
        with st.chat_message("assistant"):
            st.markdown(chat_link(answer, run_id), unsafe_allow_html=True)
        if st.session_state.get(f"confused_{run_id}") and len(st.session_state[key]) >= 4:
            _extract_profile_from_chat(run_id, current, st.session_state[key])


def _extract_profile_from_chat(run_id: str, current: dict[str, Any] | None, messages: list[dict[str, str]]) -> None:
    marker = f"profile_extracted_at_{run_id}"
    if st.session_state.get(marker) == len(messages):
        return
    if not settings().llm_configured:
        return
    convo = "\n".join(f"{m['role']}: {m['content']}" for m in messages[-8:])
    client = OpenAICompatibleClient(settings())
    try:
        data = client.json_chat(
            [{"role": "system", "content": PROFILE_EXTRACT_SYSTEM}, {"role": "user", "content": convo}],
            max_tokens=900,
            temperature=0.0,
            timeout=90,
            retries=0,
        )
    except Exception as exc:
        st.caption(f"画像提取暂未完成：{type(exc).__name__}: {exc}")
        return
    finally:
        client.close()
    store = ProfileStore(settings())
    try:
        profile = store.get()
        concepts = list(profile.get("confused_concepts", [])) if isinstance(profile.get("confused_concepts"), list) else []
        for concept in data.get("confused_concepts", []) or []:
            concept = str(concept).strip()
            if concept and concept not in concepts:
                concepts.append(concept)
        if concepts:
            profile["confused_concepts"] = concepts
        if data.get("resolved") and current and current.get("title"):
            learned = list(profile.get("learned_concepts", []))
            concept = concept_from_title(str(current.get("title")))
            if concept and concept not in learned:
                learned.append(concept)
            profile["learned_concepts"] = learned
        store.save(profile)
        for pitfall in data.get("new_pitfalls", []) or []:
            if isinstance(pitfall, dict) and pitfall.get("error"):
                store.add_pitfall(str(pitfall["error"]), str(pitfall.get("cause", "")))
    finally:
        store.close()
    st.session_state[marker] = len(messages)
    st.toast("画像已按对话更新", icon="✓")


def render() -> None:
    run_id = active_run_id()
    if not run_id:
        hero()
        return
    run = find_run(run_id)
    if not run:
        # A job writes its work dir a moment after start; do not bounce the user back
        # to the empty page while the subprocess is still booting.
        if service().get_status(run_id).get("job"):
            _render_waiting(run_id, settings().data_dir / "videos" / run_id)
            return
        st.error("找不到这次运行，请从顶部重新选择。")
        hero()
        return
    work_dir = Path(run["work_dir"])
    timeline = read_json(work_dir / "timeline.json", {})
    if run.get("status") == "failed":
        _render_failed(run, work_dir, run_id)
        return
    if not timeline:
        _render_waiting(run_id, work_dir)
        return

    t = _playhead(timeline)
    _run_header(run, timeline, run_id)
    show_chat = bool(st.session_state.get("show_chat"))
    ratios = [3.3, 6.3, 2.8] if show_chat else [3.3, 8.7]
    columns = st.columns(ratios, gap="large")
    with columns[0]:
        _render_side(work_dir, timeline, run_id, t)
    with columns[1]:
        _render_note(work_dir, timeline, run_id, t)
    if show_chat:
        with columns[2]:
            render_chat(work_dir, timeline, run_id, t)
