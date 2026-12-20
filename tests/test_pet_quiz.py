"""Offscreen tests for the grounded quiz page: long-stem reachability and
learner-signal回流 (wrong answers into the misconception queue, positive
signals recorded on correct answers, repository-level dedup).
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtTest import QTest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from classmate import pet_controller, tutor
from classmate.config import Settings
from classmate.learner import LearnerRepository
from classmate.core import Database
from classmate.pet_app import PetApp
from classmate.pet_quiz_page import QuizPage
from classmate.structured_quiz import StructuredQuestion

QUIZ_NOTE = """# 笔记

## 1. 把结构体转成 JSON

先建一个结构体变量，再调 `json.Marshal` 把它变成 JSON 字节切片。
反过来把字节切片变回结构体要用 `json.Unmarshal`。
序列化通常在 `encoding/json` 包里完成。

## 2. 改了会怎样

改了会怎样：如果不先检查 err 就调用 `json.Marshal`，可能会拿到空结果。
调试时也可以用 `%+v` 打印结构体看看字段。
"""


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication(["pytest-pet-quiz"])
    yield app


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setattr(tutor, "answer_question", lambda *a, **k: "ok")
    monkeypatch.setattr(pet_controller, "capture_foreground", lambda: {})
    data = Settings(data_dir=tmp_path / "data")
    folder = data.data_dir / "videos" / "demo"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "timeline.json").write_text(
        json.dumps({"title": "Go 结构体与 JSON", "duration": 600, "source_url": ""}, ensure_ascii=False),
        encoding="utf-8",
    )
    (folder / "run.json").write_text(
        json.dumps({"status": "done", "source": "demo"}, ensure_ascii=False), encoding="utf-8"
    )
    (folder / "note.md").write_text(QUIZ_NOTE, encoding="utf-8")
    db = Database.from_settings(data)
    assert db.initialize() == Database.supported_version()
    return data


@pytest.fixture
def pa(qapp, settings):
    app = PetApp(settings, hotkey_spec="", hidden=True)
    app.controller.refresh()
    yield app
    app.shutdown()
    qapp.processEvents()


def _question(key: str, prompt: str, title: str = "切片") -> StructuredQuestion:
    return StructuredQuestion(
        key=key,
        kind="cloze",
        title=title,
        prompt=prompt,
        options=("slice", "map", "channel", "goroutine"),
        answer_index=0,
        answer_text="slice",
        explanation="解析：切片是引用底层数组的视图。",
        source_anchor="切片 · 第 1 段",
        certainty="confirmed",
    )


def _concept(quiz: dict) -> str:
    """Mirror the production clean-title -> answer -> anchor concept chain."""
    return (
        PetApp._clean_concept_name(quiz.get("title"))
        or PetApp._clean_concept_name(quiz.get("answer_text"))
        or PetApp._clean_concept_name(quiz.get("source_anchor"))
        or "本节练习"
    )


class _StubController:
    run: dict | None = {"run_id": "demo", "work_dir": ""}


# -- item 6: long stem must be reachable, never silently clipped ------------


def test_long_stem_expand_toggle_reveals_full_text_and_resets_on_navigation(qapp):
    page = QuizPage(_StubController())
    phrase = "切片用来按顺序存取一组同类型元素，它不直接持有数据而是指向底层数组的一段视图。"
    long_prompt = phrase * 12
    page._questions = [_question("k_long", long_prompt), _question("k_short", "切片和数组有什么区别？")]
    page._show_current()
    page.resize(640, 760)
    page.show()
    qapp.processEvents()

    natural = page._statement_natural_height(long_prompt)
    # Collapsed: the toggle is visible and the stem is capped at the soft limit.
    assert natural > 160
    assert not page.expand_btn.isHidden()
    assert page.statement.height() <= 160

    # Expanded: full text becomes reachable (viewport or internal scroll).
    page._toggle_statement()
    assert page.expand_btn.text() == "收起题干"
    assert page.statement.height() > 160
    vp_h = page.statement.viewport().height()
    # Natural-height estimate carries line-spacing slack; tolerate a few px
    # of inset difference instead of forcing an internal scrollbar.
    assert vp_h >= natural - 8 or page.statement.verticalScrollBar().maximum() > 0

    # Controls must not overlap: first visible option sits below the statement,
    # and the expanded stem still fits the card's one-screen budget.
    qapp.processEvents()
    visible = [b for b in page.option_btns if not b.isHidden()]
    assert visible
    statement_bottom = page.statement.geometry().bottom()
    assert visible[0].y() >= statement_bottom - 1
    budget = (
        page.statement.height()
        + sum(b.height() for b in visible)
        + page.result.height()
        + 6 * 6
    )
    assert budget <= page.height()

    # Switching question collapses the long stem back to the default state.
    QTest.mouseClick(page.next_btn, Qt.LeftButton)
    qapp.processEvents()
    assert page.expand_btn.isHidden()
    assert page.statement.height() <= 160
    QTest.mouseClick(page.prev_btn, Qt.LeftButton)
    qapp.processEvents()
    # Back on the long stem it defaults to collapsed; the toggle returns.
    assert not page.expand_btn.isHidden()
    assert page.statement.height() <= 160


def test_short_stem_has_no_toggle_and_fits_naturally(qapp):
    page = QuizPage(_StubController())
    page._questions = [_question("k_short", "切片和数组有什么区别？")]
    page._show_current()
    assert page.expand_btn.isHidden()
    assert page.statement.height() >= 44
    assert page.statement.verticalScrollBar().maximum() == 0


# -- item 7: quiz results flow back into the learner repository -------------


def test_quiz_wrong_answer_enters_misconception_queue(pa):
    pa.show_quiz()
    QApplication.processEvents()
    page = pa.card.quiz_page
    assert len(page._questions) >= 1
    q = page._questions[0]

    results: list[dict] = []
    pa.card.quizFinished.connect(results.append)
    wrong_index = (q.answer_index + 1) % len(q.options)
    page.option_btns[wrong_index].setChecked(True)
    QTest.mouseClick(page.submit_btn, Qt.LeftButton)
    QApplication.processEvents()

    assert len(results) == 1
    result = results[0]
    assert isinstance(result, dict) and result["verdict"] == "incorrect"
    assert "quiz" in result and result["quiz"]["key"] == q.key

    db = Database.from_settings(pa.settings)
    concept = _concept(result["quiz"])
    with db.read() as conn:
        row = conn.execute(
            "SELECT concept, signal, source_ref, detail_json FROM mastery_evidence ORDER BY id DESC LIMIT 1"
        ).fetchone()
        mis = conn.execute(
            "SELECT id, concept, status FROM misconceptions WHERE concept=? AND status='open' LIMIT 1",
            (concept,),
        ).fetchone()

    assert row["signal"] == "wrong" and row["source_ref"] == "pet:quiz"
    detail = json.loads(row["detail_json"])
    assert detail["exercise_key"] == q.key
    assert detail["question"]
    assert detail["source_anchor"] == q.source_anchor
    assert mis is not None and mis["status"] == "open"


def test_quiz_signal_dedup_repeats_and_correct_answer_raises_mastery(pa):
    pa.show_quiz()
    QApplication.processEvents()
    page = pa.card.quiz_page
    q = page._questions[0]
    quiz = {
        "title": q.title,
        "answer_text": q.answer_text,
        "source_anchor": q.source_anchor,
        "key": q.key,
        "prompt": q.prompt,
    }
    concept = _concept(quiz)

    def submit(option_index: int) -> None:
        # An answered question is locked; the explicit 重做 entry reopens it.
        page._redo_current()
        page.option_btns[option_index].setChecked(True)
        QTest.mouseClick(page.submit_btn, Qt.LeftButton)
        QApplication.processEvents()

    wrong_index = (q.answer_index + 1) % len(q.options)
    emitted: list[dict] = []
    pa.card.quizFinished.connect(emitted.append)

    submit(wrong_index)
    submit(wrong_index)  # repeat wrong on the same question
    db = Database.from_settings(pa.settings)
    with db.read() as conn:
        wrong_rows = conn.execute(
            "SELECT concept, signal, detail_json FROM mastery_evidence WHERE signal='wrong' ORDER BY id"
        ).fetchall()
        mis_rows = conn.execute(
            "SELECT id FROM misconceptions WHERE concept=? AND status='open' ORDER BY id",
            (concept,),
        ).fetchall()
        wrong_mastery = conn.execute(
            "SELECT mastery FROM concepts WHERE name=?", (concept,)
        ).fetchone()["mastery"]

    # Repository semantics: every observation appends evidence, but the open
    # misconception for the same concept is reused instead of duplicated.
    assert len(wrong_rows) == 2
    assert [r["concept"] for r in wrong_rows] == [concept, concept]
    assert len(mis_rows) == 1

    submit(q.answer_index)  # refresh-free re-answer now correct
    with db.read() as conn:
        correct_row = conn.execute(
            "SELECT signal FROM mastery_evidence ORDER BY id DESC LIMIT 1"
        ).fetchone()
        concept_row = conn.execute(
            "SELECT mastery, status FROM concepts WHERE name=?", (concept,)
        ).fetchone()
    assert correct_row["signal"] == "correct"
    assert concept_row["mastery"] > wrong_mastery
    assert concept_row["status"] in {"learning", "learned"}

    # quizFinished still emits a plain dict with the existing verdict contract.
    assert emitted and all(isinstance(r, dict) for r in emitted)
    assert emitted[-1]["verdict"] == "correct"


# -- P6.1: per-question answer state retention ------------------------------


def test_answered_state_restores_after_navigation(qapp):
    page = QuizPage(_StubController())
    q1 = _question("k1", "切片按顺序存取一组同类型元素。")
    q2 = _question("k2", "map 用来按键查找值。")
    page._questions = [q1, q2]
    page._show_current()
    qapp.processEvents()

    page.option_btns[1].setChecked(True)
    QTest.mouseClick(page.submit_btn, Qt.LeftButton)
    qapp.processEvents()

    assert not page.submit_btn.isEnabled()
    assert not page.redo_btn.isHidden()
    assert page.option_btns[1].text().startswith("✗")

    QTest.mouseClick(page.next_btn, Qt.LeftButton)
    qapp.processEvents()
    assert page.option_btns[1].isChecked() is False

    QTest.mouseClick(page.prev_btn, Qt.LeftButton)
    qapp.processEvents()
    assert page.option_btns[1].isChecked()
    assert not page.submit_btn.isEnabled()
    assert not page.redo_btn.isHidden()
    assert page.option_btns[1].text().startswith("✗")
    assert "正确答案" in page.result.toPlainText()

    # A second round trip still leaves the first question's snapshot intact.
    QTest.mouseClick(page.next_btn, Qt.LeftButton)
    qapp.processEvents()
    QTest.mouseClick(page.prev_btn, Qt.LeftButton)
    qapp.processEvents()
    assert page.option_btns[1].isChecked()


def test_unanswered_next_question_starts_unchecked_and_keeps_pick(qapp):
    page = QuizPage(_StubController())
    q1 = _question("k1", "切片按顺序存取一组同类型元素。")
    q2 = _question("k2", "map 用来按键查找值。")
    page._questions = [q1, q2]
    page._show_current()
    qapp.processEvents()

    page.option_btns[1].setChecked(True)
    QTest.mouseClick(page.next_btn, Qt.LeftButton)
    qapp.processEvents()
    # A fresh unanswered question must not inherit the previous pick.
    assert all(not radio.isChecked() for radio in page.option_btns if not radio.isHidden())

    # Pick another option on Q2; going back, Q1 still keeps its own pick.
    page.option_btns[2].setChecked(True)
    QTest.mouseClick(page.prev_btn, Qt.LeftButton)
    qapp.processEvents()
    assert page.option_btns[1].isChecked()
    assert not any(radio.isChecked() for i, radio in enumerate(page.option_btns) if i != 1)

    # Round trip to Q2 restores its own pick too.
    QTest.mouseClick(page.next_btn, Qt.LeftButton)
    qapp.processEvents()
    assert page.option_btns[2].isChecked()


def test_refresh_same_stamp_keeps_answers(pa):
    page = pa.card.quiz_page
    pa.card.quiz_tab_btn.click()
    QApplication.processEvents()
    assert len(page._questions) >= 1
    q = page._questions[0]
    page.option_btns[q.answer_index].setChecked(True)
    QTest.mouseClick(page.submit_btn, Qt.LeftButton)
    QApplication.processEvents()
    assert page._state.answered_indexes() == {0}

    page.refresh_quiz()  # same course/note: keep the answer
    QApplication.processEvents()
    assert page._state.answered_indexes() == {0}
    assert page.option_btns[q.answer_index].isChecked()


def test_refresh_note_change_resets_answers(pa, settings):
    page = pa.card.quiz_page
    pa.card.quiz_tab_btn.click()
    QApplication.processEvents()
    q = page._questions[0]
    page.option_btns[q.answer_index].setChecked(True)
    QTest.mouseClick(page.submit_btn, Qt.LeftButton)
    QApplication.processEvents()
    assert page._state.answered_indexes() == {0}

    note = Path(settings.data_dir) / "videos" / "demo" / "note.md"
    note.write_text(QUIZ_NOTE, encoding="utf-8")
    os.utime(note.parent, (time.time(), time.time()))
    page.refresh_quiz(force=True)
    QApplication.processEvents()
    assert page._state.answered_indexes() == set()
    assert page.submit_btn.isEnabled()
    assert page.redo_btn.isHidden()


def test_quiz_concept_cleaner_accepts_short_label_rejects_stem():
    assert PetApp._clean_concept_name("slice") == "slice"
    assert PetApp._clean_concept_name("   ") == ""
    # An over-long / sentence-like title is rejected outright, not truncated.
    assert PetApp._clean_concept_name("切片" * 20) == ""
    assert PetApp._clean_concept_name("怎么理解切片？") == ""

    # Fallback chain order: title -> answer_text -> source_anchor -> default.
    concept = (
        PetApp._clean_concept_name("")
        or PetApp._clean_concept_name("slice")
        or PetApp._clean_concept_name("切片 · 第 1 段")
        or "本节练习"
    )
    assert concept == "slice"


def test_record_quiz_signal_stores_clean_concept(settings):
    from types import SimpleNamespace

    stub = SimpleNamespace(
        settings=settings,
        controller=SimpleNamespace(_set_status=lambda _m: None),
        _clean_concept_name=PetApp._clean_concept_name,
    )
    quiz = {
        "key": "k_clean",
        "title": "切片" * 20,
        "answer_text": "slice",
        "source_anchor": "切片 · 第 1 段",
        "prompt": "用户问题原文不应作为概念入库",
        "explanation": "解析：切片是视图。",
    }
    PetApp._record_quiz_signal(stub, {"verdict": "correct", "quiz": quiz})

    db = Database.from_settings(settings)
    with db.read() as conn:
        row = conn.execute(
            "SELECT concept, detail_json FROM mastery_evidence ORDER BY id DESC LIMIT 1"
        ).fetchone()
    assert row is not None
    # The long raw title is rejected; the short answer label becomes the concept.
    assert row["concept"] == "slice"
    detail = json.loads(row["detail_json"])
    assert detail["exercise_key"] == "k_clean"
    assert detail["source_anchor"] == quiz["source_anchor"]


def test_resubmit_blocked_after_answer(qapp):
    page = QuizPage(_StubController())
    page._questions = [_question("k1", "切片按顺序存取元素。")]
    page._show_current()
    qapp.processEvents()
    emitted: list[dict] = []
    page.quizFinished.connect(emitted.append)
    page.option_btns[1].setChecked(True)
    QTest.mouseClick(page.submit_btn, Qt.LeftButton)
    qapp.processEvents()
    before = len(emitted)
    # Re-clicking a locked question is blocked; no second emission.
    QTest.mouseClick(page.submit_btn, Qt.LeftButton)
    qapp.processEvents()
    assert len(emitted) == before
