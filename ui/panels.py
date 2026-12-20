"""Reusable panels. Each one owns exactly one concern.

Capability status, the learner's own profile, the rules they typed, disk
cleanup, the desktop assistant, and the two ways to start a run. Nothing here
knows about a specific page.
"""

from __future__ import annotations

import html

import streamlit as st

from classmate import desktop_runs, maintenance, pet_prefs, runner
from classmate.archive import Archive
from classmate.core import ClassMateError
from classmate.library import patch_preferences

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


def _desktop_flag_toggle(
    cfg,
    alive: bool,
    *,
    field: str,
    action: str,
    key: str,
    enable_label: str,
    disable_label: str,
    name: str,
    default: bool,
) -> None:
    current = pet_prefs.load_pet_ui(cfg).get(field, default)
    enabled = current if isinstance(current, bool) else default
    notice_key = f"{key}_notice"
    if st.button(disable_label if enabled else enable_label, key=key, use_container_width=True):
        new_state = not enabled
        try:
            # Single preference write path: DB + pet_ui.json + live desktop
            # command all go through the same library service as the new API.
            patch_preferences(settings(), None, {field: new_state})
        except (TimeoutError, ClassMateError):
            st.error("偏好暂时没写进去，请稍等一秒再点一次。")
            return
        if alive:
            notice = f"已同步给桌面课伴：{name}已{'开启' if new_state else '关闭'}"
        else:
            notice = "已保存：下次启动桌面课伴时生效"
        st.session_state[notice_key] = notice
        st.rerun()
    notice = st.session_state.pop(notice_key, "")
    if notice:
        st.caption(notice)


def _desktop_prefs_controls(alive: bool) -> None:
    cfg = settings()
    dnd_on = pet_prefs.dnd_enabled(cfg)
    if dnd_on:
        st.info("🤫 勿扰模式已开启：桌面小页不主动冒泡/随机动作，也不探测前台；网页端暂停麦克风录音与语音转写，仍可打字提问。")
    else:
        st.caption("勿扰模式：桌面小页安静陪伴，网页端也暂停录音与语音转写。")
    _desktop_flag_toggle(
        cfg,
        alive,
        field="dnd",
        action="set_dnd",
        key="desktop_dnd_toggle",
        enable_label="🤫 开启勿扰模式",
        disable_label="🔔 关闭勿扰模式",
        name="勿扰",
        default=False,
    )
    st.caption("短音效：小页点击、应答、干饭、哄睡和提醒的轻提示音；勿扰或专注时自动静音。")
    _desktop_flag_toggle(
        cfg,
        alive,
        field="sound",
        action="set_sound",
        key="desktop_sound_toggle",
        enable_label="🔔 开启短音效",
        disable_label="🔕 关闭短音效",
        name="短音效",
        default=True,
    )
    st.caption("减少动态：固定姿态、关闭呼吸和随机动作，保留状态、气泡和按钮反馈。")
    _desktop_flag_toggle(
        cfg,
        alive,
        field="reduced_motion",
        action="set_reduced_motion",
        key="desktop_reduced_motion_toggle",
        enable_label="🌀 开启减少动态",
        disable_label="▶️ 关闭减少动态",
        name="减少动态",
        default=False,
    )


def desktop_assistant_panel() -> None:
    status = runner.desktop_assistant_status(settings())
    if status.get("alive"):
        state = status.get("state") or {}
        foreground = state.get("foreground") or {}
        st.success("运行中 · 桌面悬浮球已就位")
        st.caption("左键点悬浮球（或按 Ctrl+Alt+C）打开课伴；右键悬浮球可以退出。问题只看当前播放位置附近的字幕和笔记。")
        opening = str(state.get("run_title") or state.get("run_id") or "")
        st.caption(
            f"热键 {state.get('hotkey', 'ctrl+alt+c')} · 当前接上：{opening or '还没接上视频'}"
        )
        if foreground.get("title"):
            st.caption(f"正在看：{str(foreground.get('title'))[:48]}")
        if state.get("hotkey_error"):
            st.warning(str(state["hotkey_error"]))
        c1, c2 = st.columns(2)
        with c1:
            if st.button("立即打开课伴", use_container_width=True, type="primary", key="desktop_show"):
                desktop_runs.write_desktop_command(settings(), "show")
                st.caption("已经让桌面上的课伴打开；你也可以直接点悬浮球。")
        with c2:
            if st.button("停止桌面课伴", use_container_width=True, key="desktop_stop"):
                runner.stop_desktop_assistant(settings())
                st.rerun()
        _desktop_prefs_controls(True)
        return
    st.caption("桌面会有一个圆形悬浮球：点一下就能问当前看到的这段视频，支持打字和语音；按 Ctrl+Alt+C 也能呼出。")
    if st.button("启动桌面课伴", use_container_width=True, type="primary", key="desktop_start"):
        try:
            runner.start_desktop_assistant(settings(), hidden=True)
        except Exception as exc:
            st.error(f"启动失败：{type(exc).__name__}: {exc}")
        else:
            st.rerun()
    _desktop_prefs_controls(False)
    st.caption("如果启动后立刻退出，看 `data/logs/desktop.log`；常见原因是 PySide6-Essentials 未安装或加载失败。")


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
