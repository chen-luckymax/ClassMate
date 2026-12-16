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
    # Row 1: brand and the two global actions, each with room to breathe.
    brand_col, action_col = st.columns([6.6, 3.4], gap="large", vertical_alignment="center")
    with brand_col:
        theme.brand()
    with action_col:
        c1, c2 = st.columns(2, gap="small")
        with c1:
            new_run = st.button("＋ 新视频", type="primary", use_container_width=True, help="处理新视频：链接或本地文件。")
        with c2:
            tutor_label = "收起助教" if st.session_state.get("show_chat") else "打开助教"
            tutor = st.button(tutor_label, use_container_width=True, help="打开或收起右侧助教。")

    # Row 2: which note you are looking at, with a visible label and full title.
    runs = list_runs()
    if not runs:
        st.caption("还没有笔记。点右上角「＋ 新视频」处理第一节。")
    else:
        ids = [r["run_id"] for r in runs]
        by_id = {r["run_id"]: r for r in runs}
        current = active_run_id()
        pick_col, hint_col = st.columns([5.6, 4.4], gap="large", vertical_alignment="bottom")
        with pick_col:
            chosen = st.selectbox(
                "当前看的笔记",
                options=ids,
                index=ids.index(current) if current in ids else 0,
                format_func=lambda rid: run_label(by_id[rid]),
                key="run_picker",
                help="✓ 已完成 · … 处理中 · ! 没成功。笔记按最近处理时间排序。",
            )
        with hint_col:
            st.caption(f"共 {len(runs)} 篇 · 换一篇会同时切换视频、笔记和练习")
        if chosen != current:
            select_run(chosen)

    if new_run:
        panels.new_run_dialog()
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
