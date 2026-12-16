"""One visual system for every view: tokens, scoped note styles, small helpers.

Streamlit cannot wrap widgets in a hand-written ``<div>``, so cards are real
``st.container(border=True, key=...)`` blocks and the CSS targets the
``st-key-<key>`` class Streamlit puts on them.
"""

from __future__ import annotations

import base64
import html
from pathlib import Path

import streamlit as st

ICON_PATH = Path(__file__).resolve().parent.parent / "assets" / "classmate.png"


def icon_bytes() -> bytes:
    try:
        return ICON_PATH.read_bytes()
    except OSError:
        return b""


def icon_data_uri() -> str:
    """Inline data URL so the tab icon updates at once and never falls back to Streamlit's logo."""
    raw = icon_bytes()
    if not raw:
        return "◐"
    return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Noto+Serif+SC:wght@600;700;900&family=Noto+Sans+SC:wght@400;500;700&display=swap');
:root{
  --ink:#1d2421; --muted:#6d756f; --paper:#f6f2e9; --card:#fffdf8; --line:#e4dccd;
  --accent:#bf5231; --accent-soft:#fdeee4; --teal:#116b63; --radius:14px;
}
/* 隐藏 Streamlit 原生顶栏、工具栏和三点菜单：它们会盖住自定义顶部，也藏着半残的选项。 */
header[data-testid="stHeader"], [data-testid="stToolbar"], [data-testid="stToolbarActions"],
[data-testid="stDecoration"], [data-testid="stStatusWidget"], [data-testid="stAppDeployButton"],
.stAppDeployButton, #MainMenu, footer{ display:none !important; }

.stApp{ background:linear-gradient(180deg,#fbf8f1 0,#f6f2e9 46%,#f1ece1 100%); color:var(--ink); }
html, body, [class*="css"]{ font-family:'Noto Sans SC', 'Microsoft YaHei UI', system-ui, sans-serif; }
h1,h2,h3,h4{ font-family:'Noto Serif SC', 'Noto Sans SC', serif; letter-spacing:-.01em; color:var(--ink); }
[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"]{ display:none; }
.block-container{ padding-top:1.15rem !important; padding-bottom:3rem; max-width:1480px; }
[data-testid="stVerticalBlock"]{ gap:.65rem; }

/* 品牌与顶部 */
.brand{ display:flex; align-items:center; gap:.6rem; font-family:'Noto Serif SC', serif; font-size:1.34rem; font-weight:900; line-height:1.2; white-space:nowrap; overflow:hidden; padding-bottom:.35rem; }
.brand-mark{ width:2.5rem; height:2.5rem; display:block; flex:none; border-radius:50%; box-shadow:0 4px 12px rgba(28,30,35,.18); }
.brand-copy{ min-width:0; }
.brand small{ display:block; font-family:'Noto Sans SC', sans-serif; font-size:.76rem; font-weight:500; color:var(--muted); letter-spacing:.02em; margin-top:.12rem; }
div[data-testid="stSelectbox"] label p{ font-weight:700; color:var(--ink); font-size:.86rem; }
div[data-testid="stSelectbox"] > div > div{ border-radius:11px; background:var(--card); border-color:var(--line); }

/* 顶部任务导航 */
div[data-testid="stTabs"] div[data-baseweb="tab-list"]{ gap:.35rem; border-bottom:1px solid var(--line); margin-top:.4rem; }
div[data-testid="stTabs"] button[data-baseweb="tab"]{
  font-size:.98rem; font-weight:700; padding:.45rem 1.05rem; border-radius:999px; color:var(--muted);
}
div[data-testid="stTabs"] button[data-baseweb="tab"][aria-selected="true"]{ color:var(--accent); background:var(--accent-soft); }
div[data-testid="stTabs"] div[data-baseweb="tab-highlight"]{ display:none; }
div[data-testid="stTabs"] div[data-baseweb="tab-border"]{ display:none; }

/* 卡片 */
div[data-testid="stVerticalBlockBorderWrapper"]{
  border:1px solid var(--line); border-radius:var(--radius); background:var(--card);
  box-shadow:0 6px 22px rgba(64,50,30,.04);
}
.st-key-studio, .st-key-toc, .st-key-note, .st-key-assistant{ padding:.95rem 1.05rem; }
.st-key-studio [data-testid="stVerticalBlock"], .st-key-toc [data-testid="stVerticalBlock"],
.st-key-note [data-testid="stVerticalBlock"], .st-key-assistant [data-testid="stVerticalBlock"]{ gap:.5rem; }

/* 运行标题行 */
.run-head{ display:flex; align-items:flex-end; justify-content:space-between; gap:1rem; margin:.2rem 0 .95rem; flex-wrap:wrap; }
.run-head h2{ font-size:1.62rem; margin:.15rem 0 0; line-height:1.28; }
.run-head-badges{ display:flex; align-items:center; gap:.3rem; padding-bottom:.25rem; }
.hero-kicker{ color:var(--accent); font-weight:700; letter-spacing:.12em; font-size:.74rem; }
.muted{ color:var(--muted); }
.badge{ display:inline-block; padding:.2rem .58rem; border-radius:999px; font-size:.73rem; font-weight:700;
  margin:0 .25rem .2rem 0; border:1px solid var(--line); background:var(--card); white-space:nowrap; }
.badge-ok{ color:var(--teal); border-color:#b8d7cf; background:#edf8f3; }
.badge-warn{ color:#9a5b16; border-color:#ead0a4; background:#fff7e8; }
.badge-bad{ color:#9b2c1d; border-color:#e8b6ab; background:#fff0ec; }
.hero{ padding:2.1rem 2.3rem; border:1px solid var(--line); border-radius:20px;
  background:linear-gradient(135deg,rgba(255,253,247,.96),rgba(246,242,233,.9)); box-shadow:0 14px 40px rgba(64,50,30,.06); }
.hero h1{ font-size:2.45rem; line-height:1.18; margin:.55rem 0 .75rem; }
.hero p{ color:var(--muted); font-size:1rem; max-width:64ch; line-height:1.8; }

/* 按钮基础 */
.stButton button{ border-radius:10px; border:1px solid var(--line); background:var(--card); color:var(--ink); font-weight:600; }
.stButton button:hover{ border-color:var(--accent); color:var(--accent); }
.stButton button[kind="primary"]{ background:var(--accent); border-color:var(--accent); color:#fff; }
.stButton button[kind="primary"]:hover{ background:#a84428; border-color:#a84428; color:#fff; }
button[data-testid="stBaseButton-primaryFormSubmit"]{ background:var(--accent) !important; border-color:var(--accent) !important; color:#fff !important; border-radius:10px; font-weight:600; }
button[data-testid="stBaseButton-primaryFormSubmit"]:hover{ background:#a84428 !important; border-color:#a84428 !important; }
.stButton button:disabled{ opacity:.45; }

/* 左侧：视频 + 课伴入口 + 目录 */
.st-key-studio iframe{ border-radius:12px; }
.st-key-studio .stButton button[kind="primary"]{ padding:.7rem 1rem; font-size:1rem; box-shadow:0 6px 16px rgba(191,82,49,.22); }
.st-key-studio .stButton button[kind="secondary"]{ border-color:var(--line); background:transparent; color:var(--muted); font-size:.84rem; font-weight:500; }
.st-key-studio .stButton button[kind="secondary"]:hover{ color:var(--accent); border-color:var(--line); background:#fbf7ee; }
.st-key-toc .stButton button{ justify-content:flex-start; text-align:left; border-radius:10px; padding:.42rem .7rem; font-size:.9rem; font-weight:600; min-height:2.35rem; }
.st-key-toc .stButton button p, .st-key-toc .stButton button div{ text-align:left; }
.st-key-toc .stButton button > div{ width:100%; margin:0; justify-content:flex-start; }
.st-key-toc .stButton button[kind="primary"]{ background:var(--accent-soft); color:#a54325; border-color:#f0c9b7; box-shadow:none; }
.st-key-toc .stButton button[kind="secondary"]{ background:transparent; border-color:transparent; color:var(--ink); font-weight:500; }
.st-key-toc .stButton button[kind="secondary"]:hover{ background:#f7f1e6; border-color:var(--line); color:var(--ink); }

/* 笔记 */
.note-title{ font-family:'Noto Serif SC', serif; font-size:1.32rem; font-weight:800; line-height:1.25; margin-bottom:.35rem; }
.st-key-note [data-testid="stCaptionContainer"]{ margin-top:0; line-height:1.4; }
.st-key-note a.ts{ color:var(--accent); font-weight:700; text-decoration:none; border-bottom:1px dashed var(--accent); }
.st-key-note a.ts:hover{ background:#fff0e8; }
.st-key-note p{ line-height:1.85; }
.st-key-note h2{ font-size:1.38rem; margin:.35rem 0 .65rem; line-height:1.35; }
.st-key-note h3{ font-size:1.1rem; margin:.95rem 0 .4rem; }
.st-key-note ul, .st-key-note ol{ line-height:1.85; padding-left:1.35rem; }
.st-key-note img{ max-width:100%; border-radius:10px; border:1px solid var(--line); margin:.35rem 0 .2rem; }
.st-key-note pre{ background:#18211f; color:#edf5ef; border-radius:11px; padding:.9rem 1rem; overflow:auto; font-size:.88rem; }
.st-key-note pre code{ background:transparent; color:inherit; padding:0; font-size:inherit; }
.st-key-note code{ font-family:ui-monospace, SFMono-Regular, Consolas, monospace; background:#f3ede2; color:#9a3c21; padding:.08rem .32rem; border-radius:5px; font-size:.9em; }
.st-key-note blockquote{ border-left:3px solid var(--accent); color:#5d655f; background:#fbf5ea; padding:.65rem .95rem; border-radius:0 9px 9px 0; margin:.6rem 0; }
.st-key-note hr{ border:none; border-top:1px solid var(--line); margin:1.1rem 0; }
.st-key-note textarea{ font-family:ui-monospace, SFMono-Regular, Consolas, monospace; font-size:.9rem; background:#fbf8f2; border-radius:10px; }
.practice-head{ margin-top:1rem; padding-top:.85rem; border-top:1px dashed var(--line); font-weight:800; font-size:1.02rem; color:var(--accent); }
.block-indicator{ text-align:center; color:var(--muted); font-size:.88rem; line-height:2.35; white-space:nowrap; font-variant-numeric:tabular-nums; }

/* 课伴面板 */
.st-key-assistant .stButton button{ border-radius:9px; font-size:.85rem; padding:.32rem .55rem; min-height:2.1rem; }
.st-key-assistant .stButton button[kind="primary"]{ background:var(--accent); }
.st-key-assistant .stButton button[kind="secondary"]{ background:#fbf8f2; border-color:var(--line); font-weight:500; }
.st-key-assistant .stButton button[kind="secondary"]:hover{ background:var(--accent-soft); border-color:#f0c9b7; color:#a54325; }
.st-key-assistant [data-testid="stChatMessage"]{ padding:.45rem .65rem; border-radius:11px; border:1px solid var(--line); background:#fffefb; font-size:.92rem; }
.st-key-assistant [data-testid="stChatMessage"] p{ line-height:1.7; margin:.15rem 0; }
.st-key-assistant [data-testid="stChatMessage"]:has([data-testid="chatAvatarIcon-user"]){ background:#f8f1e4; }
.st-key-assistant textarea, .st-key-assistant input{ font-size:.9rem; border-radius:9px; }
.st-key-assistant [data-testid="stAudioInput"]{ margin-top:.1rem; }
.assistant-divider{ height:1px; background:var(--line); margin:.3rem 0 .2rem; }
.st-key-assistant [data-testid="stExpander"] summary p{ font-size:.84rem; }
div[data-testid="stPopover"] button{ border-radius:10px; font-size:.88rem; }
[data-testid="stChatMessage"]{ border-radius:12px; }
</style>
"""


def inject() -> None:
    st.markdown(CSS, unsafe_allow_html=True)


def badge(label: str, ok: bool, detail: str = "") -> str:
    cls = "badge-ok" if ok else "badge-warn"
    return f'<span class="badge {cls}" title="{html.escape(detail)}">{html.escape(label)}</span>'


def brand() -> None:
    uri = icon_data_uri()
    mark = f'<img class="brand-mark" src="{uri}" alt="" />' if uri.startswith("data:") else '<span class="brand-mark">◐</span>'
    st.markdown(
        f'<div class="brand">{mark}<span class="brand-copy">ClassMate<small>课伴 · 陪你一起上课</small></span></div>',
        unsafe_allow_html=True,
    )