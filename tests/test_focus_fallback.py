"""P6-C: pure-function focus fallback descriptions + service integration.

The fallback explains the visible line (comment, names, statement kind,
condition), answers the actual ask (what / why / how-to-read), and refuses to
invent behavior the snippet cannot support. Covers Go, Python, line/block
comments, control flow, plain text, and the model-missing / model-failure
service paths.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from classmate.config import Settings
from classmate.core import Database
from classmate.tutor import TutorService
from classmate.tutor.focus_flow import LEVEL_LIMITS, count_sentences
from classmate.tutor.focus_fallback import fallback_answer

ADD_GO = "func add(l, r int) int { return l + r } // 求和：l 与 r 相加"
ADD_PY = "def add(a, b): return a + b"
MAX_SUM = "maxSum // 最大连续子数组和"


# -- pure module cases -------------------------------------------------------


def test_go_function_with_line_comment_explains_names_and_comment():
    answer = fallback_answer("这行在干嘛？", ADD_GO)
    assert "add" in answer
    assert "l" in answer and "r" in answer
    assert "函数" in answer
    assert "注释" in answer
    assert "不参与执行" in answer


def test_python_function_declaration():
    answer = fallback_answer("什么意思", ADD_PY)
    assert "add" in answer
    assert "a" in answer and "b" in answer
    assert "函数" in answer


def test_hash_line_comment_explains_comment_marker():
    answer = fallback_answer("怎么读", "maxSum # 最大连续子数组和")
    assert "maxSum" in answer
    assert "注释" in answer
    assert "不参与执行" in answer


def test_block_comment_explains_what_it_covers():
    snippet = "/* 求和函数 */ func add(l, r int) int { return l + r }"
    answer = fallback_answer("这段在干嘛", snippet)
    assert "注释" in answer
    assert "求和函数" in answer
    assert "不参与执行" in answer


def test_if_condition_describes_branch():
    answer = fallback_answer("为什么", "if i > maxSum { maxSum = i }")
    assert "i > maxSum" in answer
    assert "条件" in answer
    assert "看不到不成立时的处理" in answer


def test_loop_describes_range_target():
    answer = fallback_answer("怎么读", "for _, v := range nums")
    assert "nums" in answer
    assert "循环" in answer


def test_return_statement():
    answer = fallback_answer("在干嘛", "return l + r")
    assert "return" in answer
    assert "l + r" in answer


def test_function_call():
    answer = fallback_answer("在干嘛", 'fmt.Println("hello")')
    assert "Println" in answer
    assert "调用" in answer


def test_plain_text_gives_subject_without_inventing_code():
    answer = fallback_answer("这句在讲什么", "切片是 Go 的动态数组，底层是数组加长度和容量")
    assert "切片" in answer
    assert "只看到这一句" in answer
    for token in ("return", "func", "变量名"):
        assert token not in answer


def test_unknown_context_is_flagged_not_fabricated():
    answer = fallback_answer("在干嘛", "x = qwerty123")
    assert "x" in answer
    # No invented database/network behavior.
    for token in ("数据库", "网络", "保存到", "删除"):
        assert token not in answer


def test_maxsum_l1_keeps_variable_comment_and_non_execution():
    answer = fallback_answer("在干嘛", MAX_SUM, level="L1")
    assert len(answer) <= LEVEL_LIMITS["L1"]
    assert count_sentences(answer) <= 2
    for token in ("变量", "注释", "不参与执行"):
        assert token in answer


def test_empty_focus_text_is_honest():
    answer = fallback_answer("在干嘛", "")
    assert "没有圈出" in answer


# -- service integration ------------------------------------------------------


@pytest.fixture()
def env(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    db = Database(settings.data_dir / "classmate.db")
    assert db.initialize() == Database.supported_version()
    return settings, db


def test_model_missing_fallback_is_readable_and_keeps_snippet(env):
    _, db = env
    out = TutorService(db).explain("这段在干嘛？", focus_text=ADD_GO)
    assert ADD_GO in out["answer"]
    for marker in ("不能装懂", "没找到证据", "没找到和"):
        assert marker not in out["answer"]


def test_model_failure_fallback_is_readable_and_grounded(env):
    def broken(_prompt: str) -> str:
        raise RuntimeError("模型不可用")

    _, db = env
    out = TutorService(db, generator=broken).explain(
        "这段在干嘛？", focus_text="if i > maxSum { maxSum = i }",
    )
    assert out["degraded"] is True
    assert "i > maxSum" in out["answer"]
    for marker in ("不能装懂", "没找到证据", "没找到和"):
        assert marker not in out["answer"]


@pytest.mark.parametrize("level", ["L1", "L2", "L3", "L4"])
def test_service_fallback_focus_code_respects_level(env, level: str):
    _, db = env
    out = TutorService(db).explain("这段在干嘛？", focus_text=ADD_GO, level=level)
    assert len(out["answer"]) <= LEVEL_LIMITS[level]
    if level == "L1":
        assert count_sentences(out["answer"]) <= 2
