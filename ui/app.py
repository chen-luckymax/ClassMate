"""ClassMate 入口：主题、顶部导航、按任务分发。

主导航只保留「听课」和「设置」；课伴在听课页里随叫随到，不再单独占一个
让人看不懂的「旁听」标签，也不再有和笔记重复的独立「练习」页。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

from ui import listen, me, panels, theme  # noqa: E402
from ui.context import active_run_id, list_runs, run_label, select_run  # noqa: E402

try:
    from PIL import Image

    _ICON = Image.open(ROOT / "assets" / "classmate.png")
except Exception:
    _ICON = "◐"

st.set_page_config(page_title="ClassMate 课伴", page_icon=_ICON, layout="wide", initial_sidebar_state="collapsed")
theme.inject()


def _header() -> None:
    runs = list_runs()
    brand_col, pick_col, action_col = st.columns([3.7, 5.0, 1.6], gap="medium", vertical_alignment="bottom")
    with brand_col:
        theme.brand()
    with pick_col:
        if runs:
            ids = [r["run_id"] for r in runs]
            by_id = {r["run_id"]: r for r in runs}
            current = active_run_id()
            chosen = st.selectbox(
                "正在上课的笔记",
                options=ids,
                index=ids.index(current) if current in ids else 0,
                format_func=lambda rid: run_label(by_id[rid]),
                key="run_picker",
                help="✓ 已完成 · … 处理中 · ! 没成功。按最近处理时间排序。",
            )
            if chosen != current:
                select_run(chosen)
        else:
            st.caption("还没有笔记。点右边「＋ 新视频」处理第一节。")
    with action_col:
        if st.button("＋ 新视频", type="primary", use_container_width=True, key="new_video_btn", help="处理新视频：链接或本地文件。"):
            panels.new_run_dialog()


def main() -> None:
    _header()
    listen_tab, me_tab = st.tabs(["听课", "设置"])
    with listen_tab:
        listen.render()
    with me_tab:
        me.render()


if __name__ == "__main__":
    main()