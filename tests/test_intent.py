"""Intent classification rules, action duration parsing and LLM tie-break.

These tests cover the combination rule (question/demonstrative word paired
with a run-state term), the ordinary study questions that must stay ``study``,
the supported 1–180 minute focus range, and the silent rule fallback when the
optional model is unavailable or fails.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from classmate.tutor import intent
from classmate.tutor.intent import (
    INTENTS,
    classify_intent,
    describe_action,
    meta_answer,
    source_label,
)


# --------------------------------------------------------------------------- #
# meta: question word + run-state term
# --------------------------------------------------------------------------- #

META_VARIANTS: tuple[str, ...] = (
    "我在看啥",
    "这是啥课",
    "现在讲到什么地方了",
    "这视频讲的啥",
    "现在播到哪",
    "这节讲什么",
    "这视频多久",
    "现在第几分钟",
    "我在看什么",
    "这节讲到哪",
    "看的什么课",
    "现在多少分钟",
    "现在看到哪了",
    "what am i watching",
    "what is this course",
)

STUDY_COUNTEREXAMPLES: tuple[str, ...] = (
    "这段代码为什么报错",
    "函数是什么",
    "字幕里讲了什么",
    "这一行在干嘛",
    "变量怎么定义",
    "结构体 tag 是干嘛的",
    "channel 是什么",
    "这个题目怎么解",
    "循环里的变量是什么",
    "这段片段讲了什么",
    # Regression: "为什么" contains "什么" and broad state words must not turn
    # content questions into meta ("你正在看《…》，播放到…").
    "这个内容为什么这么讲",
    "现在讲的这个概念是什么",
    "这节课讲的是什么内容",
    "刚刚讲的是什么",
    "这门课的作业是什么",
    "这节课怎么理解",
)


def test_meta_variants_classify_as_meta() -> None:
    for text in META_VARIANTS:
        assert classify_intent(text) == "meta", text


@pytest.mark.parametrize("text", STUDY_COUNTEREXAMPLES)
def test_ordinary_study_questions_stay_study(text: str) -> None:
    # A plain learning question must not be pulled into meta just because it
    # names the current video or ends in a question word.
    assert classify_intent(text) == "study", text


def test_study_strong_token_outranks_meta_rule() -> None:
    # "这视频里的代码在干嘛" still talks about code, not run state.
    assert classify_intent("这视频里的代码在干嘛") == "study"


def test_action_and_chat_and_study_still_classify() -> None:
    for text in ("开始专注", "专注25分钟", "结束专注", "打开网页", "开启勿扰", "记一下", "记笔记"):
        assert classify_intent(text) == "action", text
    for text in ("你好", "谢谢", "讲个笑话", "晚安", "你是谁"):
        assert classify_intent(text) == "chat", text
    for text in ("这段代码为什么报错", "函数是什么", "字幕里讲了什么"):
        assert classify_intent(text) == "study", text


def test_empty_and_whitespace_default_study() -> None:
    assert classify_intent("") == "study"
    assert classify_intent("   ") == "study"
    assert classify_intent("随便说点什么") == "study"


def test_allow_llm_false_never_blocks_on_model(monkeypatch: pytest.MonkeyPatch) -> None:
    # The desktop UI thread calls classify_intent with allow_llm=False so an
    # ambiguous phrase cannot freeze the chat box for the LLM timeout.
    settings = SimpleNamespace(llm_configured=True)

    def _boom(*args: object, **kwargs: object) -> str:
        raise AssertionError("rule-only path must not call the model")

    monkeypatch.setattr(intent, "_llm_classify", _boom)
    assert classify_intent("这现在算什么情况", settings=settings, allow_llm=False) == "study"


# --------------------------------------------------------------------------- #
# describe_action: focus duration range
# --------------------------------------------------------------------------- #


def test_start_focus_carries_requested_minutes() -> None:
    action = describe_action("开始专注45分钟")
    assert action["kind"] == "start_focus"
    assert action["minutes"] == 45
    assert "45" in action["label"]
    assert "45 分钟" in action["confirm"]
    assert action["question"] == "专注 45 分钟"

    bare = describe_action("开始专注")
    assert bare["minutes"] == intent.DEFAULT_FOCUS_MINUTES
    assert "25" in bare["label"]

    short = describe_action("专注一下10分钟")
    assert short["minutes"] == 10


@pytest.mark.parametrize("text", ("开始专注200分钟", "开始专注0分钟", "开始专注181分钟", "开始专注-5分钟"))
def test_out_of_range_duration_is_refused_not_executed(text: str) -> None:
    action = describe_action(text)
    assert action["kind"] == "start_focus"
    assert action["minutes"] is None
    assert action["duration_refused"] is True
    assert "1–180" in action["confirm"]
    # No silent 25-minute session: the refusal is the only promise made.
    assert "25 分钟专注" not in action["confirm"]


def test_supported_handlers_unchanged() -> None:
    assert describe_action("结束专注")["kind"] == "stop_focus"
    assert describe_action("打开网页")["kind"] == "open_site"
    assert describe_action("开启勿扰")["kind"] == "dnd_on"
    assert describe_action("关闭勿扰")["kind"] == "dnd_off"
    for text in ("记一下", "记笔记", "打开笔记", "随便聊聊"):
        assert describe_action(text) is None


# --------------------------------------------------------------------------- #
# LLM tie-break: configured model may break the tie; failures fall back
# --------------------------------------------------------------------------- #


class _FakeClient:
    reply = "study"

    def __init__(self, settings: object) -> None:
        self.settings = settings

    def chat(self, messages: list[dict[str, object]], **kwargs: object) -> str:
        return self.reply


def test_model_tie_break_wins_when_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    import classmate.llm as llm_module

    monkeypatch.setattr(llm_module, "OpenAICompatibleClient", _FakeClient)

    settings = SimpleNamespace(llm_configured=True)
    _FakeClient.reply = "meta"
    assert classify_intent("这现在算什么情况", settings=settings) == "meta"

    _FakeClient.reply = "chat"
    assert classify_intent("今天有点累", settings=settings) == "chat"


def test_model_failure_falls_back_to_rule_study(monkeypatch: pytest.MonkeyPatch) -> None:
    import classmate.llm as llm_module

    class _BrokenClient:
        def __init__(self, settings: object) -> None:
            raise RuntimeError("endpoint down")

        def chat(self, messages: list[dict[str, object]], **kwargs: object) -> str:
            return ""

    monkeypatch.setattr(llm_module, "OpenAICompatibleClient", _BrokenClient)
    settings = SimpleNamespace(llm_configured=True)
    # Any exception must stay silent and default to study.
    assert classify_intent("随便说点什么", settings=settings) == "study"


def test_unconfigured_settings_skip_model_call() -> None:
    settings = SimpleNamespace(llm_configured=False)
    assert classify_intent("随便说点什么", settings=settings) == "study"


# --------------------------------------------------------------------------- #
# meta answer + source label
# --------------------------------------------------------------------------- #


def test_meta_answer_with_and_without_run() -> None:
    no_run = meta_answer({"has_run": False})
    assert "网页" in no_run

    with_run = meta_answer(
        {"has_run": True, "title": "Go 入门", "section": "并发", "time": "03:12", "live": True}
    )
    assert "《Go 入门》" in with_run
    assert "并发" in with_run
    assert "03:12" in with_run
    assert "跟播" in with_run

    plain = meta_answer({"has_run": True, "title": "算法"})
    assert "《算法》" in plain
    assert "证据" not in plain and "字幕" not in plain


def test_meta_answer_fresh_watching_video_reports_state() -> None:
    answer = meta_answer(
        {
            "has_run": False,
            "watching": {
                "title": "海风里的图腾",
                "current_time": 60.0,
                "time": "01:00",
                "playing": True,
                "has_video": True,
                "fresh": True,
            },
        }
    )
    assert "《海风里的图腾》" in answer
    assert "01:00" in answer
    assert "正在播放" in answer

    paused = meta_answer(
        {
            "has_run": False,
            "watching": {
                "title": "海风里的图腾",
                "current_time": 33.0,
                "time": "00:33",
                "playing": False,
                "has_video": True,
                "fresh": True,
            },
        }
    )
    assert "已暂停" in paused
    assert "正在播放" not in paused


def test_meta_answer_missing_watching_title_uses_fallback() -> None:
    answer = meta_answer(
        {
            "has_run": False,
            "watching": {"title": "", "current_time": 5.0, "time": "00:05",
                         "playing": True, "has_video": True, "fresh": True},
        }
    )
    assert "《这个视频》" in answer


def test_meta_answer_no_or_stale_watching_is_honest() -> None:
    # No watching frame at all: honest nudge, keeps "网页", claims no evidence.
    no_watch = meta_answer({"has_run": False})
    assert "网页" in no_watch
    assert "扩展" in no_watch
    assert "证据" not in no_watch and "字幕" not in no_watch

    # Stale watching past the 20s window falls back to the same prompt.
    stale = meta_answer(
        {
            "has_run": False,
            "watching": {"title": "过期视频", "current_time": 10.0, "time": "00:10",
                         "playing": True, "has_video": True, "fresh": False},
        }
    )
    assert "网页" in stale
    assert "过期视频" not in stale

    # has_video=false (text note) must not be reported as a watched video.
    text_note = meta_answer(
        {
            "has_run": False,
            "watching": {"title": "图文笔记", "current_time": 0.0, "time": "00:00",
                         "playing": False, "has_video": False, "fresh": True},
        }
    )
    assert "网页" in text_note
    assert "图文笔记" not in text_note


def test_source_label() -> None:
    assert source_label("study") == "依据课程"
    assert source_label("meta") == "当前状态"
    assert source_label("action") == "当前状态"
    assert source_label("chat") == "通用"
    assert source_label("unknown") == "通用"
    assert set(INTENTS) == {"study", "meta", "action", "chat"}
