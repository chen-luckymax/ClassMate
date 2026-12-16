"""Reusable panels. Each one owns exactly one concern.

Capability status, the learner's own profile, the rules they typed, disk
cleanup, the desktop assistant, and the two ways to start a run. Nothing here
knows about a specific page.
"""

from __future__ import annotations

import html
import json

import streamlit as st

from classmate import maintenance, runner
from classmate.archive import Archive
from classmate.profile import ProfileStore

from .context import profile_health, service, settings
from .theme import badge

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


def capability_status() -> None:
    st.markdown(
        badge("文本模型", settings().llm_configured)
        + badge("视觉模型", settings().vision_configured, settings().vision_model or "未配置：审图走 OCR/CV，图注只做启发式检查")
        + badge("OCR", settings().enable_ocr)
        + badge("画像服务", profile_health(settings().profile_url)),
        unsafe_allow_html=True,
    )
    if not settings().llm_configured:
        st.warning("未配置文本模型：助教、练习批改和概念归一化都不可用。填 `CLASSMATE_LLM_BASE_URL` / `CLASSMATE_LLM_API_KEY` 后重启。")


def archive_panel() -> None:
    """What the system believes about this learner, with a veto switch.

    A preference the student cannot see or undo is not a preference, it is a
    guess wearing their name. So every rule is listed in the words they typed.
    """
    with Archive(settings()) as archive:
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
            st.markdown(
                f"**{label}** · {DIMENSION_LABELS.get(rule['dimension'], rule['dimension'])}  \n{html.escape(rule['rule'])}"
            )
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


def profile_editor() -> None:
    store = ProfileStore(settings())
    try:
        profile = store.get()
    finally:
        store.close()
    text = st.text_area(
        "可直接编辑 JSON；保存后影响下一节生成",
        value=json.dumps(profile, ensure_ascii=False, indent=2),
        height=320,
        key="profile_json",
    )
    if st.button("保存画像", use_container_width=True, key="profile_save"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            st.error(f"不是合法 JSON：{exc}")
            return
        store = ProfileStore(settings())
        try:
            store.save(data)
        finally:
            store.close()
        st.success("画像已保存。")


def maintenance_panel() -> None:
    summary = maintenance.workspace_summary(settings())
    st.caption(f"data 共 {summary['total']} · {summary['runs']} 次运行")
    st.caption(f"视频缓存 {summary['videos']} · 片段 {summary['quick']} · 日志 {summary['logs']}")
    if st.button("清理可重建的缓存", use_container_width=True, key="cleanup_run"):
        result = maintenance.cleanup_workspace(
            settings(),
            keep_recent_runs=max(1, int(settings().keep_recent_runs)),
        )
        st.success(f"释放 {result['freed']}。笔记、图片、画像、报告都没动。")
        st.rerun()
    st.caption("只删候选帧、重抽帧、下载视频、临时片段和旧日志。最近几次运行保留播放和审图痕迹。")


def desktop_assistant_panel() -> None:
    status = runner.desktop_assistant_status(settings())
    st.caption("按 Ctrl+Alt+C 呼出悬浮窗；它会读当前窗口标题/链接，自动接上已有笔记。")
    if status.get("alive"):
        state = status.get("state") or {}
        foreground = state.get("foreground") or {}
        st.success("运行中")
        st.caption(f"热键 {state.get('hotkey', 'ctrl+alt+c')} · 窗口：{str(foreground.get('title') or '未识别')[:48]}")
        if state.get("run_id"):
            st.caption(f"已接入：{state.get('run_title') or state['run_id']}")
        else:
            st.caption("还没接上笔记；点悬浮窗里的“为这个视频建笔记”即可。")
        if state.get("hotkey_error"):
            st.warning(str(state["hotkey_error"]))
        if st.button("停止桌面助手", use_container_width=True, key="desktop_stop"):
            runner.stop_desktop_assistant(settings())
            st.rerun()
        return
    st.caption("如果启动后立刻退出，看 `data/logs/desktop.log`；常见原因是当前 Python 没有 Tkinter。")
    if st.button("启动桌面助手", use_container_width=True, type="primary", key="desktop_start"):
        try:
            runner.start_desktop_assistant(settings(), hidden=True)
        except Exception as exc:
            st.error(f"启动失败：{type(exc).__name__}: {exc}")
        else:
            st.rerun()


def start_run(
    source: str,
    subtitle: str | None,
    cookies: str | None,
    cookies_from_browser: str | None = None,
    scenario: str | None = None,
) -> None:
    if settings().background_runs:
        try:
            job = service().start_run(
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
    bar = st.progress(0)
    status = st.status("ClassMate 正在处理…", expanded=True)

    def cb(message: str, value: float) -> None:
        bar.progress(min(1.0, max(0.0, value)))
        status.write(message)

    try:
        result = service().start_run(
            source,
            subtitle=subtitle,
            cookies=cookies,
            cookies_from_browser=cookies_from_browser,
            background=False,
            scenario=scenario,
            progress=cb,
        )
    except Exception as exc:
        status.update(label="处理失败", state="error", expanded=True)
        st.error(f"{type(exc).__name__}: {exc}")
        return
    status.update(label="处理完成", state="complete", expanded=False)
    st.session_state["run_id"] = result["run_id"]
    st.query_params["run"] = result["run_id"]
    st.rerun()


def start_quick_run(source: str, start: str, minutes: int, scenario: str | None = None) -> None:
    if settings().background_runs:
        try:
            job = service().start_quick(source, start=start, minutes=int(minutes), background=True, scenario=scenario)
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
        result = service().start_quick(source, start=start, minutes=int(minutes), background=False, scenario=scenario, progress=cb)
    except Exception as exc:
        status.update(label="片段处理失败", state="error", expanded=True)
        st.error(f"{type(exc).__name__}: {exc}")
        return
    status.update(label="片段处理完成", state="complete", expanded=False)
    st.session_state["run_id"] = result["run_id"]
    st.query_params["run"] = result["run_id"]
    st.rerun()


def _scenario_picker(key: str) -> str:
    label = st.selectbox("产出类型", list(SCENARIO_OPTIONS), key=key, help="决定骨架和校验规则。")
    st.caption(SCENARIO_HELP[SCENARIO_OPTIONS[label]])
    return SCENARIO_OPTIONS[label]


@st.dialog("处理新视频")
def new_run_dialog() -> None:
    scenario = _scenario_picker("dlg_new_scenario")
    with st.form("new_run", clear_on_submit=False):
        source = st.text_input("本地视频路径或 B 站链接", placeholder=r"D:\course\lesson.mp4 或 https://www.bilibili.com/video/BV...")
        subtitle = st.text_input("字幕文件（可选）", placeholder=r"D:\course\lesson.srt")
        cookies = st.text_input("cookies.txt（可选，B 站需要登录时）", placeholder=r"D:\cookies.txt")
        cookies_from_browser = st.text_input("或直接读浏览器 cookies（填 edge / chrome / firefox）", placeholder="edge")
        submitted = st.form_submit_button("开始处理", use_container_width=True, type="primary")
    if not submitted:
        return
    if not source.strip():
        st.error("先填视频路径或链接。")
        return
    start_run(
        source.strip(),
        subtitle.strip() or None,
        cookies.strip() or None,
        cookies_from_browser.strip() or None,
        scenario=scenario,
    )


@st.dialog("快速片段笔记")
def quick_run_dialog() -> None:
    st.caption("看到 5:30 有疑问？只处理当前 1–15 分钟，不用等整段长视频。")
    scenario = _scenario_picker("dlg_quick_scenario")
    with st.form("quick_run", clear_on_submit=False):
        source = st.text_input("本地视频或 B 站链接", placeholder=r"D:\course\lesson.mp4 或 https://www.bilibili.com/video/BV...")
        start = st.text_input("从哪开始", value="05:30")
        minutes = st.slider("处理几分钟", 1, 15, 3)
        submitted = st.form_submit_button("生成片段笔记", use_container_width=True, type="primary")
    if not submitted:
        return
    if not source.strip():
        st.error("先填视频路径或链接。")
        return
    start_quick_run(source.strip(), start.strip() or "00:00", int(minutes), scenario=scenario)
