"""P2b desktop focus OCR: no subtitles / OCR text absent from cues.

Covers the screen-pick flow end to end without touching the production install:

- TutorService answers a pointed-at snippet even when anchors/cues are empty;
  model failure and model-unavailable fallbacks stay readable instead of an
  evidence refusal; a plain question without focus keeps the old refusal.
- The offscreen card shows the OCR text, edits flow back into
  ``pending_focus``, follow-up strategy / ladder turns use the edited text, the
  retry signal reopens the picker, and an OCR failure shows a message without
  submitting an empty question.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from classmate import tutor
from classmate.config import Settings
from classmate.core import Database
from classmate.pet_card import AskCard
from classmate.pet_controller import PetController
from classmate.tutor import TutorService

FOCUS_SNIPPET = 'func add(l, r int) int { return l + r } // 求和：l 与 r 相加'

_REFUSAL_MARKERS = ("不能装懂", "没找到证据", "没找到和", "不能回答这个")


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication(["pytest-desktop-focus-ocr"])
    yield app


@pytest.fixture()
def env(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    db = Database(settings.data_dir / "classmate.db")
    assert db.initialize() == Database.supported_version()
    yield settings, db


def _focus_ctx() -> dict[str, Any]:
    return {
        "kind": "code",
        "content": FOCUS_SNIPPET,
        "timecode": "00:05",
        "section": "函数",
        "before_after": {"before": [], "after": []},
    }


def _assert_no_refusal(answer: str) -> None:
    for marker in _REFUSAL_MARKERS:
        assert marker not in answer, f"兜底回答不应出现证据拒答：{marker}"


# -- TutorService: focus with empty cues ------------------------------------


def test_focus_question_without_cues_answers_off_subtitles(env):
    settings, db = env
    prompts: list[str] = []

    def generator(prompt: str) -> str:
        prompts.append(prompt)
        return f"按圈出内容讲：{FOCUS_SNIPPET} 这段是一个把两个整数相加的求和函数。"

    out = TutorService(db, settings, generator=generator).explain(
        "这段在干嘛？",
        media_id="run_nocue",
        concept="",
        focus_context=_focus_ctx(),
        level="L1",
        strategy="what",
        source_kind="screen",
    )
    assert prompts and FOCUS_SNIPPET in prompts[0]
    assert out["source_kind"] == "screen"
    assert out["grounded"] is True
    assert FOCUS_SNIPPET in out["answer"]
    _assert_no_refusal(out["answer"])


def test_model_failure_focus_fallback_is_not_refusal(env):
    settings, db = env

    def broken(_prompt: str) -> str:
        raise RuntimeError("模型不可用")

    out = TutorService(db, settings, generator=broken).explain(
        "这段在干嘛？",
        media_id="run_nocue",
        focus_text=FOCUS_SNIPPET,
        source_kind="screen",
    )
    assert out["degraded"] is True
    assert FOCUS_SNIPPET in out["answer"]
    _assert_no_refusal(out["answer"])

    # No generator wired at all: the focus fallback must still stay readable.
    out2 = TutorService(db, settings).explain(
        "这段在干嘛？",
        media_id="run_nocue",
        focus_context=_focus_ctx(),
    )
    assert FOCUS_SNIPPET in out2["answer"]
    _assert_no_refusal(out2["answer"])


def test_plain_question_without_focus_keeps_evidence_refusal(env):
    settings, db = env
    out = TutorService(db, settings).explain("量子力学讲了吗？", media_id="run_nocue")
    assert out["grounded"] is False
    assert "没找到" in out["answer"]
    assert "不能装懂" in out["answer"]


# -- Controller / card offscreen flow ---------------------------------------


class FakeTutor:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def answer_question(self, _settings: Any, **kwargs: Any) -> str:
        self.calls.append(kwargs)
        meta = kwargs.get("meta_out")
        if isinstance(meta, dict):
            meta.update(
                {
                    "explanation_id": "exp-1",
                    "concept": "函数",
                    "media_id": "demo",
                    "grounded": True,
                }
            )
        return "按圈出内容讲清楚了。"


def _controller(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> PetController:
    settings = Settings(data_dir=tmp_path / "data")
    folder = settings.data_dir / "videos" / "demo"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "timeline.json").write_text(
        json.dumps({"title": "Go 函数", "source_url": ""}, ensure_ascii=False),
        encoding="utf-8",
    )
    (folder / "run.json").write_text(json.dumps({"status": "done"}), encoding="utf-8")
    (folder / "note.md").write_text("# 笔记\n函数封装行为。\n", encoding="utf-8")
    fake = FakeTutor()
    monkeypatch.setattr(tutor, "answer_question", fake.answer_question)
    monkeypatch.setattr(tutor, "note_markdown", lambda _dir: "# 笔记\n函数")
    monkeypatch.setattr(tutor, "record_explanation_verdict", lambda *a, **k: True)
    controller = PetController(settings, hotkey_spec="")
    controller.select_manual(
        {"run_id": "demo", "title": "Go 函数", "work_dir": str(folder)}
    )
    controller._fake = fake  # type: ignore[attr-defined]
    return controller


def _wait_idle(controller: PetController, qapp, timeout: float = 4.0) -> None:
    deadline = time.time() + timeout
    while controller.busy and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.02)
    qapp.processEvents()


def test_card_shows_ocr_text_and_edit_flows_to_followups(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    card = AskCard(controller)
    card.focusTextEdited.connect(controller.update_pending_focus_text)
    card.strategyRequested.connect(controller.ask_strategy)
    card.levelActionRequested.connect(controller.focus_action)

    controller.present_focus(FOCUS_SNIPPET, source_kind="screen")
    card.refresh_focus_ui()
    assert card.focus_editor.text() == FOCUS_SNIPPET

    edited = "修改后的求和函数片段"
    card.focus_editor.setText(edited)
    card._commit_focus_text()
    assert controller.pending_focus is not None
    assert controller.pending_focus["context"]["content"] == edited

    assert controller.ask_strategy("what") is True
    _wait_idle(controller, qapp)
    assert controller._fake.calls[-1]["focus_context"]["content"] == edited
    assert controller._fake.calls[-1]["source_kind"] == "screen"

    assert controller.focus_action("simplify") is True
    _wait_idle(controller, qapp)
    assert controller._fake.calls[-1]["focus_context"]["content"] == edited


def test_blank_edit_does_not_clobber_pending(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    card = AskCard(controller)
    card.focusTextEdited.connect(controller.update_pending_focus_text)

    controller.present_focus(FOCUS_SNIPPET, source_kind="screen")
    card.refresh_focus_ui()
    assert controller.update_pending_focus_text("   ") is False
    assert controller.pending_focus["context"]["content"] == FOCUS_SNIPPET


def test_ocr_error_shows_message_retry_without_submit(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    card = AskCard(controller)
    retried: list[bool] = []
    card.focusRetryRequested.connect(lambda: retried.append(True))

    controller._on_focus_ocr("", "截图花了，没看清")
    card.refresh_focus_ui()
    state = controller.focus_ui_state()
    assert state["pending"]["status"] == "error"
    assert "截图花了" in state["pending"]["focus_error"]
    assert not card.focus_error_label.isHidden()
    assert card.focus_editor.isEnabled() is False
    assert len(card._strategy_btns) == 0
    assert controller.pending_focus["context"] is None
    assert controller.ask_strategy("what") is False

    retry_btn = card.strategy_box.itemAt(card.strategy_box.count() - 1).widget()
    retry_btn.click()
    assert retried == [True]


def test_empty_ocr_text_marks_error_without_question(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    controller._on_focus_ocr("   ", "")
    state = controller.focus_ui_state()
    assert state["pending"]["status"] == "error"
    assert state["pending"]["focus_error"]
    assert controller.pending_focus["context"] is None
    assert controller.ask_strategy("what") is False
