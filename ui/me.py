"""我的：能力状态、画像、规则、桌面助手、空间清理。

Everything that configures the system rather than teaching with it. Keeping it
on its own page is what lets the listening page stay a reading page.
"""

from __future__ import annotations

import streamlit as st

from . import panels


def render() -> None:
    st.markdown("### 我的")
    st.caption("这里改的是课伴怎么理解你、怎么工作；笔记本身在“听课”里。")
    left, right = st.columns(2, gap="large")
    with left:
        with st.container(border=True):
            st.markdown("#### 能力与环境")
            panels.capability_status()
        with st.container(border=True):
            st.markdown("#### 我理解的你 · 笔记偏好")
            panels.archive_panel()
        with st.container(border=True):
            st.markdown("#### 桌面助手 · 全局热键")
            panels.desktop_assistant_panel()
    with right:
        with st.container(border=True):
            st.markdown("#### 学习者画像 / learner.json")
            panels.profile_editor()
        with st.container(border=True):
            st.markdown("#### 空间清理 · 不碰笔记")
            panels.maintenance_panel()
        st.caption("关闭浏览器标签不会可靠地杀掉本地进程；请用 stop.bat 或关闭启动窗口。")
