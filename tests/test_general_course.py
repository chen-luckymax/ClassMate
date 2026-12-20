"""Non-Go general course scenario: subject-neutral prompts, text exercises, quiz terms."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from classmate.archive import Archive
from classmate.config import Settings
from classmate.critic import Critic
from classmate.exercises import extract_exercises
from classmate.models import SectionDraft, SectionSpec
from classmate.practice import PracticeGrader
from classmate.prompts import GENERAL_EXERCISE_SYNTH_SYSTEM, OPEN_EXERCISE_GRADE_SYSTEM
from classmate.scenarios import GENERAL
from classmate.structured_quiz import _valid_token, build_note_questions
from classmate.teacher import Teacher

GENERAL_NOTE = """# 管理会计入门

一句话：分清固定成本和变动成本，会用高低点法。

## 1. 成本按性态分类

固定成本总额在相关范围内不变；`变动成本` 随业务量正比例变化；`混合成本` 两者都有。判断时先看总额再看单位成本。

## 2. 混合成本分解

把混合成本拆开常用 `高低点法`：取业务量最高和最低两期，先算单位变动成本，再代入求固定成本。

## 易错点

- 把单位固定成本当成固定不变 → 产量增加时其实会下降 → 算单位成本先分清总额和单位额。

## 练习

题目：某产品售价 80 元，单位变动成本 50 元，月固定成本 3 万元，求盈亏平衡点销量。
参考答案：单位 `贡献毛益` 为 30 元，盈亏平衡点销量 = 30000 ÷ 30 = 1000 件。
评分要点：写出单位贡献毛益 30 元；用固定成本除以单位贡献毛益得到 1000 件。
"""


class FakeLLM:
    available = staticmethod(lambda: True)

    def __init__(self, reply: str = '{"verdict":"correct","feedback":"要点答对了。","error_kind":"","cause":""}') -> None:
        self.reply = reply
        self.messages: list[list[dict[str, Any]]] = []

    def chat(self, messages, **_kwargs) -> str:
        self.messages.append(messages)
        return self.reply

    def close(self) -> None:
        return None


class FakeProfile:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def add_pitfall(self, error: str, cause: str = "") -> dict:
        self.calls.append((error, cause))
        return {}


class RecordingTeacher:
    def __init__(self, raw: str) -> None:
        self.raw = raw
        self.calls: list[dict[str, Any]] = []

    def grade_exercise(self, **kwargs: Any) -> str:
        self.calls.append(kwargs)
        return self.raw


def test_extract_exercises_reads_general_text_question_and_key():
    exercises = extract_exercises(GENERAL_NOTE)
    assert len(exercises) == 1
    exercise = exercises[0]
    assert exercise.language == "text"
    assert exercise.code == ""
    assert "盈亏平衡点销量" in exercise.question
    assert "参考答案" not in exercise.question
    assert "30000 ÷ 30 = 1000" in exercise.reference_answer
    assert "评分要点" in exercise.reference_answer


def test_general_text_exercise_is_graded_by_model_without_running_code(tmp_path):
    archive = Archive(Settings(data_dir=tmp_path), path=tmp_path / "classmate.db")
    teacher = RecordingTeacher('{"verdict":"correct","feedback":"单位贡献毛益和盈亏平衡点都算对了。","error_kind":"","cause":""}')

    def must_not_run(_code: str, timeout: float | None = None):
        raise AssertionError("text exercise must not enter the Go runner")

    try:
        grader = PracticeGrader(
            archive=archive,
            profile=FakeProfile(),
            teacher=teacher,
            executor=must_not_run,
        )
        result = grader.submit(
            code="单位贡献毛益 30 元，盈亏平衡点销量 1000 件。",
            question="求盈亏平衡点销量。",
            language="text",
            reference_answer="单位贡献毛益 30 元，销量 1000 件。",
        )
    finally:
        archive.close()

    assert result["exec_status"] == "text"
    assert result["verdict"] == "correct"
    assert result["correct"] is True
    assert len(teacher.calls) == 1
    assert teacher.calls[0]["language"] == "text"
    assert "销量 1000 件" in teacher.calls[0]["reference_answer"]
    assert teacher.calls[0]["exec_status"] == "text"


def test_general_section_passes_programmatic_critic_without_go_checks():
    markdown = """## 成本按性态分类 [00:12]

**这一节解决什么问题**
分清不同成本随业务量怎么变。

**核心内容**
- `固定成本` 总额在相关范围内不变，单位固定成本随产量增加而下降。
- `变动成本` 总额随业务量正比例变化。

**举个例子**
厂房月租金 2 万元，不管生产多少件都固定。

**会踩的坑**
- 把单位固定成本当成固定不变 → 产量增加时其实会下降 → 算单位成本先分清总额和单位额。

**试一试**
题目：租金属于哪类成本？
参考答案：固定成本。
"""
    draft = SectionDraft(id="s1", index=1, title="成本分类", start=0, end=60, markdown=markdown)
    section = SectionSpec(id="s1", index=1, start=0, end=60, title_hint="成本分类")
    report = Critic(Settings()).review(draft, section, {}, scenario=GENERAL)
    assert report["verdict"] == "pass", report
    assert report["checks"]["structure_complete"] is True
    assert report["checks"]["code_policy_ok"] is True
    assert "code_compiles" not in report["checks"]
    assert "respects_learner_profile" not in report["checks"]


def test_section_plus_closing_text_exercises_are_both_extractable():
    note = (
        "## 1. 成本分类 [00:10]\n\n"
        "**举个例子**\n厂房租金固定。\n\n"
        "**试一试**\n题目：租金属于哪类成本？\n参考答案：固定成本。\n\n"
        "## 练习\n\n"
        "题目：求盈亏平衡点销量。\n"
        "参考答案：30000 ÷ 30 = 1000 件。\n"
        "评分要点：列出 30 元和 1000 件。\n"
    )
    exercises = extract_exercises(note)
    assert [item.language for item in exercises] == ["text", "text"]
    assert "租金" in exercises[0].question
    assert "盈亏平衡点" in exercises[1].question
    assert "1000 件" in exercises[1].reference_answer


def test_general_text_exercise_wrong_answer_records_pitfall(tmp_path):
    archive = Archive(Settings(data_dir=tmp_path), path=tmp_path / "classmate.db")
    profile = FakeProfile()
    teacher = RecordingTeacher(
        '{"verdict":"incorrect","feedback":"把固定成本当成单位成本了，应该用 30000÷30。","error_kind":"概念混淆","cause":"固定成本与单位固定成本混淆"}'
    )
    try:
        grader = PracticeGrader(archive=archive, profile=profile, teacher=teacher)
        result = grader.submit(
            code="30000 ÷ 80 = 375 件。",
            question="求盈亏平衡点销量。",
            language="text",
            reference_answer="1000 件",
        )
    finally:
        archive.close()

    assert result["verdict"] == "incorrect"
    assert result["pitfall_recorded"] is True
    assert profile.calls and "概念混淆" in profile.calls[0][0]
    assert "固定成本" in profile.calls[0][1]


def test_teacher_uses_general_prompts_for_synthesis_and_text_grading(tmp_path):
    llm = FakeLLM()
    teacher = Teacher(Settings(data_dir=tmp_path), llm)

    teacher.synthesize_exercise(
        video_title="管理会计入门",
        material="## 成本分类\n固定成本与变动成本",
        learner={},
        scenario=GENERAL,
    )
    assert llm.messages[-1][0]["content"] == GENERAL_EXERCISE_SYNTH_SYSTEM

    teacher.grade_exercise(
        question="求盈亏平衡点销量。",
        code="1000 件",
        exec_status="text",
        language="text",
        reference_answer="单位贡献毛益 30 元，销量 1000 件。",
    )
    assert llm.messages[-1][0]["content"] == OPEN_EXERCISE_GRADE_SYSTEM
    user_turn = llm.messages[-1][1]["content"]
    assert "学生作答" in user_turn
    assert "销量 1000 件" in user_turn


def test_chinese_backticked_terms_become_quiz_candidates():
    assert _valid_token("边际成本") is True
    assert _valid_token("...") is False
    questions = build_note_questions(GENERAL_NOTE)
    assert questions
    assert any(question.answer_text in {"固定成本", "变动成本", "混合成本", "高低点法", "贡献毛益"} for question in questions)