"""ClassMate 入口：主题、顶部导航、按任务分发。

每个任务在自己的模块里（听课 / 练习 / 旁听 / 我的）；这个文件只决定谁在屏幕上。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

from ui import listen, live, me, panels, practice, theme  # noqa: E402
from ui.context import active_run_id, list_runs, run_label, select_run  # noqa: E402

st.set_page_config(page_title="ClassMate 课伴", page_icon="◐", layout="wide", initial_sidebar_state="collapsed")
theme.inject()


def _header() -> None:
    brand, picker, actions = st.columns([2.6, 2.4, 5.0], gap="medium")
    with brand:
        theme.brand()
    with picker:
        runs = list_runs()
        if not runs:
            st.caption("还没有运行记录。")
        else:
            ids = [r["run_id"] for r in runs]
            by_id = {r["run_id"]: r for r in runs}
            current = active_run_id()
            chosen = st.selectbox(
                "选择一次运行",
                options=ids,
                index=ids.index(current) if current in ids else 0,
                format_func=lambda rid: run_label(by_id[rid]),
                label_visibility="collapsed",
                key="run_picker",
            )
            if chosen != current:
                select_run(chosen)
    with actions:
        c1, c2, c3 = st.columns(3, gap="small")
        with c1:
            new_run = st.button("新视频", type="primary", use_container_width=True, help="处理新视频：链接或本地文件。")
        with c2:
            quick_run = st.button("片段笔记", use_container_width=True, help="只给一段字幕或文字，快速出一篇笔记。")
        with c3:
            tutor = st.button("助教", use_container_width=True, help="打开或收起右侧助教。")
    if new_run:
        panels.new_run_dialog()
    if quick_run:
        panels.quick_run_dialog()
    if tutor:
        st.session_state["show_chat"] = not bool(st.session_state.get("show_chat"))


def main() -> None:
    _header()
    st.write("")
    listen_tab, practice_tab, live_tab, me_tab = st.tabs(["听课", "练习", "旁听", "我的"])
    with listen_tab:
        listen.render()
    with practice_tab:
        practice.render_page()
    with live_tab:
        live.render()
    with me_tab:
        me.render()


if __name__ == "__main__":
    main()
