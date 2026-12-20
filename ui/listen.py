"""听课：左边视频和目录，中间笔记，需要时右边就是陪上课的课伴。

一节课的笔记按 ``##`` 内容块读：点左边目录切一块，不再让人从上滑到底，也不再
用“一节一节 / 整篇”两个模式来回切。练习就长在包含它的那块笔记里，不重复。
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
from classmate import desktop_runs, pet_prefs, runner
from classmate.archive import Archive
from classmate.docx_export import export_docx_for_note
from classmate.exercises import extract_exercises
from classmate.note_text import split_note_sections
from classmate.rendering import render_markdown, render_note
from classmate.utils import format_timestamp, read_json

from . import assistant, practice
from .context import active_run_id, find_run, service, settings
from .panels import DIMENSION_LABELS


def hero() -> None:
    st.markdown(
        """<div class="hero">
        <div class="hero-kicker">ClassMate · 陪你一起上课</div>
        <h1>把一节课写成你的笔记，<br/>哪里没懂，当场问课伴。</h1>
        <p>左边放视频，中间按内容块读笔记；看到不懂的地方点「这一段没懂」，课伴会自己看当前字幕和笔记，用大白话讲给你听，也可以直接对着话筒说。</p>
        </div>""",
        unsafe_allow_html=True,
    )
    st.write("")
    c1, c2, c3 = st.columns(3)
    with c1:
        st.markdown("#### 1 · 加一节课")
        st.caption("点右上角「＋ 新视频」，粘链接或选本地视频，等笔记生成。")
    with c2:
        st.markdown("#### 2 · 边看边问")
        st.caption("点左边目录看笔记；没听懂就点「这一段没懂」，课伴只看你正看到的那一小段。")
    with c3:
        st.markdown("#### 3 · 动手做练习")
        st.caption("练习就在对应的笔记块里；提交后真实运行，先看输出和报错，再听大白话解释。")


def _playhead(timeline: dict[str, Any]) -> float:
    try:
        t = float(st.query_params.get("t", 0) or 0)
    except (TypeError, ValueError):
        t = 0.0
    duration = float(timeline.get("duration", 0) or 0)
    if duration > 0:
        t = min(max(0.0, t), max(0.0, duration - 0.5))
    return t


def _live_playhead(run_id: str, timeline: dict[str, Any], t: float) -> float:
    """The player writes its real currentTime to the local bridge; prefer it."""
    try:
        live = desktop_runs.read_ui_t(settings(), run_id)
    except Exception:
        live = {}
    if str(live.get("source")) == "player":
        try:
            value = float(live.get("t", t))
        except (TypeError, ValueError):
            value = t
    else:
        value = t
    duration = float(timeline.get("duration", 0) or 0)
    if duration > 0:
        value = min(max(0.0, value), max(0.0, duration - 0.5))
    return value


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


def _clean_heading(text: str) -> str:
    return " ".join(re.sub(r"[`*]+", "", str(text or "")).split())


def _short_title(text: str, limit: int = 18) -> str:
    clean = _clean_heading(text)
    return clean if len(clean) <= limit else clean[: limit - 1] + "…"


def _run_header(run: dict[str, Any], timeline: dict[str, Any], run_id: str) -> None:
    title = timeline.get("title", run_id)
    status_label = {"completed": "已完成", "running": "处理中", "failed": "没成功"}.get(
        str(run.get("status", "")), str(run.get("status", ""))
    )
    duration = float(timeline.get("duration", 0) or 0)
    duration_badge = f'<span class="badge">{int(duration // 60)} 分钟</span>' if duration > 0 else ""
    st.markdown(
        f'<div class="run-head">'
        f'<div class="run-head-main"><div class="hero-kicker">正在上课</div>'
        f'<h2>{html.escape(str(title))}</h2></div>'
        f'<div class="run-head-badges"><span class="badge badge-ok">{html.escape(status_label)}</span>{duration_badge}</div>'
        f"</div>",
        unsafe_allow_html=True,
    )


def _player_html(run_id: str, base_url: str, start: float) -> str:
    template = (Path(__file__).resolve().parent / "player.html").read_text(encoding="utf-8")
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
            components.html(_player_html(run_id, base_url, float(t)), height=196, scrolling=False)
            return
        try:
            st.video(str(video_path), start_time=int(t), format="video/mp4")
        except Exception:
            st.video(str(video_path), start_time=int(t))
        st.caption("播放器已加载（实时进度同步暂不可用）。")
    elif timeline.get("bvid"):
        bvid = str(timeline["bvid"])
        components.html(
            f'<iframe src="https://player.bilibili.com/player.html?bvid={bvid}&t={int(t)}&autoplay=0" '
            'width="100%" height="220" frameborder="0" allowfullscreen></iframe>',
            height=232,
        )
        st.caption("B 站外链播放器不同步实时进度，课伴会以页面定位的时间为准。")
    else:
        st.info("当前运行没有可嵌入的视频文件。")


def _select_block(run_id: str, index: int) -> None:
    st.session_state[f"note_block_{run_id}"] = int(index)


def _scroll_to_top(key: str) -> None:
    """Bring the reading pane back to the top when the page opens or the block changes.

    Streamlit keeps the previous scroll offset across reruns, so switching a block
    used to land at the bottom of the new block. The parent page remembers the
    last key: same block = no jump (typing in the tutor must not yank the page);
    new block or fresh tab = jump to the top.
    """
    components.html(
        f"""<script>
        (function () {{
          const win = window.parent;
          const doc = win.document;
          const key = {json.dumps(key)};
          if (win.__classmateScrollKey === key) return;
          win.__classmateScrollKey = key;
          const main = doc.getElementById("stMain") || doc.querySelector('[data-testid="stMain"]');
          try {{ if (main) main.scrollTo({{ top: 0, behavior: "instant" }}); }} catch (e) {{ if (main) main.scrollTop = 0; }}
          try {{ win.scrollTo(0, 0); }} catch (e) {{}}
        }})();
        </script>""",
        height=0,
    )


def _open_assistant_only(run_id: str) -> None:
    st.session_state[f"assistant_open_{run_id}"] = True


def _note_state(note_path: Path, run_id: str) -> dict[str, Any]:
    """Parse the note once so both the note column and the tutor share one view."""
    if not note_path.exists():
        return {"ok": False, "sections": [], "preamble": "", "index": 0, "selected": "", "text": ""}
    text = note_path.read_text(encoding="utf-8")
    parts = split_note_sections(text)
    sections = parts["sections"] if isinstance(parts["sections"], list) else []
    index = 0
    if sections:
        key = f"note_block_{run_id}"
        raw = st.session_state.get(key, 0)
        try:
            index = min(max(0, int(raw)), len(sections) - 1)
        except (TypeError, ValueError):
            index = 0
        st.session_state[key] = index
    selected = str(sections[index]["markdown"]) if sections else text
    return {
        "ok": True,
        "sections": sections,
        "preamble": str(parts.get("preamble") or "").strip(),
        "index": index,
        "selected": selected,
        "text": text,
    }


def _render_studio(run_id: str, timeline: dict[str, Any], t: float, playhead: float, sections: list[dict[str, Any]], current_index: int) -> None:
    with st.container(border=True, key="studio"):
        _render_video(timeline, run_id, t)
        st.button(
            "这一段没懂 · 问课伴",
            key=f"ask_here_{run_id}",
            type="primary",
            use_container_width=True,
            help="不用自己选时间：课伴自动读你当前播放位置附近的字幕和当前这块笔记。",
            on_click=assistant.request,
            args=(run_id, assistant.DEFAULT_ASK, playhead),
        )
        dnd_now = pet_prefs.dnd_enabled(settings())
        voice_hint = "🤫 勿扰中 · 仅可打字问" if dnd_now else "可打字或语音问"
        st.caption(f"当前 {format_timestamp(playhead)} · {voice_hint}")
        if not assistant.is_open(run_id):
            st.button(
                "只打开课伴（自己打字）" if dnd_now else "只打开课伴（自己打字 / 语音）",
                key=f"open_tutor_{run_id}",
                use_container_width=True,
                on_click=_open_assistant_only,
                args=(run_id,),
            )

    if sections:
        with st.container(border=True, key="toc"):
            st.markdown("#### 笔记目录")
            st.caption("点一块看一块，不用一路往下滑")
            for idx, section in enumerate(sections):
                active = idx == current_index
                label = f"{idx + 1:02d}  {_short_title(str(section['title']), 20)}"
                st.button(
                    label,
                    key=f"toc_{run_id}_{idx}",
                    type="primary" if active else "secondary",
                    use_container_width=True,
                    help=_clean_heading(str(section["title"])),
                    on_click=_select_block,
                    args=(run_id, idx),
                )


def _note_stem(timeline: dict[str, Any], run_id: str) -> str:
    title = str(timeline.get("title") or "").strip() or run_id
    stem = re.sub(r'[\\/:*?"<>|\r\n]+', " ", title).strip()
    return stem[:60] or run_id


def _render_downloads(timeline: dict[str, Any], run_id: str, note_path: Path) -> None:
    stem = _note_stem(timeline, run_id)
    with st.popover("下载笔记", use_container_width=True):
        st.caption("给人看选 Word；纯文本给其它工具用。")
        docx_path = export_docx_for_note(note_path)
        if docx_path is not None:
            st.download_button(
                "下载 Word 文档（.docx）",
                docx_path.read_bytes(),
                file_name=f"{stem}.docx",
                mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                use_container_width=True,
                key=f"note_docx_{run_id}",
            )
        else:
            st.caption("Word 导出失败，可先用下面的纯文本版。")
        st.download_button(
            "下载 Markdown 纯文本（.md）",
            note_path.read_text(encoding="utf-8"),
            file_name=f"{stem}.md",
            mime="text/markdown",
            use_container_width=True,
            key=f"note_md_{run_id}",
        )


def _render_feedback(run_id: str, sections: list[dict[str, Any]]) -> None:
    """Free text in, durable preference out — without spending a single token."""
    ids = [str(s.get("id") or "") for s in sections]
    with st.expander("对这篇笔记提意见（下次生成生效）", expanded=False):
        st.caption("这里写的是“笔记本身哪里不对、想改成什么样”；交代码练习在上面练习块里。")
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
    with st.expander("自动质检详情（给想核对的人看）", expanded=False):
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


def _strip_leading_h1(text: str) -> str:
    lines = (text or "").split("\n")
    if lines and lines[0].lstrip().startswith("# "):
        lines = lines[1:]
    return "\n".join(lines).strip()


def _render_note_panel(work_dir: Path, timeline: dict[str, Any], run_id: str, note_path: Path, state: dict[str, Any]) -> None:
    if not state["ok"]:
        st.error("这次运行还没有生成 note.md。请查看 run.json / report.json。")
        return
    sections: list[dict[str, Any]] = state["sections"]
    index = int(state["index"])
    with st.container(border=True, key="note"):
        head, dl = st.columns([4.6, 1.4], vertical_alignment="center")
        with head:
            st.markdown('<div class="note-title">笔记</div>', unsafe_allow_html=True)
            if sections:
                st.caption(f"第 {index + 1} / {len(sections)} 块 · 点左边目录换一块")
        with dl:
            _render_downloads(timeline, run_id, note_path)

        preamble = _strip_leading_h1(str(state["preamble"]))
        if preamble:
            with st.expander("这一篇在讲什么", expanded=False):
                st.markdown(render_markdown(preamble, base_dir=work_dir, run_id=run_id), unsafe_allow_html=True)

        if not sections:
            st.markdown(render_note(note_path, run_id), unsafe_allow_html=True)
            exercises = extract_exercises(str(state["text"]))
            if exercises:
                practice.render_inline(run_id, exercises, scope="whole")
            return

        section = sections[index]
        st.markdown(render_markdown(str(section["markdown"]), base_dir=work_dir, run_id=run_id), unsafe_allow_html=True)
        exercises = extract_exercises(str(section["markdown"]))
        if exercises:
            practice.render_inline(run_id, exercises, scope=f"block{index}")

        if len(sections) > 1:
            prev_col, mid_col, next_col = st.columns([1, 2, 1], vertical_alignment="center")
            with prev_col:
                st.button(
                    "← 上一块",
                    key=f"block_prev_{run_id}",
                    use_container_width=True,
                    disabled=index == 0,
                    on_click=_select_block,
                    args=(run_id, index - 1),
                )
            with mid_col:
                st.markdown(
                    f'<div class="block-indicator">第 {index + 1} / {len(sections)} 块</div>',
                    unsafe_allow_html=True,
                )
            with next_col:
                st.button(
                    "下一块 →",
                    key=f"block_next_{run_id}",
                    use_container_width=True,
                    disabled=index >= len(sections) - 1,
                    on_click=_select_block,
                    args=(run_id, index + 1),
                )

    _render_feedback(run_id, timeline.get("sections", []))
    _render_quality(work_dir)


def render() -> None:
    run_id = active_run_id()
    if not run_id:
        hero()
        return
    run = find_run(run_id)
    if not run:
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
    playhead = _live_playhead(run_id, timeline, t)
    note_path = work_dir / "note.md"
    state = _note_state(note_path, run_id)
    _scroll_to_top(f"{run_id}:{state['index']}")
    _run_header(run, timeline, run_id)

    show_assistant = assistant.is_open(run_id) or assistant.has_pending(run_id)
    ratios = [3.15, 5.15, 3.7] if show_assistant else [3.15, 8.85]
    columns = st.columns(ratios, gap="large")
    with columns[0]:
        _render_studio(run_id, timeline, t, playhead, state["sections"], int(state["index"]))
    with columns[1]:
        _render_note_panel(work_dir, timeline, run_id, note_path, state)
    if show_assistant:
        with columns[2]:
            assistant.render_panel(run_id, work_dir, timeline, playhead, str(state["selected"]))