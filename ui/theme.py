"""One visual system for every view: tokens, scoped note styles, small helpers.

Streamlit cannot wrap widgets in a hand-written ``<div>``, so cards are real
``st.container(border=True, key=...)`` blocks and the CSS targets the
``st-key-<key>`` class Streamlit puts on them. That keeps the note's Markdown
intact — wrapping it in raw HTML would stop code fences from rendering.
"""

from __future__ import annotations

import html

import streamlit as st

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Noto+Serif+SC:wght@500;700;900&family=Noto+Sans+SC:wght@400;500;700&display=swap');
:root{
  --ink:#18201e; --muted:#6b756f; --paper:#f6f2e9; --card:#fffdf7; --line:#e2dccd;
  --accent:#c74b2d; --teal:#116b63; --radius:16px;
}
.stApp{ background:radial-gradient(circle at 12% 0%, #fffaf0 0, #f6f2e9 48%, #efe9dd 100%); color:var(--ink); }
html, body, [class*="css"]{ font-family:'Noto Sans SC', system-ui, sans-serif; }
h1,h2,h3,h4{ font-family:'Noto Serif SC', serif; letter-spacing:-.02em; }
[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"]{ display:none; }
.stAppDeployButton{ display:none; }
.block-container{ padding-top:1.3rem; padding-bottom:3rem; max-width:1500px; }
div[data-testid="stSelectbox"] label p{ font-weight:700; color:var(--ink); }

/* 顶部任务导航 */
div[data-testid="stTabs"] div[data-baseweb="tab-list"]{ gap:.4rem; border-bottom:1px solid var(--line); }
div[data-testid="stTabs"] button[data-baseweb="tab"]{
  font-size:1.02rem; font-weight:700; padding:.5rem 1.15rem; border-radius:999px; color:var(--muted);
}
div[data-testid="stTabs"] button[data-baseweb="tab"][aria-selected="true"]{ color:var(--accent); background:#fff1e6; }
div[data-testid="stTabs"] div[data-baseweb="tab-highlight"]{ display:none; }

/* 卡片：所有带边框的容器用同一套圆角、描边、投影 */
div[data-testid="stVerticalBlockBorderWrapper"]{
  border:1px solid var(--line); border-radius:var(--radius); background:var(--card);
  box-shadow:0 10px 28px rgba(64,50,30,.05); padding:.2rem .2rem;
}

/* 笔记排版：只在笔记容器内生效，不影响其它 Markdown */
.st-key-note img{ max-width:100%; border-radius:12px; border:1px solid var(--line); margin:.5rem 0 .3rem; }
.st-key-note a.ts{ color:var(--accent); font-weight:700; text-decoration:none; border-bottom:1px dashed var(--accent); }
.st-key-note a.ts:hover{ background:#fff0e8; }
.st-key-note pre{ background:#17211f; color:#edf5ef; border-radius:12px; padding:1rem; overflow:auto; }
.st-key-note code{ font-family:ui-monospace, SFMono-Regular, Consolas, monospace; }
.st-key-note blockquote{ border-left:3px solid var(--accent); color:var(--muted); background:#fff8ef; padding:.7rem 1rem; border-radius:0 10px 10px 0; }
.st-key-note h2{ margin-top:1.7rem; }
.st-key-note h3{ margin-top:1.2rem; }
.st-key-note hr{ border:none; border-top:1px solid var(--line); margin:1.4rem 0; }

/* 练习卡：整块可点，不用折叠面板藏起来 */
.st-key-practice-card textarea, .st-key-practice-page textarea{ font-family:ui-monospace, SFMono-Regular, Consolas, monospace; }

.badge{ display:inline-block; padding:.22rem .62rem; border-radius:999px; font-size:.74rem; font-weight:700;
  margin:0 .35rem .35rem 0; border:1px solid var(--line); background:var(--card); }
.badge-ok{ color:var(--teal); border-color:#b8d7cf; background:#edf8f3; }
.badge-warn{ color:#9a5b16; border-color:#ead0a4; background:#fff7e8; }
.badge-bad{ color:#9b2c1d; border-color:#e8b6ab; background:#fff0ec; }
.hero-kicker{ color:var(--accent); font-weight:700; letter-spacing:.16em; font-size:.78rem; text-transform:uppercase; }
.muted{ color:var(--muted); }
.brand{ font-family:'Noto Serif SC', serif; font-size:1.28rem; font-weight:900; line-height:1.25; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.brand small{ display:block; font-family:'Noto Sans SC', sans-serif; font-size:.8rem; font-weight:500; color:var(--muted); letter-spacing:.04em; }
.hero{ padding:2.2rem 2.4rem; border:1px solid var(--line); border-radius:22px;
  background:linear-gradient(135deg,rgba(255,253,247,.95),rgba(246,242,233,.88)); box-shadow:0 18px 50px rgba(64,50,30,.07); }
.hero h1{ font-size:2.7rem; line-height:1.1; margin:.6rem 0 .8rem; }
.hero p{ color:var(--muted); font-size:1rem; max-width:64ch; line-height:1.8; }
.stButton > button{ border-radius:999px; border:1px solid var(--line); background:var(--card); color:var(--ink); }
.stButton > button:hover{ border-color:var(--accent); color:var(--accent); }
[data-testid="stChatMessage"]{ background:var(--card); border:1px solid var(--line); border-radius:14px; }
</style>
"""


def inject() -> None:
    st.markdown(CSS, unsafe_allow_html=True)


def badge(label: str, ok: bool, detail: str = "") -> str:
    cls = "badge-ok" if ok else "badge-warn"
    return f'<span class="badge {cls}" title="{html.escape(detail)}">{html.escape(label)}</span>'


def brand() -> None:
    st.markdown('<div class="brand">◐ ClassMate<small>课伴 · 把一节课写成你的笔记</small></div>', unsafe_allow_html=True)
