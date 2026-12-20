"""P6.3 round-4 regressions: quiz scope labels, concepts, and desktop chat images."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from classmate.learner.concepts import clean_concept_name, is_clean_concept
from classmate.structured_quiz import build_note_questions

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(["pytest-round4"])
    yield app


def _fake_app(hidden: list[bool]):
    from PySide6.QtCore import QRect

    from classmate.pet_app import PetApp

    app = object.__new__(PetApp)
    app._closed = False
    app._screen_overlay = None
    app.card = SimpleNamespace(
        isVisible=lambda: True,
        isActiveWindow=lambda: False,
        frameGeometry=lambda: QRect(0, 0, 1, 1),
    )
    app.pet = SimpleNamespace(
        isActiveWindow=lambda: False,
        frameGeometry=lambda: QRect(0, 0, 1, 1),
    )
    app.controller = SimpleNamespace(_is_own=lambda _snap: bool(app.controller_own))
    app.controller_own = False
    app.hide_card = lambda: hidden.append(True)
    return app


def test_dismiss_if_foreground_left_hides_card_when_another_app_is_foreground(qapp, monkeypatch):
    from classmate import pet_app

    monkeypatch.setattr(pet_app.QGuiApplication, "platformName", staticmethod(lambda: "windows"))
    monkeypatch.setattr(pet_app, "capture_foreground", lambda read_url=False: {"title": "Explorer"})
    hidden: list[bool] = []
    app = _fake_app(hidden)
    app._dismiss_if_foreground_left()
    assert hidden == [True]


def test_dismiss_if_foreground_left_keeps_card_for_own_window_or_picker(qapp, monkeypatch):
    from classmate import pet_app

    monkeypatch.setattr(pet_app.QGuiApplication, "platformName", staticmethod(lambda: "windows"))
    monkeypatch.setattr(pet_app, "capture_foreground", lambda read_url=False: {"title": "课伴"})
    hidden: list[bool] = []
    app = _fake_app(hidden)
    app.controller_own = True
    app._dismiss_if_foreground_left()
    assert hidden == []

    app.controller_own = False
    app._screen_overlay = SimpleNamespace(isVisible=lambda: True)
    app._dismiss_if_foreground_left()
    assert hidden == []


def test_generic_quiz_chrome_is_not_a_concept():
    for bad in ("小测", "本节练习", "改了会怎样", "为什么这样", "练习1", "第 2 段", "笔记要点"):
        assert clean_concept_name(bad) == "", bad
        assert not is_clean_concept(bad), bad
    for good in ("结构体tag", "结构体 tag", "JSON", "练习过概念"):
        assert clean_concept_name(good) == good, good
        assert is_clean_concept(good), good


def test_structured_quiz_titles_come_from_note_topics_not_小测_or_改了会怎样():
    note = """# 17. 结构体tag

## 1. 把结构体转成 JSON

`json.Marshal` 会把结构体字段按导出规则转成 JSON。

为什么这样：字段名后面的 `json:"name"` 标签决定了输出键名。

## 2. 改了会怎样

把 `omitempty` 加到标签里，零值字段就不会出现在结果中。

## 练习

（练习内容不参与出题 `ignoredToken`）
"""
    questions = build_note_questions(note, limit=5)
    assert questions
    titles = [q.title for q in questions]
    assert all(title and title not in {"小测", "本节练习", "改了会怎样", "笔记要点"} for title in titles), titles
    assert any("结构体" in title or "JSON" in title or title == "omitempty" for title in titles), titles


def test_quiz_scope_labels_use_episode_number_and_topic_without_course_prefix():
    fmt = (ROOT / "web/src/features/review/reviewFormat.ts").read_text(encoding="utf-8")
    entry = (ROOT / "web/src/features/review/components/QuizEntryCard.tsx").read_text(encoding="utf-8")
    page = (ROOT / "web/src/features/review/pages/QuizPage.tsx").read_text(encoding="utf-8")
    assert "export function episodeOptionLabel" in fmt
    assert "`第${number}集 · ${topic}`" in fmt
    assert "display_title" in fmt
    assert "episodeOptionLabel(course.title, episode)" in entry
    assert "episodeOptionLabel(course.title, episode)" in page
    assert "${course.title} · ${episode.title}" not in entry
    assert "${course.title} · ${episode.title}" not in page


def test_frontend_concept_chips_filter_legacy_garbage():
    fmt = (ROOT / "web/src/features/review/reviewFormat.ts").read_text(encoding="utf-8")
    bank = (ROOT / "web/src/features/review/components/BankCard.tsx").read_text(encoding="utf-8")
    weak = (ROOT / "web/src/features/review/components/WeakPointsCard.tsx").read_text(encoding="utf-8")
    assert "export function isMeaningfulConcept" in fmt
    assert '"小测"' in fmt and '"本节练习"' in fmt and '"改了会怎样"' in fmt
    assert "meaningfulConcepts(items.map((i) => i.concept))" in bank
    assert "isMeaningfulConcept(concept.name)" in weak
    assert "isMeaningfulConcept(issue.concept)" in weak