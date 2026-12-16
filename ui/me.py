"""设置：只放用户真会改的东西。

听课页负责学习；这里放桌面课伴、笔记偏好、能力状态和空间清理。原始 JSON
画像不再 expose 给用户：画像由练习和问答自动积累，不需要每个人手写 JSON。
"""

from __future__ import annotations

import streamlit as st

from . import panels


def render() -> None:
    st.markdown("### 设置")
    st.caption("把课伴调成顺手的样子；上课、笔记和练习都在「听课」里。")
    left, right = st.columns([1.35, 1.0], gap="large")
    with left:
        with st.container(border=True):
            st.markdown("#### 桌面课伴 · 悬浮球")
            panels.desktop_assistant_panel()
        with st.container(border=True):
            st.markdown("#### 我理解的你 · 笔记偏好")
            panels.archive_panel()
    with right:
        with st.container(border=True):
            st.markdown("#### 能力状态")
            panels.capability_status()
        with st.expander("空间清理", expanded=False):
            panels.maintenance_panel()