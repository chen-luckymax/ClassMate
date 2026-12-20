"""P6.3 round-2: screenshot focus goes to the vision model as an image (no OCR)."""

from __future__ import annotations

import base64
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from classmate import tutor
from classmate.config import Settings
from classmate.pet_controller import PetController


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication(["pytest-image-focus"])
    yield app


def _png(path: Path) -> Path:
    payload = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAFgwJ/lK3Q6wAAAABJRU5ErkJggg=="
    )
    path.write_bytes(payload)
    return path


def _controller(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> PetController:
    settings = Settings(data_dir=tmp_path / "data")
    folder = settings.data_dir / "videos" / "demo"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "timeline.json").write_text(json.dumps({"title": "Go 结构体"}), encoding="utf-8")
    (folder / "run.json").write_text(json.dumps({"status": "done"}), encoding="utf-8")
    (folder / "note.md").write_text("# 笔记\n结构体 tag。\n", encoding="utf-8")
    monkeypatch.setattr(tutor, "note_markdown", lambda _dir: "# 笔记\n结构体 tag。")
    controller = PetController(settings, hotkey_spec="")
    controller.select_manual({"run_id": "demo", "title": "Go 结构体", "work_dir": str(folder)})
    return controller


def _wait_idle(controller: PetController, qapp, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while controller.busy and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    qapp.processEvents()
    assert not controller.busy, "ask worker did not finish in time"


def test_present_focus_image_keeps_original_and_exposes_image_ui(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    image = _png(tmp_path / "shot.png")

    assert controller.present_focus_image(str(image)) is True
    pending = controller.pending_focus
    assert pending["image_only"] is True
    assert pending["source_kind"] == "screen_image"
    assert pending["preview_path"] == str(image)
    assert image.is_file()
    assert "原图" in pending["source_label"] and "不做文字识别" in pending["source_label"]
    state = controller.focus_ui_state()["pending"]
    assert state["image_only"] is True
    assert state["image_path"] == str(image)
    assert [item["label"] for item in state["options"]][:2] == ["这张图在讲什么", "哪里有问题"]
    assert controller.update_pending_focus_text("不要改图") is False


def test_ask_image_default_and_followup_send_original_image(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    image = _png(tmp_path / "shot.png")
    calls: list[dict] = []

    def fake_answer_question(settings, **kwargs):
        calls.append(kwargs)
        return "这是截图里的一段代码。"

    monkeypatch.setattr(tutor, "answer_question", fake_answer_question)
    assert controller.present_focus_image(str(image)) is True
    assert controller.ask_image_default(str(image)) is True
    _wait_idle(controller, qapp)
    assert calls and calls[0]["images"] == [str(image)]
    assert calls[0]["source_kind"] == "screen_image"
    # Screenshot questions are one-shot: after sending, the pending preview is
    # cleared so it never blocks the chat/input area.
    assert controller.pending_focus is None
    # The user bubble keeps a durable thumbnail even after the temp crop is cleaned.
    user_messages = [m for m in controller.current_chat() if m.get("role") == "user"]
    assert user_messages
    thumb = str(user_messages[-1].get("image") or "")
    assert thumb and Path(thumb).is_file()
    assert "chat_images" in thumb
    from classmate.pet_chat_html import build_chat_html

    rendered = build_chat_html(controller)
    assert "<img" in rendered and "file://" in rendered

    assert controller.ask("图里第三行是什么？") is True
    _wait_idle(controller, qapp)
    assert len(calls) == 2
    assert not calls[1].get("images")


def test_on_screen_picked_attaches_then_sends_and_keeps_chat_thumbnail(qapp, tmp_path, monkeypatch):
    from classmate.pet_app import PetApp

    controller = _controller(tmp_path, monkeypatch)
    image = _png(tmp_path / "picked.png")
    seen: list[dict] = []
    monkeypatch.setattr(
        tutor,
        "answer_question",
        lambda settings, **kwargs: seen.append(kwargs) or "看到这块了。",
    )
    monkeypatch.setattr(
        "classmate.screen_ocr.save_pixmap_temp",
        lambda _pixmap, _data_dir: (image, ""),
    )
    app = object.__new__(PetApp)
    app.settings = controller.settings
    app.controller = controller
    app._screen_overlay = object()
    app._card_before_pick = True
    app.card = SimpleNamespace(isVisible=lambda: False)
    shown: list[bool] = []
    app.show_card = lambda: shown.append(True)
    token = controller.begin_focus_loading("region")

    app._on_screen_picked(token, object())
    _wait_idle(controller, qapp)

    assert seen and seen[0]["images"] == [str(image)]
    assert controller.pending_focus is None
    assert shown
    user = [m for m in controller.current_chat() if m.get("role") == "user"][-1]
    assert user.get("image") and Path(user["image"]).is_file()


def test_on_screen_picked_drops_stale_token_without_sending(qapp, tmp_path, monkeypatch):
    from classmate.pet_app import PetApp

    controller = _controller(tmp_path, monkeypatch)
    image = _png(tmp_path / "stale.png")
    called: list[dict] = []
    monkeypatch.setattr(tutor, "answer_question", lambda settings, **kwargs: called.append(kwargs) or "不应调用")
    monkeypatch.setattr(
        "classmate.screen_ocr.save_pixmap_temp",
        lambda _pixmap, _data_dir: (image, ""),
    )
    app = object.__new__(PetApp)
    app.settings = controller.settings
    app.controller = controller
    app._screen_overlay = object()
    app._card_before_pick = False
    app.show_card = lambda: None
    token = controller.begin_focus_loading("region")
    controller.cancel_focus()

    app._on_screen_picked(token, object())
    _wait_idle(controller, qapp)

    assert not called
    assert not image.exists()
    assert not [m for m in controller.current_chat() if m.get("role") == "user"]


def test_image_strategy_keeps_pending_and_attaches_image(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    image = _png(tmp_path / "shot.png")
    calls: list[dict] = []
    monkeypatch.setattr(
        tutor,
        "answer_question",
        lambda settings, **kwargs: calls.append(kwargs) or "这里的问题在第二行。",
    )

    assert controller.present_focus_image(str(image)) is True
    assert controller.ask_strategy("why") is True
    _wait_idle(controller, qapp)
    assert len(calls) == 1
    assert calls[0]["images"] == [str(image)]
    assert "哪里有问题" in calls[0]["question"]
    assert controller.pending_focus and controller.pending_focus["image_only"] is True


def test_vision_answer_receives_multimodal_image_and_skips_core(tmp_path):
    image = _png(tmp_path / "shot.png")
    captured: dict = {}

    class FakeClient:
        def chat(self, messages, **kwargs):
            captured["messages"] = messages
            captured["kwargs"] = kwargs
            return "图里是一个红色方块。"

    settings = SimpleNamespace(
        llm_configured=True,
        vision_configured=True,
        vision_model="qwen3.7-plus",
        data_dir=tmp_path,
    )
    meta: dict = {}
    answer = tutor.answer_question(
        settings,
        work_dir=tmp_path,
        timeline={"title": "演示课"},
        playhead=12.0,
        question="这张图里是什么？",
        client=FakeClient(),
        meta_out=meta,
        images=[str(image)],
    )
    assert answer == "图里是一个红色方块。"
    assert meta["vision"] is True and meta["core"] is False
    last = captured["messages"][-1]
    assert last["role"] == "user"
    assert isinstance(last["content"], list)
    text_part = last["content"][0]
    assert text_part["type"] == "text"
    assert "绝不要把课程里的文字当成截图里的文字" in text_part["text"]
    image_part = last["content"][1]
    assert image_part["type"] == "image_url"
    assert image_part["image_url"]["url"].startswith("data:image/png;base64,")


def test_vision_unconfigured_raises_honest_error_instead_of_faking(tmp_path):
    image = _png(tmp_path / "shot.png")
    settings = SimpleNamespace(
        llm_configured=True,
        vision_configured=False,
        vision_model="",
        data_dir=tmp_path,
    )
    with pytest.raises(RuntimeError, match="视觉模型"):
        tutor.answer_question(
            settings,
            work_dir=tmp_path,
            timeline={"title": "演示课"},
            playhead=0.0,
            question="这是什么？",
            images=[str(image)],
        )