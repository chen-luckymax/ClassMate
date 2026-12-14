from __future__ import annotations

import html
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

import streamlit as st
import streamlit.components.v1 as components

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from classmate.archive import Archive
from classmate.config import Settings
from classmate.exercises import extract_exercises
from classmate.llm import LLMError, OpenAICompatibleClient
from classmate.profile import ProfileStore, concept_from_title, normalize_concept
from classmate.prompts import CHAT_SYSTEM, PROFILE_EXTRACT_SYSTEM
from classmate.rendering import render_note
from classmate import api as api_mod
from classmate import live as live_mod
from classmate import desktop, maintenance, runner, segment_help
from classmate.service import ServiceError, TaskService
from classmate.utils import chat_link, format_timestamp, read_json, truncate_text


st.set_page_config(page_title="ClassMate 课伴", page_icon="◐", layout="wide", initial_sidebar_state="expanded")

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Noto+Serif+SC:wght@500;700;900&family=Noto+Sans+SC:wght@400;500;700&display=swap');
:root { --ink:#18201e; --muted:#6d7771; --paper:#f6f2e9; --card:#fffdf7; --line:#ded7c8; --accent:#c74b2d; --teal:#116b63; }
.stApp { background: radial-gradient(circle at 15% 0%, #fffaf0 0, #f6f2e9 45%, #eee9dd 100%); color:var(--ink); }
html, body, [class*="css"] { font-family:'Noto Sans SC', sans-serif; }
h1,h2,h3 { font-family:'Noto Serif SC', serif; letter-spacing:-.02em; }
.hero { padding: 2.4rem 2.6rem; border:1px solid var(--line); background:linear-gradient(135deg,rgba(255,253,247,.94),rgba(246,242,233,.86)); border-radius:24px; box-shadow:0 20px 60px rgba(64,50,30,.08); }
.hero-kicker { color:var(--accent); font-weight:700; letter-spacing:.16em; font-size:.78rem; text-transform:uppercase; }
.hero h1 { font-size:3.2rem; line-height:1.08; margin:.6rem 0 .8rem; }
.hero p { color:var(--muted); font-size:1.05rem; max-width:62ch; line-height:1.8; }
.badge { display:inline-block; padding:.22rem .62rem; border-radius:999px; font-size:.74rem; font-weight:700; margin-right:.35rem; border:1px solid var(--line); background:var(--card); }
.badge-ok { color:var(--teal); border-color:#b8d7cf; background:#edf8f3; }
.badge-warn { color:#9a5b16; border-color:#ead0a4; background:#fff7e8; }
.badge-bad { color:#9b2c1d; border-color:#e8b6ab; background:#fff0ec; }
.note { background:var(--card); padding:2.2rem 2.4rem; border:1px solid var(--line); border-radius:20px; box-shadow:0 18px 50px rgba(64,50,30,.06); }
.note img { max-width:100%; border-radius:12px; border:1px solid var(--line); margin:.4rem 0 .2rem; }
.note a.ts { color:var(--accent); font-weight:700; text-decoration:none; border-bottom:1px dashed var(--accent); }
.note a.ts:hover { background:#fff0e8; }
.note blockquote { border-left:3px solid var(--accent); color:var(--muted); background:#fff8ef; padding:.7rem 1rem; border-radius:0 10px 10px 0; }
.note pre { background:#17211f; color:#edf5ef; border-radius:12px; padding:1rem; overflow:auto; }
.note code { font-family:ui-monospace, SFMono-Regular, Consolas, monospace; }
.frame-card { border:1px solid var(--line); border-radius:12px; padding:.45rem; background:var(--card); }
.metric { border-left:3px solid var(--accent); padding:.2rem .8rem; margin:.35rem 0; }
.muted { color:var(--muted); }
.chat-hint { color:var(--muted); font-size:.86rem; line-height:1.6; }
[data-testid="stSidebar"] { background:#efe9dc; border-right:1px solid var(--line); }
[data-testid="stChatMessage"] { background:var(--card); border:1px solid var(--line); border-radius:14px; }
.stButton > button { border-radius:999px; border:1px solid var(--line); background:var(--card); color:var(--ink); }
.stButton > button:hover { border-color:var(--accent); color:var(--accent); }
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)


def earlier_run(run_id: str) -> dict[str, Any] | None:
    for run in SERVICE.list_runs():
        if run["run_id"] == run_id:
            return run
    return None


SETTINGS = Settings.from_env()
SERVICE = TaskService(SETTINGS)
if "run_id" not in st.session_state:
    st.session_state["run_id"] = ""


@st.cache_data(ttl=5, show_spinner=False)
def profile_health(url: str) -> bool:
    store = ProfileStore(SETTINGS)
    try:
        return store.health()
    finally:
        store.close()


def badge(label: str, ok: bool, detail: str = "") -> str:
    cls = "badge-ok" if ok else "badge-warn"
    return f'<span class="badge {cls}" title="{html.escape(detail)}">{html.escape(label)}</span>'


DIMENSION_LABELS = {
    "layout": "排版 / 结构",
    "tone": "语气 / 口吻",
    "depth": "深浅 / 讲多细",
    "focus": "重点放哪",
    "length": "篇幅",
    "image": "配图",
    "pace": "节奏",
    "other": "其他",
}


def _render_archive_panel() -> None:
    """What the system believes about this learner, with a veto switch.

    A preference the student cannot see or undo is not a preference, it is a guess
    wearing their name. So every rule is listed in the words they typed.
    """
    with Archive(SETTINGS) as archive:
        if not archive.available():
            st.caption("档案库还没建起来，跑一次笔记后就有了。")
            return
        digest = archive.style_digest()
        st.caption(f"累计 {digest['feedback_count']} 条反馈。只有标成“已生效”的规则会进提示词。")
        rules = digest["active"] + digest["pending"]
        if not rules:
            st.caption("还没有规则。在笔记页写一条“哪里不对”，它先当临时意见用；点“定成规则”才长期生效。")
        for rule in rules:
            label = "已生效" if rule["status"] == "active" else "待确认"
            st.markdown(f"**{label}** · {DIMENSION_LABELS.get(rule['dimension'], rule['dimension'])}  \n{html.escape(rule['rule'])}")
            c1, c2 = st.columns(2)
            with c1:
                if rule["status"] == "pending" and st.button("定成规则", key=f"act_{rule['id']}", use_container_width=True):
                    archive.set_rule_status(rule["id"], "active")
                    st.rerun()
            with c2:
                if st.button("不再遵守", key=f"ret_{rule['id']}", use_container_width=True):
                    archive.set_rule_status(rule["id"], "retired")
                    st.rerun()
        if digest["pitfalls_top"]:
            st.markdown("**踩过的坑**")
            for pit in digest["pitfalls_top"]:
                st.caption(f"{pit['error']} · 出现 {pit['hit_count']} 次")
        if digest["concepts_confused"]:
            st.markdown("**没弄懂的**")
            st.caption("、".join(c["name"] for c in digest["concepts_confused"]))


def _render_feedback(run_id: str, sections: list[dict[str, Any]]) -> None:
    """Free text in, durable preference out — without spending a single token.

    The rule is stored in the student's own words. Letting a model paraphrase it
    would make a broken key silently rewrite what they asked for, which is exactly
    the failure this panel exists to prevent.
    """
    st.divider()
    st.markdown("### 这条笔记哪里不对")
    st.caption("不用夸。写清楚哪里别扭、你想改成什么样；下次生成会带着这条走。")
    ids = [str(s.get("id") or "") for s in sections]
    with st.form(key=f"fb_{run_id}", clear_on_submit=True):
        c1, c2 = st.columns([1, 2])
        with c1:
            dimension = st.selectbox("改哪一块", list(DIMENSION_LABELS), format_func=DIMENSION_LABELS.get, key=f"fb_dim_{run_id}")
        with c2:
            section_key = st.selectbox(
                "具体哪一节（可不选）",
                ["", *ids],
                format_func=lambda x: "整篇都算" if not x else next(
                    (f"{format_timestamp(float(s.get('start', 0)))} {s.get('title', '')}" for s in sections if str(s.get('id')) == x), x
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
        submitted = st.form_submit_button("记下", use_container_width=True)
    if not submitted:
        return
    text = comment.strip()
    if not text:
        st.warning("写一句再记。空话会把档案喂脏。")
        return
    with Archive(SETTINGS) as archive:
        if not archive.available():
            st.error("档案库打不开，这条没写进去。")
            return
        fid = archive.add_feedback(run_id=run_id, section_key=section_key, comment=text, dimension=dimension)
        if pin and fid:
            archive.add_rule(text, dimension=dimension, scope="global", strength=0.7, evidence_ids=[fid], status="active")
    st.success("记下了：下一次生成会读到它。" + ("已同时设为长期规则。" if pin else "想让以后每节都遵守，勾上“定成长期规则”。"))


SCENARIO_OPTIONS = {
    "课程笔记": "course",
    "会议纪要": "meeting",
    "培训手册": "training",
}
SCENARIO_HELP = {
    "course": "每种写法一节，最后给易错点和练习。要代码。",
    "meeting": "每个议题一节，最后给待办和风险。不要代码。",
    "training": "每个功能一节，最后给常见问题和上手练习。步骤为主。",
}


def sidebar() -> str:
    """Assemble the sidebar from small blocks; each block owns one concern."""
    with st.sidebar:
        mode, scenario = _sidebar_header()
        _sidebar_desktop_assistant()
        st.divider()
        _sidebar_new_run(scenario)
        _sidebar_quick_run(scenario)
        st.divider()
        _sidebar_history()
        st.divider()
        _sidebar_archive()
        st.divider()
        _sidebar_profile_editor()
        st.divider()
        _sidebar_maintenance()
        st.divider()
        st.caption("关闭浏览器标签不会可靠地杀掉本地进程；请用“退出”脚本或关闭启动窗口。")
        if st.button("刷新"):
            st.rerun()
    return mode


def _sidebar_header() -> tuple[str, str]:
    """Title, mode, output type, capability badges. Returns (mode, scenario key)."""
    st.markdown("## ◐ ClassMate")
    st.caption("课伴 · 视频笔记审核流水线")
    mode = st.radio(
        "模式",
        ["视频笔记", "旁听"],
        key="app_mode",
        horizontal=True,
        help="旁听不贴链接：直接听电脑正在放的声音，按「没懂」出补丁。",
    )
    scenario_label = st.selectbox(
        "产出类型",
        list(SCENARIO_OPTIONS),
        key="note_scenario_label",
        help="决定骨架和校验规则。Scion 这类培训选「培训手册」，不要把会议内容写成课程笔记。",
    )
    st.caption(SCENARIO_HELP[SCENARIO_OPTIONS[scenario_label]])
    st.markdown(
        badge("文本模型", SETTINGS.llm_configured)
        + badge("视觉模型", SETTINGS.vision_configured, SETTINGS.vision_model or "未配置：审图走 OCR/CV，图注只做启发式检查")
        + badge("OCR", SETTINGS.enable_ocr)
        + badge("画像服务", profile_health(SETTINGS.profile_url)),
        unsafe_allow_html=True,
    )
    return mode, SCENARIO_OPTIONS[scenario_label]


def _sidebar_desktop_assistant() -> None:
    with st.expander("桌面助手 · 全局热键"):
        ds = runner.desktop_assistant_status(SETTINGS)
        st.caption("按 Ctrl+Alt+C 呼出悬浮窗；它会读当前窗口标题/链接，自动接上已有笔记。")
        if ds.get("alive"):
            state = ds.get("state") or {}
            fg = state.get("foreground") or {}
            st.success("运行中")
            st.caption(f"热键 {state.get('hotkey', 'ctrl+alt+c')} · 窗口：{str(fg.get('title') or '未识别')[:48]}")
            if state.get("run_id"):
                st.caption(f"已接入：{state.get('run_title') or state['run_id']}")
            else:
                st.caption("还没接上笔记；点悬浮窗里的“为这个视频建笔记”即可。")
            if state.get("hotkey_error"):
                st.warning(str(state["hotkey_error"]))
            if st.button("停止桌面助手", use_container_width=True):
                runner.stop_desktop_assistant(SETTINGS)
                st.rerun()
        else:
            st.caption("如果启动后立刻退出，看 `data/logs/desktop.log`；常见原因是当前 Python 没有 Tkinter。")
            if st.button("启动桌面助手", use_container_width=True, type="primary"):
                try:
                    runner.start_desktop_assistant(SETTINGS, hidden=True)
                except Exception as exc:
                    st.error(f"启动失败：{type(exc).__name__}: {exc}")
                else:
                    st.rerun()


def _sidebar_new_run(scenario: str) -> None:
    st.markdown("### 处理新视频")
    with st.form("new_run", clear_on_submit=False):
        source = st.text_input("本地视频路径或 B 站链接", placeholder=r"D:\course\lesson.mp4 或 https://www.bilibili.com/video/BV...")
        subtitle = st.text_input("字幕文件（可选）", placeholder=r"D:\course\lesson.srt")
        cookies = st.text_input("cookies.txt（可选，B 站需要登录时）", placeholder=r"D:\cookies.txt")
        cookies_from_browser = st.text_input(
            "或直接读浏览器 cookies（填 edge / chrome / firefox）",
            placeholder="edge",
        )
        submitted = st.form_submit_button("开始处理", use_container_width=True, type="primary")
    if submitted:
        if not source.strip():
            st.error("先填视频路径或链接。")
        else:
            _start_run(
                source.strip(),
                subtitle.strip() or None,
                cookies.strip() or None,
                cookies_from_browser.strip() or None,
                scenario=scenario,
            )


def _sidebar_quick_run(scenario: str) -> None:
    st.markdown("### 快速片段笔记")
    st.caption("看到 5:30 有疑问？只处理当前 1–15 分钟，不用等整段长视频。")
    with st.form("quick_run", clear_on_submit=False):
        qsource = st.text_input("本地视频或 B 站链接", placeholder=r"D:\course\lesson.mp4 或 https://www.bilibili.com/video/BV...", key="quick_source")
        qstart = st.text_input("从哪开始", value="05:30", key="quick_start")
        qminutes = st.slider("处理几分钟", 1, 15, 3, key="quick_minutes")
        qsubmitted = st.form_submit_button("生成片段笔记", use_container_width=True)
    if qsubmitted:
        if not qsource.strip():
            st.error("先填视频路径或链接。")
        else:
            _start_quick_run(
                qsource.strip(),
                qstart.strip() or "00:00",
                int(qminutes),
                scenario=scenario,
            )


def _sidebar_history() -> None:
    st.markdown("### 历史")
    runs = SERVICE.list_runs()
    if runs:
        labels = {
            r["run_id"]: (
                ("✓ " if r["status"] == "completed" else "… " if r["status"] in {"running", "starting"} else "! ")
                + r["run_id"][:32]
            )
            for r in runs
        }
        selected = st.selectbox("选择一次运行", options=list(labels), format_func=lambda x: labels[x], index=0 if not st.session_state.get("run_id") else next((i for i, r in enumerate(runs) if r["run_id"] == st.session_state["run_id"]), 0))
        if selected != st.session_state.get("run_id"):
            st.session_state["run_id"] = selected
            st.query_params["run"] = selected
            st.rerun()
    else:
        st.caption("还没有运行记录。")


def _sidebar_archive() -> None:
    with st.expander("我理解的你 · 笔记偏好"):
        _render_archive_panel()


def _sidebar_profile_editor() -> None:
    with st.expander("学习者画像 / learner.json"):
        store = ProfileStore(SETTINGS)
        try:
            profile = store.get()
        finally:
            store.close()
        text = st.text_area("可直接编辑 JSON；保存后影响下一节生成", value=json.dumps(profile, ensure_ascii=False, indent=2), height=320)
        if st.button("保存画像", use_container_width=True):
            try:
                data = json.loads(text)
                store = ProfileStore(SETTINGS)
                try:
                    store.save(data)
                finally:
                    store.close()
                st.success("画像已保存。")
            except Exception as exc:
                st.error(f"保存失败：{type(exc).__name__}: {exc}")


def _sidebar_maintenance() -> None:
    with st.expander("空间清理 · 不碰笔记"):
        summary = maintenance.workspace_summary(SETTINGS)
        st.caption(f"data 共 {summary['total']} · {summary['runs']} 次运行")
        st.caption(f"视频缓存 {summary['videos']} · 片段 {summary['quick']} · 日志 {summary['logs']}")
        if st.button("清理可重建的缓存", use_container_width=True):
            result = maintenance.cleanup_workspace(
                SETTINGS,
                keep_recent_runs=max(1, int(SETTINGS.keep_recent_runs)),
            )
            st.success(f"释放 {result['freed']}。笔记、图片、画像、报告都没动。")
            st.rerun()
        st.caption("只删候选帧、重抽帧、下载视频、临时片段和旧日志。最近几次运行保留播放和审图痕迹。")


def _start_run(
    source: str,
    subtitle: str | None,
    cookies: str | None,
    cookies_from_browser: str | None = None,
    scenario: str | None = None,
) -> None:
    if SETTINGS.background_runs:
        try:
            job = SERVICE.start_run(
                source,
                subtitle=subtitle,
                cookies=cookies,
                cookies_from_browser=cookies_from_browser,
                background=True,
                scenario=scenario,
            )
        except Exception as exc:
            st.error(f"启动失败：{type(exc).__name__}: {exc}")
            return
        st.session_state["run_id"] = job["run_id"]
        st.query_params["run"] = job["run_id"]
        st.rerun()
        return
    holder = st.empty()
    bar = st.progress(0)
    status = st.status("ClassMate 正在处理…", expanded=True)

    def cb(message: str, value: float) -> None:
        bar.progress(min(1.0, max(0.0, value)))
        status.write(message)

    try:
        result = SERVICE.start_run(
            source,
            subtitle=subtitle,
            cookies=cookies,
            cookies_from_browser=cookies_from_browser,
            background=False,
            scenario=scenario,
            progress=cb,
        )
        status.update(label="处理完成", state="complete", expanded=False)
        st.session_state["run_id"] = result["run_id"]
        st.query_params["run"] = result["run_id"]
        st.rerun()
    except Exception as exc:
        status.update(label="处理失败", state="error", expanded=True)
        st.error(f"{type(exc).__name__}: {exc}")


def _start_quick_run(source: str, start: str, minutes: int, scenario: str | None = None) -> None:
    if SETTINGS.background_runs:
        try:
            job = SERVICE.start_quick(
                source, start=start, minutes=int(minutes), background=True, scenario=scenario
            )
        except Exception as exc:
            st.error(f"启动失败：{type(exc).__name__}: {exc}")
            return
        st.session_state["run_id"] = job["run_id"]
        st.query_params["run"] = job["run_id"]
        st.rerun()
        return
    bar = st.progress(0)
    status = st.status(f"ClassMate 正在处理 {start} 起的 {minutes} 分钟…", expanded=True)

    def cb(message: str, value: float) -> None:
        bar.progress(min(1.0, max(0.0, value)))
        status.write(message)

    try:
        result = SERVICE.start_quick(
            source, start=start, minutes=int(minutes), background=False, scenario=scenario, progress=cb
        )
        status.update(label="片段处理完成", state="complete", expanded=False)
        st.session_state["run_id"] = result["run_id"]
        st.query_params["run"] = result["run_id"]
        st.rerun()
    except Exception as exc:
        status.update(label="片段处理失败", state="error", expanded=True)
        st.error(f"{type(exc).__name__}: {exc}")


@st.fragment(run_every=2.0)
def _render_waiting(run_id: str, work_dir: Path) -> None:
    info = SERVICE.get_status(run_id)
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
            if runner.stop_job(SETTINGS, run_id):
                st.warning("已发送取消信号。")
            else:
                st.info("进程已经结束。")
    with c2:
        st.caption(f"日志：{info['log']}")


def hero() -> None:
    st.markdown(
        """<div class="hero">
        <div class="hero-kicker">Evidence-grounded video notes</div>
        <h1>不是把视频压成摘要，<br/>是把一节课写成你的笔记。</h1>
        <p>ClassMate 先把字幕切成节；打开抽帧后，再由“截图审核员”逐帧判断 keep / drop / retry，通过的图才进笔记。讲师按所选骨架写（课程笔记 / 会议纪要 / 培训手册），质检员核对代码、报错原文和图注。配图有用率、误杀率不做假，留给第一质检员人工测量。</p>
        <p style="opacity:.75">注意：抽帧默认关闭（<code>CLASSMATE_CAPTURE_FRAMES=true</code> 才启用）。默认配置下，图由笔记内容渲染，不读视频画面。</p>
        <span class="badge badge-ok">截图审核（需手动开启）</span>
        <span class="badge badge-ok">学习者画像</span>
        <span class="badge badge-ok">三种产出骨架</span>
        <span class="badge badge-ok">可审计的降级</span>
        </div>""",
        unsafe_allow_html=True,
    )
    st.write("")
    c1, c2, c3 = st.columns(3)
    with c1:
        st.markdown("### 1 · 粘链接或本地视频")
        st.caption("支持 B 站链接、本地 mp4，以及 srt/vtt/json 字幕。没字幕时会尝试 faster-whisper。")
    with c2:
        st.markdown("### 2 · 审图（可选，默认关闭）")
        st.caption("开启后：场景抽帧 + 每分钟保底 + 清晰度/亮度预筛 + 16×16 去重；retry 在附近重新抽。")
    with c3:
        st.markdown("### 3 · 写成你的课")
        st.caption("笔记引用你学过的概念和踩过的坑；每节带时间戳、图注、坑和改造题。")
    st.info("左侧填视频路径或链接开始。首次运行请先点旁边的环境检查，确认 ffmpeg、yt-dlp、OCR 和模型配置。")


def section_at(timeline: dict[str, Any], t: float) -> dict[str, Any] | None:
    for section in timeline.get("sections", []):
        if float(section.get("start", 0)) <= t <= float(section.get("end", 0)):
            return section
    sections = timeline.get("sections", [])
    return min(sections, key=lambda s: abs(float(s.get("start", 0)) - t)) if sections else None


def jump_to(t: float) -> None:
    run_id = st.session_state.get("run_id", "")
    st.query_params["run"] = run_id
    st.query_params["t"] = str(int(t))
    desktop.write_ui_t(SETTINGS, run_id, float(t), source="ui")
    # A help panel opened at the old playhead must not answer for the new one.
    for key in (f"seg_help_open_{run_id}", f"seg_help_t_{run_id}", f"seg_last_{run_id}"):
        st.session_state.pop(key, None)
    st.rerun()


def _player_html(run_id: str, base_url: str, start: float) -> str:
    template = (Path(__file__).resolve().parent / "player.html").read_text(encoding="utf-8")
    # Signed, because the media route no longer accepts any caller who guesses
    # a run id. The UI holds the token, so it can compute the signature.
    media_url = api_mod.media_url(SETTINGS, run_id, base=base_url)
    return (
        template.replace("__API__", json.dumps(base_url))
        .replace("__TOKEN__", json.dumps(api_mod.load_api_token(SETTINGS)))
        .replace("__RUN_ID__", json.dumps(run_id))
        .replace("__START__", json.dumps(float(start)))
        .replace("__MEDIA__", json.dumps(media_url))
    )


def render_video(timeline: dict[str, Any], run_id: str, t: float) -> None:
    video_path = Path(timeline.get("video_path", ""))
    if timeline.get("video_path") and video_path.exists():
        base_url = api_mod.ensure_server(SETTINGS, SERVICE)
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


def render_left(work_dir: Path, timeline: dict[str, Any], run_id: str, t: float) -> None:
    # The player, not this script, owns the live playhead. Writing the last
    # Streamlit query value here would overwrite a newer currentTime with a
    # stale chapter jump.
    st.markdown("### 视频")
    render_video(timeline, run_id, t)
    st.caption(f"页面定位：{format_timestamp(t)} · 播放器内显示实时时间")
    # A Streamlit button reruns this script before its handler. Read the
    # playhead here, not the stale query param, so "这段没懂" answers the second
    # the learner is actually looking at.
    live = desktop.read_ui_t(SETTINGS, run_id)
    help_t = float(live.get("t", t)) if str(live.get("source")) == "player" else float(t)
    if st.button("这段没懂 · 让助教看这一段", key=f"seg_open_{run_id}", type="primary", use_container_width=True):
        st.session_state[f"seg_help_open_{run_id}"] = True
        st.session_state[f"seg_help_t_{run_id}"] = float(help_t)
        st.session_state.pop(f"seg_last_{run_id}", None)
        desktop.write_ui_t(SETTINGS, run_id, float(help_t), source="ui")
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
    st.markdown("### 章节")
    sections = timeline.get("sections", [])
    for section in sections:
        active = section_at(timeline, t) and section.get("id") == section_at(timeline, t).get("id")
        label = f"{'▶ ' if active else ''}{format_timestamp(float(section.get('start', 0)))}  {section.get('title', '')}"
        if st.button(label, key=f"jump_{run_id}_{section.get('id')}", use_container_width=True):
            jump_to(float(section.get("start", 0)))

    approved = timeline.get("approved", [])
    st.markdown(f"### 通过审核的图 · {len(approved)}")
    if approved:
        for frame in approved[:8]:
            path = Path(frame.get("path", ""))
            if path.exists():
                st.image(str(path), caption=f"{frame.get('time', '')} · {frame.get('caption_hint', '')}", use_container_width=True)
                st.caption(f"{frame.get('review_mode', '')} · {frame.get('reason', '')}")
    else:
        st.caption("没有图通过审核。")

    with st.expander(f"被丢弃的帧 · {len(timeline.get('dropped', []))}"):
        for decision in timeline.get("dropped", [])[:12]:
            rel = decision.get("display_path", "")
            path = work_dir / rel if rel else Path("")
            st.markdown(f"**{format_timestamp(float(decision.get('t', 0)))}** · {decision.get('verdict')} · {decision.get('review_mode')}")
            st.caption(decision.get("reason", ""))
            if rel and path.exists():
                st.image(str(path), use_container_width=True)
        if len(timeline.get("dropped", [])) > 12:
            st.caption("只显示前 12 张；完整记录见 curation.json。")


def _render_segment_help(work_dir: Path, timeline: dict[str, Any], run_id: str, t: float) -> None:
    """The patch panel for "this exact part", not the whole section."""
    open_key = f"seg_help_open_{run_id}"
    if not st.session_state.get(open_key):
        return
    seg_t = float(st.session_state.get(f"seg_help_t_{run_id}", t))
    window = segment_help.segment_window(work_dir, seg_t)
    st.markdown("### 这一段没懂")
    if not window.get("ok"):
        st.warning(window.get("error", "定位不到这一段。"))
        if st.button("收起", key=f"seg_close_bad_{run_id}", use_container_width=True):
            st.session_state.pop(open_key, None)
            st.rerun()
        return

    start_label = format_timestamp(float(window["start"]))
    end_label = format_timestamp(float(window["end"]))
    st.caption(f"当前 {format_timestamp(seg_t)} · 只读 {start_label}–{end_label} · {window.get('title', '')}")
    with st.expander("这一段字幕（模型只会看到这些）"):
        st.code(window.get("text", ""), language="text")

    question = st.text_input(
        "哪里没懂（可不填）",
        key=f"seg_q_{run_id}",
        placeholder="例：为什么这里要取地址？",
    )
    c1, c2 = st.columns([2, 1])
    with c1:
        explain = st.button("让助教看这一段", type="primary", use_container_width=True, key=f"seg_explain_{run_id}")
    with c2:
        if st.button("收起", use_container_width=True, key=f"seg_close_{run_id}"):
            st.session_state.pop(open_key, None)
            st.session_state.pop(f"seg_last_{run_id}", None)
            st.rerun()

    if explain:
        if not SETTINGS.llm_configured:
            st.error("未配置文本模型，先填 CLASSMATE_LLM_BASE_URL / CLASSMATE_LLM_API_KEY。")
        else:
            try:
                with st.spinner(f"读 {start_label}–{end_label} 的字幕…"):
                    result = SERVICE.explain_segment(
                        run_id,
                        seg_t,
                        question=question,
                        video_title=str(timeline.get("title", "")),
                    )
            except Exception as exc:
                st.error(f"这一段没解释成：{type(exc).__name__}: {exc}")
            else:
                if result.get("ok"):
                    st.session_state[f"seg_last_{run_id}"] = result
                    st.rerun()
                else:
                    st.warning(result.get("error", "这一段没有可用的字幕。"))

    result = st.session_state.get(f"seg_last_{run_id}")
    if result and result.get("ok"):
        seg = result.get("segment", {})
        st.success(f"已写入笔记 · {seg.get('start', '')}–{seg.get('end', '')}")
        st.markdown(result.get("answer", ""))
        st.caption(f"补丁文件：{result.get('patch', '')}")
        note_path = work_dir / "note.md"
        if note_path.exists():
            st.download_button(
                "下载带补丁的 note.md",
                note_path.read_text(encoding="utf-8"),
                file_name=f"{run_id}_note_with_patches.md",
                mime="text/markdown",
                use_container_width=True,
                key=f"seg_download_{run_id}",
            )


def render_middle(work_dir: Path, timeline: dict[str, Any], run_id: str, t: float) -> None:
    _render_segment_help(work_dir, timeline, run_id, t)
    note_path = work_dir / "note.md"
    if not note_path.exists():
        st.error("这次运行还没有生成 note.md。请查看 run.json / report.json。")
        return
    st.markdown("### 笔记")
    st.download_button("下载 note.md", note_path.read_text(encoding="utf-8"), file_name=f"{run_id}_note.md", mime="text/markdown", use_container_width=True)
    st.markdown(render_note(note_path, run_id), unsafe_allow_html=True)
    _render_practice_lab(run_id, note_path)
    st.divider()
    sections = timeline.get("sections", [])
    if sections:
        current = section_at(timeline, t) or sections[0]
        ids = [s.get("id") for s in sections]
        chosen = st.selectbox(
            "本节反馈",
            options=ids,
            index=ids.index(current.get("id")) if current.get("id") in ids else 0,
            format_func=lambda x: next((f"{format_timestamp(float(s.get('start', 0)))} {s.get('title', '')}" for s in sections if s.get("id") == x), x),
            key=f"feedback_select_{run_id}",
        )
        chosen_section = next((s for s in sections if s.get("id") == chosen), current)
        c1, c2, c3 = st.columns([1, 1, 4])
        with c1:
            if st.button("懂了", key=f"got_{run_id}_{chosen}", use_container_width=True):
                concept = _learn_concept(str(chosen_section.get("title", "")))
                store = ProfileStore(SETTINGS)
                try:
                    store.add_learned_concept(concept)
                finally:
                    store.close()
                with Archive(SETTINGS) as archive:
                    archive.upsert_concept(concept, status="learned", delta=0.2)
                st.success(f"已写入 learned_concepts：{concept}。下一节会读它。")
        with c2:
            if st.button("没懂", key=f"lost_{run_id}_{chosen}", use_container_width=True):
                st.session_state[f"confused_{run_id}"] = True
                st.session_state[f"confused_section_{run_id}"] = chosen_section.get("title", "")
                with Archive(SETTINGS) as archive:
                    archive.upsert_concept(concept_from_title(str(chosen_section.get("title", ""))), status="confused", delta=-0.2)
                st.info("右侧助教已经打开。直接问“哪一句没懂”，回答完会把新坑写进画像。")
        with c3:
            st.caption("点击“没懂”不会自动编概念；只有对话里明确出现的困惑/报错才会写进画像。")

    _render_feedback(run_id, sections)

    with st.expander("自动质检详情 / 不伪造指标"):
        report_path = work_dir / "report.json"
        report = read_json(report_path, {})
        st.markdown(f"**Critic 通过：** {report.get('critic', {}).get('pass', 0)}/{report.get('critic', {}).get('sections', 0)} 节")
        st.markdown(f"**审图 keep / drop / unreviewed：** {report.get('curation', {}).get('keep', 0)} / {report.get('curation', {}).get('drop', 0)} / {report.get('curation', {}).get('unreviewed', 0)}")
        retry_rate = report.get('curation', {}).get('retry_success_rate')
        st.markdown(f"**retry 成功率：** {retry_rate if retry_rate is not None else '暂无'}")
        pending = report.get("manual_metrics_pending", {})
        if pending:
            st.warning("配图有用率、误杀率、用户测试仍需人工测量，程序没有替你填数字。")
            st.json(pending)
        st.json({"critic": report.get("critic", {}), "warnings": report.get("warnings", [])})


_PRACTICE_VERDICT_LABEL = {
    "correct": "判定：正确",
    "incorrect": "判定：还不对",
    "blocked": "代码没有进入运行（沙箱拦截或环境缺工具链）",
    "uncertain": "暂时无法自动判定对错",
}


def _render_grade_result(result: dict[str, Any]) -> None:
    if not result.get("ok", True):
        st.error(str(result.get("error") or "提交失败"))
        return
    verdict = str(result.get("verdict") or "uncertain")
    correct = result.get("correct")
    if correct is True:
        st.success(_PRACTICE_VERDICT_LABEL["correct"])
    elif correct is False:
        st.error(_PRACTICE_VERDICT_LABEL.get(verdict, "判定：还不对"))
    else:
        st.warning(_PRACTICE_VERDICT_LABEL.get(verdict, _PRACTICE_VERDICT_LABEL["uncertain"]))

    feedback = str(result.get("feedback") or "").strip()
    if feedback:
        st.markdown(feedback)
    stdout = str(result.get("stdout") or "").strip()
    stderr = str(result.get("stderr") or "").strip()
    if stdout:
        st.caption("标准输出")
        st.code(stdout[:4000], language="text")
    if stderr and correct is not True:
        st.caption("错误输出")
        st.code(stderr[:4000], language="text")
    if result.get("pitfall_recorded"):
        st.caption("已把这次的稳定报错记入错题本，后续生成会参考。")
    warnings = result.get("warnings") or []
    if warnings:
        st.caption("部分环节降级：" + "、".join(str(w) for w in warnings))


def _render_practice_lab(run_id: str, note_path: Path) -> None:
    """In-note answer panel. Streamlit cannot place a widget inside the rendered
    HTML note, so extracted exercises are offered in a panel right below it."""
    try:
        markdown = note_path.read_text(encoding="utf-8")
    except OSError:
        return
    exercises = extract_exercises(markdown)
    if not exercises:
        return

    st.divider()
    with st.expander(f"动手练习 · {len(exercises)} 段可提交代码", expanded=False):
        st.caption("代码在本机沙箱真实运行，并对照题面批改；稳定报错会归并进错题本。")
        chosen_index = st.selectbox(
            "选择练习",
            options=list(range(len(exercises))),
            format_func=lambda i: exercises[i].label,
            key=f"practice_pick_{run_id}",
        )
        exercise = exercises[chosen_index]
        if exercise.question:
            st.markdown(exercise.question)

        code_key = f"practice_code_{run_id}_{exercise.key}"
        if code_key not in st.session_state:
            st.session_state[code_key] = exercise.code
        st.text_area("你的代码（可直接修改）", key=code_key, height=280)

        if st.button("提交批改", type="primary", key=f"practice_submit_{run_id}_{exercise.key}"):
            with st.spinner("运行并批改中…"):
                try:
                    result = SERVICE.submit_exercise(
                        {
                            "code": st.session_state[code_key],
                            "question": exercise.question,
                            "language": exercise.language,
                            "run_id": run_id,
                        }
                    )
                except Exception as exc:  # surface ServiceError/unexpected without killing the page
                    result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            st.session_state[f"practice_result_{run_id}_{exercise.key}"] = result

        result = st.session_state.get(f"practice_result_{run_id}_{exercise.key}")
        if result:
            _render_grade_result(result)

        history = SERVICE.exercise_history(exercise.key)
        if history:
            st.markdown("**最近提交**")
            for row in history[:6]:
                verdict = row.get("verdict") or ("passed" if row.get("passed") else "submitted")
                stamp = str(row.get("created_at") or "")
                kind = str(row.get("error_kind") or "")
                st.caption(f"{stamp} · {verdict}" + (f" · {kind}" if kind else ""))


def _learn_concept(title: str) -> str:
    """Normalize a section title into a real concept label before saving it.

    Saving the raw heading ("05:30 什么是 map") makes later prompts quote a sentence
    as if it were a concept. One small model call fixes it; failure falls back.
    """
    if not SETTINGS.llm_configured:
        return concept_from_title(title)
    client = OpenAICompatibleClient(SETTINGS)
    try:
        return normalize_concept(
            title,
            lambda messages: client.chat(
                messages,
                model=SETTINGS.text_model,
                max_tokens=32,
                temperature=0.0,
                timeout=20,
                retries=0,
            ),
        )
    finally:
        client.close()


def render_chat(work_dir: Path, timeline: dict[str, Any], run_id: str, t: float) -> None:
    st.markdown("### 助教")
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
    if not SETTINGS.llm_configured:
        st.warning("未配置文本模型，助教不可用。先设置 CLASSMATE_LLM_BASE_URL / CLASSMATE_LLM_API_KEY。")
        return
    prompt = st.text_input("就这一节追问…", key=f"chat_input_{run_id}", placeholder="例如：为什么 b := a 不影响 a？", label_visibility="collapsed")
    send = st.button("发送", key=f"chat_send_{run_id}", use_container_width=True)
    if not send or not prompt.strip():
        return
    st.session_state[key].append({"role": "user", "content": prompt.strip()})
    with st.chat_message("user"):
        st.markdown(prompt)
    section_json = read_json(work_dir / "sections.json", [])
    section_cues = []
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
    store = ProfileStore(SETTINGS)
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
    client = OpenAICompatibleClient(SETTINGS)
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
    if not SETTINGS.llm_configured:
        return
    convo = "\n".join(f"{m['role']}: {m['content']}" for m in messages[-8:])
    client = OpenAICompatibleClient(SETTINGS)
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
    store = ProfileStore(SETTINGS)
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


def _loopback_device_names() -> list[str]:
    try:
        return [str(d["name"]) for d in live_mod.list_loopback_devices()]
    except Exception:
        return []


def _start_live(subject: str, chunk_seconds: int, device: str | None, scenario: str | None = None) -> None:
    job = runner.start_live_job(
        SETTINGS,
        subject=subject,
        chunk_seconds=float(chunk_seconds),
        device=device,
        scenario=scenario,
    )
    st.session_state["live_dir"] = job["out_dir"]
    st.session_state["live_subject"] = subject
    st.rerun()


def render_live_page() -> None:
    st.markdown('<div class="hero-kicker">Live capture</div>', unsafe_allow_html=True)
    st.markdown('<h2 style="margin:.2rem 0 .4rem;">旁听模式</h2>', unsafe_allow_html=True)
    st.caption("不贴链接。抓电脑正在放的声音，每 90 秒落一段转写；按「这里没懂」就出一段能贴进笔记的补丁。")

    out_dir = str(st.session_state.get("live_dir", "") or "")
    if not out_dir:
        has_whisper = importlib.util.find_spec("faster_whisper") is not None
        has_soundcard = importlib.util.find_spec("soundcard") is not None
        if not has_whisper:
            st.warning(
                "旁听需要本地转写：`.venv\\Scripts\\python.exe -m pip install faster-whisper`。"
                " 装上后重启。"
            )
        if not has_soundcard:
            st.error("缺少 soundcard：`.venv\\Scripts\\python.exe -m pip install soundcard`。")
        with st.form("live_start"):
            subject = st.text_input("课程名", value=str(st.session_state.get("live_subject", "Go")), help="用于热词和补丁标题，不用很准。")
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
    info = runner.live_status(SETTINGS, out_dir)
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
                    settings=SETTINGS,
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


def main() -> None:
    mode = sidebar()
    if mode == "旁听":
        render_live_page()
        return
    query_run = str(st.query_params.get("run", "") or "")
    if query_run:
        st.session_state["run_id"] = query_run
    runs = SERVICE.list_runs()
    run_id = st.session_state.get("run_id") or (runs[0]["run_id"] if runs else "")
    if not run_id:
        hero()
        return
    st.session_state["run_id"] = run_id
    run = earlier_run(run_id)
    if not run:
        # A job writes its work dir a moment after start; do not bounce the user back
        # to the empty page while the subprocess is still booting.
        if SERVICE.get_status(run_id).get("job"):
            _render_waiting(run_id, SETTINGS.data_dir / "videos" / run_id)
            return
        st.error("找不到这次运行，请从左侧历史里重新选择。")
        hero()
        return
    work_dir = Path(run["work_dir"])
    timeline = read_json(work_dir / "timeline.json", {})
    if run.get("status") == "failed":
        state = read_json(work_dir / "run.json", {})
        st.error(f"这次运行失败：{state.get('error', 'unknown')}")
        info = SERVICE.get_status(run_id)
        with st.expander("运行日志（最后一段）", expanded=True):
            st.code(runner.read_log_tail(info["log"], 6000) or "（没有日志）", language="text")
        st.json(state)
        return
    if not timeline:
        _render_waiting(run_id, work_dir)
        return
    try:
        t = float(st.query_params.get("t", 0) or 0)
    except (TypeError, ValueError):
        t = 0.0
    duration = float(timeline.get("duration", 0) or 0)
    if duration > 0:
        t = min(max(0.0, t), max(0.0, duration - 0.5))
    title = timeline.get("title", run_id)
    st.markdown(
        f'<div class="hero-kicker">ClassMate · run {html.escape(run_id)}</div>'
        f'<h2 style="margin:.25rem 0 .15rem;">{html.escape(str(title))}</h2>'
        f'<p class="muted" style="margin:0 0 1rem;">'
        f'<span class="badge badge-ok">{html.escape(str(run.get("status", "")))}</span>'
        f'<span class="badge">{len(timeline.get("sections", []))} 节</span>'
        f'<span class="badge">{len(timeline.get("approved", []))} 张图</span>'
        f'<span class="badge">{len(timeline.get("dropped", []))} 张被丢弃</span>'
        f'</p>',
        unsafe_allow_html=True,
    )
    left, middle, right = st.columns([3.0, 5.8, 3.2], gap="large")
    with left:
        render_left(work_dir, timeline, run_id, t)
    with middle:
        render_middle(work_dir, timeline, run_id, t)
    with right:
        render_chat(work_dir, timeline, run_id, t)


if __name__ == "__main__":
    main()