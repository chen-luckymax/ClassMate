"""Offscreen tests for the focus ladder, intent routing and action confirm flow."""

from __future__ import annotations

import json
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from classmate import segment_help, tutor
from classmate.config import Settings
from classmate.pet_card import AskCard, build_chat_html
from classmate.pet_controller import PetController


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication(["pytest-focus-flow"])
    yield app


def _make_run(settings: Settings, run_id: str, title: str) -> None:
    folder = settings.data_dir / "videos" / run_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "timeline.json").write_text(
        json.dumps({"title": title, "source_url": ""}, ensure_ascii=False),
        encoding="utf-8",
    )
    (folder / "run.json").write_text(json.dumps({"status": "done"}), encoding="utf-8")
    (folder / "note.md").write_text("# 笔记\n结构体是自定义类型。\n", encoding="utf-8")


class FakeTutor:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.answer = "这一段讲清楚了。"

    def answer_question(self, settings, **kwargs):
        self.calls.append(kwargs)
        meta = kwargs.get("meta_out")
        if isinstance(meta, dict):
            meta.update(
                {
                    "explanation_id": "exp-1",
                    "concept": "结构体",
                    "media_id": "demo",
                    "grounded": True,
                }
            )
        return self.answer


def _wait_idle(controller: PetController, qapp, timeout: float = 4.0) -> None:
    deadline = time.time() + timeout
    while controller.busy and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.02)
    qapp.processEvents()


def _controller(tmp_path, monkeypatch, run_id: str = "demo", title: str = "结构体") -> PetController:
    settings = Settings(data_dir=tmp_path / "data")
    _make_run(settings, run_id, title)
    fake = FakeTutor()
    monkeypatch.setattr(tutor, "answer_question", fake.answer_question)
    monkeypatch.setattr(tutor, "note_markdown", lambda _dir: "# 笔记\n结构体")
    verdicts: list[dict] = []

    def fake_record(_settings, explanation_id, verdict, *, level="", concept="", media_id="", source_ref="pet:focus"):
        verdicts.append(
            {"explanation_id": explanation_id, "verdict": verdict, "level": level, "concept": concept}
        )
        return True

    monkeypatch.setattr(tutor, "record_explanation_verdict", fake_record)
    controller = PetController(settings, hotkey_spec="")
    controller.select_manual(
        {"run_id": run_id, "title": title, "work_dir": str(settings.data_dir / "videos" / run_id)}
    )
    controller._verdicts = verdicts  # type: ignore[attr-defined]
    controller._fake = fake  # type: ignore[attr-defined]
    return controller


# -- L1–L4 ladder ---------------------------------------------------------


def test_ladder_l1_to_l4_then_enough(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    fake: FakeTutor = controller._fake  # type: ignore[assignment]
    verdicts: list[dict] = controller._verdicts  # type: ignore[assignment]

    assert controller.present_focus("这段代码定义了一个结构体。", source_kind="screen") is True
    assert controller.ask_strategy("what") is True
    _wait_idle(controller, qapp)

    levels = [call["level"] for call in fake.calls]
    assert levels == ["L1"]
    contents = {call["focus_context"]["content"] for call in fake.calls}
    assert contents == {"这段代码定义了一个结构体。"}

    assert controller.focus_action("simplify") is True
    _wait_idle(controller, qapp)
    assert fake.calls[-1]["level"] == "L2"

    assert controller.focus_action("example") is True
    _wait_idle(controller, qapp)
    assert fake.calls[-1]["level"] == "L3"

    assert controller.focus_action("upgrade") is True
    _wait_idle(controller, qapp)
    assert fake.calls[-1]["level"] == "L4"

    assert controller.focus_action("enough") is True
    assert controller.focus_flow is None
    assert verdicts and verdicts[-1]["verdict"] == "understood"
    assert verdicts[-1]["level"] == "L4"
    # The same focus context travels through every rung of the ladder.
    assert len({call["focus_context"]["content"] for call in fake.calls}) == 1


def test_two_misses_escalate_to_l4(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    fake: FakeTutor = controller._fake  # type: ignore[assignment]

    controller.present_focus("循环把元素逐个处理。")
    controller.ask_strategy("what")
    _wait_idle(controller, qapp)

    controller.focus_flow["misses"] = 2  # type: ignore[index]
    assert controller.focus_action("simplify") is True
    _wait_idle(controller, qapp)
    assert fake.calls[-1]["level"] == "L4"


def test_just_right_closes_active_flow_once(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    verdicts: list[dict] = controller._verdicts  # type: ignore[assignment]
    controller.present_focus("这一段讲切片。")
    controller.ask_strategy("what")
    _wait_idle(controller, qapp)
    assert controller.focus_flow is not None
    assert controller.record_feedback("just_right") is True
    assert controller.focus_flow is None
    assert len(verdicts) == 1
    # A second positive verdict after closing the flow is a no-op.
    assert controller.record_feedback("just_right") is False


def test_plain_study_clears_pending_focus(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    controller.present_focus("先圈出一段")
    assert controller.pending_focus is not None
    controller.ask("结构体 tag 是干嘛的")
    _wait_idle(controller, qapp)
    assert controller.pending_focus is None


def test_switch_run_clears_focus(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch, run_id="demo", title="结构体")
    controller.present_focus("第一段内容")
    assert controller.pending_focus is not None

    controller.select_manual(
        {"run_id": "demo2", "title": "切片", "work_dir": str(controller.settings.data_dir / "videos" / "demo2")}
    )
    assert controller.pending_focus is None
    assert controller.focus_flow is None
    assert controller.pending_action is None


def test_pending_overwritten_and_ocr_gates(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    controller.present_focus("第一段内容")
    assert controller.pending_focus["context"]["content"] == "第一段内容"
    controller.present_focus("第二段内容")
    assert controller.pending_focus["context"]["content"] == "第二段内容"

    assert controller.present_focus("") is False
    assert controller.present_focus("x") is False

    controller._on_focus_ocr("", "截图花了")
    assert "没认出来" in controller.status
    assert controller.pending_focus is not None
    assert controller.pending_focus["status"] == "error"
    assert controller.pending_focus["focus_error"] == "截图花了"
    assert controller.pending_focus["context"] is None
    assert controller.ask_strategy("what") is False

    fresh = PetController(controller.settings, hotkey_spec="")
    fresh._on_focus_ocr("随便一段可以问的文本", "")
    assert "先点「打开网页」" in fresh.status


# -- video quick focus ----------------------------------------------------


def test_video_focus_builds_video_context(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)

    def fake_window(_work_dir, t):
        return {
            "ok": True,
            "start": 60.0,
            "end": 120.0,
            "title": "结构体小节",
            "text": "第一句字幕。\n第二句字幕。",
            "cues": [
                {"start": 60.0, "end": 90.0, "text": "第一句字幕。"},
                {"start": 90.0, "end": 120.0, "text": "第二句字幕。"},
            ],
        }

    monkeypatch.setattr(segment_help, "segment_window", fake_window)
    controller.t = 70.0
    assert controller.start_video_focus() is True
    ctx = controller.pending_focus["context"]
    assert ctx["kind"] == "video"
    assert controller.pending_focus["source_kind"] == "video"
    assert ctx["section"] == "结构体小节"
    assert ctx["before_after"]["after"] == ["第二句字幕。"]
    assert len(controller.focus_ui_state()["pending"]["options"]) == 4

    def no_window(_work_dir, _t):
        return {"ok": False, "error": "这一节没有字幕"}

    monkeypatch.setattr(segment_help, "segment_window", no_window)
    assert controller.start_video_focus() is False


# -- intent routing --------------------------------------------------------


def test_meta_answers_without_tutor(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch, title="结构体入门")
    fake: FakeTutor = controller._fake  # type: ignore[assignment]

    assert controller.ask("我在看什么") is True
    assert fake.calls == []
    last = controller.current_chat()[-1]
    assert last["source"] == "当前状态"
    assert "结构体入门" in last["content"]
    assert "播放到" in last["content"]


def test_action_waits_for_confirm_then_runs(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    fake: FakeTutor = controller._fake  # type: ignore[assignment]

    assert controller.ask("开始专注 25 分钟") is True
    assert controller.pending_action is not None
    assert controller.pending_action["kind"] == "start_focus"
    assert controller.focus.active() is False
    assert fake.calls == []

    assert controller.confirm_action() is True
    assert controller.focus.active() is True
    assert controller.pending_action is None
    assert controller.current_chat()[-1]["source"] == "当前状态"

    assert controller.ask("开启勿扰") is True
    assert controller.pending_action is not None
    assert controller.cancel_action() is True
    assert controller.pending_action is None
    assert controller.dnd is False


def test_note_action_refused_honestly(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    fake: FakeTutor = controller._fake  # type: ignore[assignment]

    assert controller.ask("记一下") is True
    assert controller.pending_action is None
    assert fake.calls == []
    last = controller.current_chat()[-1]
    assert "还没接上" in last["content"]
    assert last["source"] == "当前状态"


def test_chat_replies_with_general_source(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    fake: FakeTutor = controller._fake  # type: ignore[assignment]

    assert controller.ask("你好") is True
    assert fake.calls == []
    last = controller.current_chat()[-1]
    assert last["source"] == "通用"
    assert "和课程无关" not in last["content"]
    assert last["content"] == "你好呀，今天听课顺不顺？"


def test_study_goes_to_tutor(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    fake: FakeTutor = controller._fake  # type: ignore[assignment]

    assert controller.ask("结构体 tag 是干嘛的") is True
    _wait_idle(controller, qapp)
    assert len(fake.calls) == 1
    assert fake.calls[0]["question"] == "结构体 tag 是干嘛的"
    assert fake.calls[0]["focus_context"] is None


# -- card panels -----------------------------------------------------------


def test_card_focus_panel_and_level_bar(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    card = AskCard(controller)
    card.strategyRequested.connect(controller.ask_strategy)
    card.levelActionRequested.connect(controller.focus_action)

    controller.present_focus("看 <b>这里</b> 的代码")
    card.refresh_focus_ui()
    assert not card.focus_panel.isHidden()
    assert card.level_bar.isHidden()
    assert len(card._strategy_btns) == 4
    state = controller.focus_ui_state()
    assert [btn.text() for btn in card._strategy_btns] == [o["label"] for o in state["pending"]["options"]]
    assert card.focus_editor.text() == "看 <b>这里</b> 的代码"

    QTest.mouseClick(card._strategy_btns[0], Qt.LeftButton)
    _wait_idle(controller, qapp)
    assert controller.focus_flow is not None
    card.refresh_focus_ui()
    assert not card.level_bar.isHidden()
    assert card.level_label.text().startswith("L1 ·")
    assert len(card._level_btns) == 3

    controller.busy = True
    card.refresh_focus_ui()
    assert all(not btn.isEnabled() for btn in card._strategy_btns)
    assert all(not btn.isEnabled() for btn in card._level_btns)

    # While the L1 ladder owns the action row, the duplicate feedback bar is
    # hidden and the shortcut row collapses to free vertical space.
    assert card.feedback_bar.isHidden()
    assert card.quick_frame.isHidden()
    # The chat area keeps a usable viewport even with the ladder visible.
    assert card.chat.viewport().height() >= 170

    assert card.width() == 432 and card.height() == 620


def test_chat_html_shows_source_label_and_escapes(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    controller._chat("demo").append(
        {"role": "assistant", "content": "看 <b>这里</b> [00:12]", "source": "依据课程"}
    )
    html = build_chat_html(controller)
    assert "小页 · 依据课程" in html
    assert "&lt;b&gt;这里&lt;/b&gt;" in html
    assert "<b>这里</b>" not in html


# -- P6.2: focus loading state, cancel and the three point entries ----------


def _card_with_state(controller, state: dict) -> AskCard:
    card = AskCard(controller)
    controller.focus_ui_state = lambda: state  # type: ignore[attr-defined]
    card.refresh_focus_ui()
    return card


def test_focus_loading_shows_message_disables_editor_and_offers_cancel(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    state = {
        "pending": {
            "status": "loading",
            "loading_text": "正在识别… 请稍等",
            "content": "",
            "focus_error": "",
            "options": [],
        },
        "flow": None,
        "action": None,
    }
    card = _card_with_state(controller, state)

    assert not card.focus_panel.isHidden()
    assert "正在识别" in card.focus_loading_label.text()
    assert not card.focus_loading_label.isHidden()
    assert not card.focus_editor.isEnabled()
    assert not card.focus_cancel_btn.isHidden()
    assert card._strategy_btns == []


def test_focus_cancel_emits_signal_and_clears_local_text(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    state = {
        "pending": {
            "status": "ready",
            "content": "圈出来的旧片段",
            "focus_error": "",
            "options": [],
        },
        "flow": None,
        "action": None,
    }
    card = _card_with_state(controller, state)
    cancelled: list[bool] = []
    card.focusCancelRequested.connect(lambda: cancelled.append(True))

    card.focus_editor.setPlainText("圈出来的旧片段")
    card._cancel_focus()
    assert cancelled == [True]
    assert card.focus_editor.toPlainText() == ""


# The "指哪问" popup (three entries + keyboard nav + signals) is covered by
# ``tests/test_p63_desktop_ui.py`` after the native QMenu was replaced by the
# custom-drawn ``PointMenuPopup``.


def test_escape_cancels_focus_panel_instead_of_hiding_card(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    controller.present_focus("这一段", source_kind="screen")
    card = AskCard(controller)
    card.refresh_focus_ui()

    cancelled: list[bool] = []
    card.hide_requested: list[bool] = []  # type: ignore[attr-defined]
    card.focusCancelRequested.connect(lambda: cancelled.append(True))
    card.hideRequested.connect(lambda: card.hide_requested.append(True))  # type: ignore[attr-defined]

    escape = QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier)
    QApplication.sendEvent(card, escape)
    assert cancelled == [True]
    assert card.hide_requested == []

    # With the panel gone, Esc falls back to hiding the whole card.
    controller.pending_focus = None
    card.refresh_focus_ui()
    escape = QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier)
    QApplication.sendEvent(card, escape)
    assert card.hide_requested == [True]
