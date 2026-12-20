"""Offscreen tests for lightweight model-backed small talk on the desktop pet.

Study questions still go through ``tutor.answer_question``. These tests cover
the chat intent only: configured model path, fallback on model failure / empty
reply, the unconfigured path, and that waiting for the chat model neither
blocks ``busy`` nor touches voice / recording state. No real network call is
made; the LLM client is injected or stubbed.
"""

from __future__ import annotations

import json
import os
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from classmate import chat_reply, tutor
from classmate.config import Settings
from classmate.pet_controller import PetController
from classmate.tutor import intent


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication(["pytest-pet-chat"])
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
    """Stand-in for the study path; records ``answer_question`` calls."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.answer = "这一段讲清楚了。"

    def answer_question(self, settings, **kwargs):
        self.calls.append(kwargs)
        return self.answer


class FakeChatClient:
    """Injected LLM client: records the call contract, can block or raise."""

    def __init__(self, reply: str = "我在呢，怎么啦？") -> None:
        self.reply = reply
        self.exc: Exception | None = None
        self.gate: threading.Event | None = None
        self.calls: list[dict] = []

    def chat(self, messages, *, max_tokens, temperature, timeout, retries):
        self.calls.append(
            {
                "messages": messages,
                "max_tokens": max_tokens,
                "temperature": temperature,
                "timeout": timeout,
                "retries": retries,
            }
        )
        if self.gate is not None:
            self.gate.wait(5.0)
        if self.exc is not None:
            raise self.exc
        return self.reply

    def close(self) -> None:
        pass


def _controller(
    tmp_path,
    monkeypatch,
    *,
    configured: bool,
    force_chat: bool = True,
) -> tuple[PetController, FakeTutor, FakeChatClient]:
    settings = Settings(
        data_dir=tmp_path / "data",
        llm_base_url="http://bridge.local" if configured else "",
        llm_api_key="test-key" if configured else "",
    )
    _make_run(settings, "demo", "结构体")
    fake_tutor = FakeTutor()
    monkeypatch.setattr(tutor, "answer_question", fake_tutor.answer_question)
    monkeypatch.setattr(tutor, "note_markdown", lambda _dir: "# 笔记\n结构体")
    monkeypatch.setattr(tutor, "record_explanation_verdict", lambda *a, **k: True)
    if force_chat:
        # Keep these tests on the chat intent; the real classifier is covered
        # by test_intent.py / test_focus_flow.py.
        monkeypatch.setattr(
            intent,
            "classify_intent",
            lambda text, *, has_run=True, settings=None, **kwargs: "chat",
        )
    fake_client = FakeChatClient()
    monkeypatch.setattr(chat_reply, "_default_client", lambda settings: fake_client)
    controller = PetController(settings, hotkey_spec="")
    controller.select_manual(
        {"run_id": "demo", "title": "结构体", "work_dir": str(settings.data_dir / "videos" / "demo")}
    )
    return controller, fake_tutor, fake_client


def _wait_chat(controller: PetController, qapp, timeout: float = 4.0) -> dict:
    """Poll until the assistant chat message lands; return it."""
    deadline = time.time() + timeout
    last: dict = {}
    while time.time() < deadline:
        qapp.processEvents()
        history = controller.current_chat()
        if history and history[-1]["role"] == "assistant":
            last = history[-1]
            break
        time.sleep(0.02)
    qapp.processEvents()
    return last


# -- 1. configured model path ---------------------------------------------


def test_configured_model_replies_naturally(qapp, tmp_path, monkeypatch):
    controller, fake_tutor, fake_client = _controller(tmp_path, monkeypatch, configured=True)
    ready: list[dict] = []
    controller.answerReady.connect(lambda payload: ready.append(payload))

    assert controller.ask("小夜 小夜") is True
    answer = _wait_chat(controller, qapp)

    assert answer["content"] == "我在呢，怎么啦？"
    assert "和课程无关" not in answer["content"]
    assert answer["source"] == "通用"
    # The study tutor must not be touched for a chat turn.
    assert fake_tutor.calls == []

    assert len(fake_client.calls) == 1
    call = fake_client.calls[0]
    messages = call["messages"]
    assert messages[0]["role"] == "system"
    assert "小页" in messages[0]["content"]
    assert messages[1]["role"] == "user"
    assert messages[1]["content"] == "小夜 小夜"
    assert call["max_tokens"] == chat_reply.CHAT_MAX_TOKENS
    assert call["temperature"] == chat_reply.CHAT_TEMPERATURE
    assert call["timeout"] == chat_reply.CHAT_TIMEOUT
    assert call["retries"] == 0

    assert ready and ready[-1]["intent"] == "chat"
    assert ready[-1]["from_model"] is True


# -- 2. model failure / empty reply falls back to rules ------------------


def test_model_exception_falls_back_to_rule(qapp, tmp_path, monkeypatch):
    controller, fake_tutor, fake_client = _controller(tmp_path, monkeypatch, configured=True)
    fake_client.exc = RuntimeError("模型超时")

    assert controller.ask("小夜 小夜") is True
    answer = _wait_chat(controller, qapp)

    # Fallback stays natural, without the old preamble.
    assert answer["content"] == "我在呢，怎么啦？"
    assert "和课程无关" not in answer["content"]
    assert answer["source"] == "通用"
    assert fake_tutor.calls == []


def test_empty_model_reply_falls_back_to_rule(qapp, tmp_path, monkeypatch):
    controller, fake_tutor, fake_client = _controller(tmp_path, monkeypatch, configured=True)
    fake_client.reply = "   "

    assert controller.ask("小夜 小夜") is True
    answer = _wait_chat(controller, qapp)

    assert answer["content"] == "我在呢，怎么啦？"
    assert answer["source"] == "通用"
    assert fake_tutor.calls == []


def test_keyword_rule_reply_still_matches(qapp, tmp_path, monkeypatch):
    controller, _, fake_client = _controller(tmp_path, monkeypatch, configured=True)
    fake_client.reply = "你好呀，今天听课顺不顺？"

    assert controller.ask("你好") is True
    answer = _wait_chat(controller, qapp)

    assert answer["content"] == "你好呀，今天听课顺不顺？"
    assert "和课程无关" not in answer["content"]


# -- 3. unconfigured model: no client, direct rule reply -------------------


def test_unconfigured_builds_no_client(qapp, tmp_path, monkeypatch):
    constructed: list[bool] = []

    def _blocking_factory(settings):
        constructed.append(True)
        raise AssertionError("未配置模型时不应构造 LLM 客户端")

    controller, fake_tutor, _ = _controller(tmp_path, monkeypatch, configured=False)
    monkeypatch.setattr(chat_reply, "_default_client", _blocking_factory)

    assert controller.ask("小夜 小夜") is True
    answer = _wait_chat(controller, qapp)

    assert answer["content"] == "我在呢，怎么啦？"
    assert answer["source"] == "通用"
    assert constructed == []
    assert fake_tutor.calls == []


# -- 4. chat wait does not block busy or touch voice state -----------------


def test_chat_wait_does_not_block_busy_or_voice(qapp, tmp_path, monkeypatch):
    controller, fake_tutor, fake_client = _controller(tmp_path, monkeypatch, configured=True)
    gate = threading.Event()
    fake_client.gate = gate
    ready: list[dict] = []
    controller.answerReady.connect(lambda payload: ready.append(payload))

    # Snapshot the voice / recording flags before the chat call.
    recording_before, voice_busy_before = controller.recording, controller.voice_busy
    recorder_before = controller.recorder

    started = time.monotonic()
    assert controller.ask("小夜 小夜") is True
    elapsed = time.monotonic() - started

    # Returns quickly; busy is not held for the chat wait.
    assert elapsed < 1.0
    assert controller.busy is False
    assert controller.recording == recording_before
    assert controller.voice_busy == voice_busy_before
    assert controller.recorder is recorder_before
    # No assistant answer has landed while the model is blocked.
    history = controller.current_chat()
    assert history and history[-1]["role"] == "user"
    assert ready == []

    # Release the model call; the answer arrives on the controller thread.
    gate.set()
    answer = _wait_chat(controller, qapp)

    assert answer["content"] == "我在呢，怎么啦？"
    assert "和课程无关" not in answer["content"]
    assert ready and ready[-1]["intent"] == "chat"
    assert controller.busy is False
    assert controller.recording == recording_before
    assert controller.voice_busy == voice_busy_before
    assert fake_tutor.calls == []


# -- 5. study path still goes through the tutor ----------------------------


def test_study_turn_still_uses_tutor(qapp, tmp_path, monkeypatch):
    controller, fake_tutor, fake_client = _controller(tmp_path, monkeypatch, configured=True)

    # A focus-driven turn bypasses intent routing and always goes to the tutor.
    assert controller.ask(
        "结构体 tag 是干嘛的",
        focus_context={"content": "结构体是自定义类型。", "kind": "text", "section": "枚举"},
    ) is True
    deadline = time.time() + 4.0
    while controller.busy and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.02)
    qapp.processEvents()

    assert len(fake_tutor.calls) == 1
    assert fake_tutor.calls[0]["question"] == "结构体 tag 是干嘛的"
    # The chat model client was never invoked for the study turn.
    assert fake_client.calls == []
