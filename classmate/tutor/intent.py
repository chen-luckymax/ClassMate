"""Deterministic intent classification for desktop chat turns.

Rules first; a configured small model may only be consulted when the rules
leave the turn ambiguous. Each turn is one of ``study`` (course content
question), ``meta`` (asking about the current run state), ``action``
(operating the desktop) or ``chat`` (small talk). Unsupported action phrases
resolve to ``None`` from :func:`describe_action` so the desktop layer can
refuse honestly.
"""

from __future__ import annotations

import re
from typing import Any

INTENTS: tuple[str, ...] = ("study", "meta", "action", "chat")

# Focus duration bounds spoken aloud by the desktop layer.
MIN_FOCUS_MINUTES = 1
MAX_FOCUS_MINUTES = 180
DEFAULT_FOCUS_MINUTES = 25

# Question / demonstrative words that point at the current run instead of a
# course concept. A bare question word is not enough: it has to pair with a
# run-state term (see ``_META_STATE_TERMS``) so ordinary study questions stay
# ``study``.
_META_QUESTION_WORDS: tuple[str, ...] = (
    "什么",
    "啥",
    "哪",
    "哪里",
    "哪儿",
    "多少",
    "多久",
    "多长",
    "几分",
    "第几分钟",
    "what",
    "which",
    "where",
    "who",
)

# Fixed phrases that merely contain a question-word substring ("为什么"
# contains "什么"). Strip them before looking for a meta question word.
_META_QUESTION_STRIP: tuple[str, ...] = ("为什么", "怎么样", "什么时候")

# Run-state terms: the course/section/video/playhead the learner asks about.
# Keep these specific (e.g. "在看" / "这节" / "什么课", not bare "看"/"课"/
# "节"/"现在"/"内容") so an ordinary content question that happens to mention
# the lesson cannot be captured as a state question.
_META_STATE_TERMS: tuple[str, ...] = (
    "在看",
    "在听",
    "在学",
    "这节",
    "这节课",
    "这门课",
    "这个视频",
    "这视频",
    "视频",
    "课程",
    "讲到",
    "播到",
    "看到",
    "听到",
    "播放",
    "进度",
    "分钟",
    "第几分",
    "多久",
    "多长",
    "地方",
    "位置",
    "标题",
    "名字",
    "直播",
    "哪了",
    "第几",
    "啥课",
    "什么课",
    "哪节课",
    "哪一节",
    "哪一集",
    "第几集",
    "watching",
    "course",
)

# Note-taking phrases are action intent but have no executable handler yet.
_NOTE_PATTERNS: tuple[str, ...] = ("记一下", "记笔记", "打开笔记", "写笔记", "打开笔记本")

_CHAT_PATTERNS: tuple[str, ...] = (
    "你好",
    "嗨",
    "在吗",
    "在不在",
    "在听吗",
    # Voice/chat presence checks: the learner is making sure 小页 heard them,
    # not asking about the lesson note.
    "听得到",
    "听得见",
    "能听到",
    "能听见",
    "听到我说话",
    "听见我说话",
    "听不听得到",
    "有在听吗",
    "谢谢",
    "晚安",
    "再见",
    "你是谁",
    "你真可爱",
    "讲个笑话",
    "今天天气怎么样",
    "加油",
    "我累了",
    # Social / playful asks should never be routed to the course-note tutor
    # just because they do not mention a study keyword.
    "表演",
    "才艺",
    "唱首歌",
    "唱个歌",
    "唱一首",
    "跳个舞",
    "讲个故事",
    "夸夸我",
    "卖个萌",
    "撒个娇",
    "逗逗我",
    "逗我",
    "整活",
    "来个节目",
    "你会什么",
    "你会干嘛",
    "你能干嘛",
    "你能做什么",
    "你会干什么",
)

# Short wake-words / conversational statements. Checked after study-weak cues
# so "我只是想问这个怎么用" still routes to study, while a bare "小页小页" or
# "我只是教一下你并没有干什么" gets a short chat reply instead of a note dump.
_WAKE_WORDS: tuple[str, ...] = (
    "小页",
    "小页小页",
    "小夜",
    "小夜小夜",
    "小叶",
    "小叶小叶",
)

_CHAT_STATEMENT_PATTERNS: tuple[str, ...] = (
    "我只是",
    "我刚才",
    "并没有",
    "没干什么",
    "没干嘛",
    "不是那个意思",
    "误会",
    "想多了",
    "别讲笔记",
    "别背笔记",
    "别老讲",
    "别只顾着",
    "不用讲笔记",
    "没让你讲",
    "谁让你讲",
    "别念了",
    "别讲了",
    "别说了",
    "停一下",
    "先停",
    "你在干嘛",
    "你在干什么",
    "你干嘛",
    "你干什么",
    "你干啥",
    "听不懂",
    "没听懂",
    "看不懂",
    "没看懂",
    "有点懵",
    "好懵",
    "好困",
    "困了",
    "有点累",
    "好累",
    "好饿",
    "饿了",
    "好无聊",
    "无聊死了",
    "好烦",
    "烦死",
    "崩溃了",
    "服了",
    "无语",
    "笑死",
    "哈哈",
    "什么鬼",
    "好吧",
    "行吧",
    "随便聊聊",
    "聊聊天",
    "陪我聊",
)

# Strong topical / content-question terms force a study turn even when the
# sentence also names the current course or contains a question word.
_STUDY_STRONG: tuple[str, ...] = (
    "这段",
    "这一段",
    "这一句",
    "这行",
    "代码",
    "函数",
    "字幕",
    "报错",
    "题目",
    "定义",
    "语法",
    "变量",
    "循环",
    "异常",
    "片段",
    "概念",
    "原理",
    "公式",
    "用法",
    "意思",
    "区别",
    "作用",
    "逻辑",
    "原因",
    "机制",
    "步骤",
    "流程",
    "算法",
    "结构",
    "内容",
    "作业",
    "习题",
    "考试",
    "重点",
    "难点",
    "为什么",
    "怎么理解",
    "怎么回事",
    "有什么用",
    "什么用",
)

# Generic question words alone do not outrank small talk (e.g. weather).
_STUDY_WEAK: tuple[str, ...] = (
    "为什么",
    "怎么",
    "什么是",
    "解释",
    "第几分钟",
)

_MINUTE_RE = re.compile(r"(-?\d{1,3})\s*分钟")


def _normalize(text: str) -> str:
    return re.sub(r"[?？!！，,。.~、\s]+", "", str(text or "").lower())


def _matches(patterns: tuple[str, ...], normalized: str) -> bool:
    return any(_normalize(pattern) in normalized for pattern in patterns)


def _is_meta_question(raw: str, normalized: str) -> bool:
    """Ask about the current run/playback session, not about course content.

    Content questions win: a question about a concept, code, definition or
    "why" stays ``study`` even when it names the video or lesson. Fixed phrases
    such as "为什么" are stripped before looking for a question word so their
    "什么" substring cannot pair with a state term.
    """
    lowered = raw.lower()
    if any(term in lowered for term in _STUDY_STRONG):
        return False
    question_text = normalized
    for phrase in _META_QUESTION_STRIP:
        question_text = question_text.replace(phrase, "")
    has_question = any(word in question_text for word in _META_QUESTION_WORDS)
    has_state = any(term in question_text for term in _META_STATE_TERMS)
    return has_question and has_state


def _focus_action(minutes: int) -> dict[str, Any]:
    minutes = int(minutes)
    return {
        "kind": "start_focus",
        "minutes": minutes,
        "label": f"开始专注 {minutes} 分钟",
        "confirm": f"要我开始 {minutes} 分钟专注吗？",
        "question": f"专注 {minutes} 分钟",
    }


def _refused_focus_action() -> dict[str, Any]:
    return {
        "kind": "start_focus",
        "minutes": None,
        "label": "专注时长超出范围",
        "confirm": "目前专注支持 1–180 分钟，要我先开 25 分钟吗？",
        "question": "专注时长超出范围",
        "duration_refused": True,
    }


def describe_action(text: str) -> dict[str, Any] | None:
    """Map an action sentence to an executable action, or ``None``.

    Returned dict: ``kind``, ``label``, ``confirm``, ``question`` and, for
    ``start_focus``, ``minutes`` (``None`` when the requested duration is
    outside the supported range). Out-of-range durations carry
    ``duration_refused`` so the desktop layer asks instead of silently
    starting a 25-minute session.
    """
    raw = str(text or "")
    lowered = raw.lower()

    if any(phrase in lowered for phrase in ("结束专注", "停止专注", "退出专注", "结束当前专注")):
        return {
            "kind": "stop_focus",
            "label": "结束专注",
            "confirm": "要我结束当前专注吗？",
            "question": "结束专注",
        }
    if any(phrase in lowered for phrase in ("关闭勿扰", "取消勿扰", "关掉勿扰")):
        return {
            "kind": "dnd_off",
            "label": "关闭勿扰",
            "confirm": "要我关闭勿扰吗？",
            "question": "关闭勿扰",
        }
    if any(phrase in lowered for phrase in ("开启勿扰", "打开勿扰", "启动勿扰", "开勿扰")):
        return {
            "kind": "dnd_on",
            "label": "开启勿扰",
            "confirm": "要我开启勿扰吗？",
            "question": "开启勿扰",
        }
    if any(phrase in lowered for phrase in ("打开网页", "打开网站", "打开课程", "打开链接")):
        return {
            "kind": "open_site",
            "label": "打开网页",
            "confirm": "要我打开网页吗？",
            "question": "打开网页",
        }

    minute_match = _MINUTE_RE.search(lowered)
    starts_focus = any(phrase in lowered for phrase in ("开始专注", "专注一下", "进入专注")) or (
        minute_match is not None and "专注" in lowered
    )
    if not starts_focus:
        return None

    if minute_match is None:
        return _focus_action(DEFAULT_FOCUS_MINUTES)
    minutes = int(minute_match.group(1))
    if MIN_FOCUS_MINUTES <= minutes <= MAX_FOCUS_MINUTES:
        return _focus_action(minutes)
    return _refused_focus_action()


def _llm_classify(text: str, settings: Any) -> str | None:
    """Ask the configured small model for one intent label.

    Returns ``None`` on any failure: unconfigured endpoint, timeout,
    exception or an unparseable reply. The caller then falls back to rules;
    the default for an ambiguous turn stays ``study``.
    """
    if settings is None or not bool(getattr(settings, "llm_configured", False)):
        return None
    try:
        from ..llm import get_shared_client

        client = get_shared_client(settings)
        prompt = (
            "把下面这句课堂对话归类为一种：study（问课程内容/知识点）、"
            "meta（问当前在看哪节课、播到哪、第几分钟等运行状态）、"
            "action（操作软件：专注、勿扰、打开网页等）、chat（寒暄闲聊）。\n"
            "只回一个英文单词，不要解释。\n"
            f"句子：{text}"
        )
        reply = client.chat(
            [
                {"role": "system", "content": "你是意图分类器。"},
                {"role": "user", "content": prompt},
            ],
            max_tokens=16,
            temperature=0.0,
            timeout=8.0,
            retries=0,
        )
        label = str(reply or "").strip().lower()
        for candidate in INTENTS:
            if candidate in label:
                return candidate
        return None
    except Exception:
        return None


def classify_intent(
    text: str,
    *,
    has_run: bool = True,
    settings: Any = None,
    allow_llm: bool = True,
) -> str:
    """Classify one chat turn into ``study``/``meta``/``action``/``chat``.

    ``settings`` may be the app ``Settings``; when the rules leave the turn
    ambiguous, a configured small model may break the tie. Any failure falls
    back to the rule result (default ``study``).
    """
    raw = str(text or "").strip()
    if not raw:
        return "study"
    normalized = _normalize(raw)

    if describe_action(raw) is not None or _matches(_NOTE_PATTERNS, normalized):
        return "action"
    if _is_meta_question(raw, normalized):
        return "meta"
    if any(keyword in raw for keyword in _STUDY_STRONG):
        return "study"
    if normalized in {_normalize(word) for word in _WAKE_WORDS}:
        return "chat"
    if _matches(_CHAT_PATTERNS, normalized):
        return "chat"
    if any(keyword in raw for keyword in _STUDY_WEAK):
        return "study"
    if _matches(_CHAT_STATEMENT_PATTERNS, normalized):
        return "chat"
    # A turn that opens by calling 小页, without any study cue above, is the
    # learner talking to the companion — not asking about the note. This
    # covers ASR variants like “小叶小叶，你吃饭了吗” beyond the fixed patterns.
    if normalized.startswith(tuple(sorted((_normalize(word) for word in _WAKE_WORDS), key=len, reverse=True))):
        return "chat"

    # Ambiguous turn: let the configured model break the tie, if any.
    # Interactive callers (desktop pet ask on the UI thread) pass allow_llm=False
    # so an ambiguous sentence never blocks the UI on an HTTP round-trip.
    if allow_llm and settings is not None:
        label = _llm_classify(raw, settings)
        if label:
            return label
    return "study"


def meta_answer(context: dict[str, Any]) -> str:
    """Answer a meta question from the current run context.

    ``context`` may carry ``has_run``, ``title``, ``section``, ``time``,
    ``live``, ``source`` and a ``watching`` snapshot (``title``,
    ``current_time``, ``playing``, ``has_video``, ``fresh``). With a run the
    answer follows the run state. With no run, a fresh watching frame that
    actually carried a video is reported honestly; otherwise it nudges the
    learner to open the webpage and never claims missing evidence or subtitles.
    """
    ctx = context if isinstance(context, dict) else {}
    if not bool(ctx.get("has_run", False)):
        watching = ctx.get("watching") if isinstance(ctx.get("watching"), dict) else {}
        fresh = bool(watching.get("fresh", False))
        has_video = bool(watching.get("has_video", False))
        if fresh and has_video:
            title = str(watching.get("title") or "").strip() or "这个视频"
            time = str(watching.get("time") or ctx.get("time") or "").strip()
            play_state = "正在播放" if watching.get("playing") else "已暂停"
            parts = [f"你正在看《{title}》"]
            if time:
                parts.append(f"，播放到 {time}")
            parts.append(f"，{play_state}。")
            return "".join(parts)
        return (
            "我这边还没收到浏览器扩展的实时播放状态，请确认已安装并启用扩展，"
            "或先打开课程网页，我就能跟着当前内容一起看了。"
        )

    title = str(ctx.get("title") or "").strip() or "当前课程"
    section = str(ctx.get("section") or "").strip()
    time = str(ctx.get("time") or "").strip()
    live = bool(ctx.get("live", False))

    parts = [f"你正在看《{title}》"]
    if section:
        parts.append(f"，小节「{section}」")
    if time:
        parts.append(f"，播放到 {time}")
    if live:
        parts.append("，正在跟播")
    return "".join(parts) + "。"


def source_label(intent: str) -> str:
    """Human-readable source label shown next to an answer."""
    if intent == "study":
        return "依据课程"
    if intent in {"meta", "action"}:
        return "当前状态"
    return "通用"
