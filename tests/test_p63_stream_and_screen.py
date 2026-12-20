import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace

import httpx

from classmate import chat_reply, profile
from classmate.api_fast.schemas import ExplanationRequest
from classmate.api_fast.routers import tutor as tutor_router
from classmate.config import Settings
from classmate.llm import OpenAICompatibleClient
from classmate.profile import ProfileStore
from classmate.tutor import answer_image_data_url, intent

ROOT = Path(__file__).resolve().parent.parent
PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAFgwJ/lK3Q6wAAAABJRU5ErkJggg=="
)


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        root=tmp_path,
        data_dir=tmp_path / "data",
        llm_base_url="https://example.test/v1",
        llm_api_key="k",
        text_model="text-model",
        enable_vision=True,
        vision_model="vision-model",
        vision_base_url="https://example.test/v1",
        vision_api_key="vk",
    )


def test_openai_compatible_chat_stream_yields_provider_deltas(tmp_path):
    body = (
        'data: {"choices":[{"delta":{"content":"你"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"好"}}]}\n\n'
        'data: {"choices":[],"usage":{"prompt_tokens":3,"completion_tokens":2,"total_tokens":5}}\n\n'
        "data: [DONE]\n\n"
    ).encode("utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert payload["stream"] is True
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    client = OpenAICompatibleClient(_settings(tmp_path), transport=httpx.MockTransport(handler))
    pieces = list(client.chat_stream([{"role": "user", "content": "hi"}], max_tokens=8, retries=0))
    assert pieces == ["你", "好"]
    assert client.usage["calls"] == 1
    assert client.usage["total_tokens"] == 5
    client.close()


def test_chat_reply_streams_pieces_and_returns_final():
    class FakeStreamingClient:
        def chat_stream(self, messages, **kwargs):
            yield "我在"
            yield "呢。"

    seen: list[str] = []
    result = chat_reply.chat_reply(
        SimpleNamespace(llm_configured=True),
        "随便说点啥",
        client=FakeStreamingClient(),
        on_delta=seen.append,
    )
    assert seen == ["我在", "呢。"]
    assert result.reply == "我在呢。"
    assert result.source == "通用"


def test_answer_image_data_url_sends_crop_to_vision_and_streams(tmp_path, monkeypatch):
    captured: dict = {}

    class FakeVision:
        def chat_stream(self, messages, **kwargs):
            captured["messages"] = messages
            captured["kwargs"] = kwargs
            yield "图里"
            yield "是个方框。"

    settings = _settings(tmp_path)
    monkeypatch.setattr("classmate.llm.get_shared_vision_client", lambda s: FakeVision())
    seen: list[str] = []
    result = answer_image_data_url(
        settings,
        "data:image/png;base64," + PNG_B64,
        "这块是什么？",
        on_delta=seen.append,
    )
    assert seen == ["图里", "是个方框。"]
    assert result["answer"] == "图里是个方框。"
    assert result["mode"] == "vision"
    assert result["source_kind"] == "screen"
    assert result["anchors"] == []
    last = captured["messages"][-1]
    assert last["role"] == "user"
    assert any(part.get("type") == "image_url" for part in last["content"])
    text_prompt = last["content"][0]["text"]
    assert "只转写" not in text_prompt
    assert "不要主动扯课程笔记" in text_prompt
    assert captured["kwargs"]["model"] == "vision-model"


class _FakeRequest:
    async def is_disconnected(self) -> bool:
        return False


async def _collect(gen) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    async for chunk in gen:
        if not chunk.startswith("event:"):
            continue
        lines = [line for line in chunk.strip().splitlines() if line]
        name = lines[0].split("event:", 1)[1].strip()
        data = json.loads(lines[1].split("data:", 1)[1].strip())
        events.append((name, data))
    return events


def test_image_stream_router_emits_real_deltas_before_done(monkeypatch):
    calls: list[dict] = []

    def fake_image(settings, image, question, *, history=None, on_delta=None):
        calls.append({"image": image, "question": question, "history": history})
        on_delta("这块")
        on_delta("是代码。")
        return {
            "id": "screen_test",
            "answer": "这块是代码。",
            "anchors": [],
            "citations": [],
            "concept": "截图",
            "grounded": False,
            "mode": "vision",
            "degraded": False,
            "level": "",
            "strategy": "",
            "source_kind": "screen",
        }

    monkeypatch.setattr(tutor_router, "answer_image_data_url", fake_image)
    payload = ExplanationRequest(question="这块是什么？", image="data:image/png;base64," + PNG_B64)
    events = asyncio.run(
        _collect(
            tutor_router.explanation_events(
                _FakeRequest(), None, None, payload, settings=_settings(Path("."))
            )
        )
    )
    names = [name for name, _ in events]
    assert names[0] == "status"
    assert "delta" in names and names[-1] == "done"
    streamed = "".join(data["text"] for name, data in events if name == "delta")
    assert streamed == "这块是代码。"
    done = events[-1][1]
    assert done["mode"] == "vision" and done["answer"] == "这块是代码。"
    assert calls and calls[0]["image"].startswith("data:image/png;base64,")


def test_casual_wake_word_streams_chat_not_note_explanation(monkeypatch):
    calls: list[dict] = []

    def fake_chat(settings, question, **kwargs):
        calls.append({"question": question, "kwargs": kwargs})
        kwargs["on_delta"]("我在呢，")
        kwargs["on_delta"]("怎么啦？")
        return chat_reply.ChatReply("我在呢，怎么啦？", "通用", False)

    monkeypatch.setattr(tutor_router.chat_reply, "chat_reply", fake_chat)
    payload = ExplanationRequest(question="小页小页", media_id="run_x", use_model=True)
    events = asyncio.run(
        _collect(
            tutor_router.explanation_events(
                _FakeRequest(), None, None, payload, settings=_settings(Path("."))
            )
        )
    )
    names = [name for name, _ in events]
    assert names[-1] == "done"
    done = events[-1][1]
    assert done["mode"] == "chat"
    assert done["source_kind"] == "chat"
    assert done["answer"] == "我在呢，怎么啦？"
    assert done["anchors"] == []
    assert len(calls) == 1


def test_intent_wake_words_and_casual_statements_are_chat():
    for text in (
        "小页小页",
        "小页",
        "小夜小夜",
        "我只是教一下你并没有干什么",
        "别背笔记",
        "表演一个才艺",
        "唱首歌",
    ):
        assert intent.classify_intent(text, has_run=True, settings=None, allow_llm=False) == "chat"
    for text in ("结构体 tag 是干嘛的", "这段代码为什么报错"):
        assert intent.classify_intent(text, has_run=True, settings=None, allow_llm=False) == "study"


def test_perform_request_falls_back_to_a_short_non_course_reply():
    reply = chat_reply.fallback_chat_reply("表演一个才艺")
    assert reply
    assert "笔记" not in reply and "结构体" not in reply and "JSON" not in reply
    messages = chat_reply.build_chat_messages("表演一个才艺", course_title="Go 结构体")
    system = messages[0]["content"]
    assert "Go 结构体" not in system


def test_profile_store_skips_down_local_service_fast(tmp_path, monkeypatch):
    store = ProfileStore(_settings(tmp_path))
    monkeypatch.setattr(
        store,
        "_http",
        lambda: (_ for _ in ()).throw(AssertionError("HTTP must not be attempted while breaker is open")),
    )
    profile._http_down_until[store._http_key] = time.monotonic() + 60
    started = time.monotonic()
    updated = store.add_pitfall("panic", "bad tag")
    assert time.monotonic() - started < 0.5
    assert any(item.get("error") == "panic" for item in updated.get("pitfalls_hit", []))
    store.close()


def test_web_capture_is_full_viewport_overlay_not_small_preview_modal():
    hook = (ROOT / "web/src/features/classroom/hooks/useFocusCapture.ts").read_text(encoding="utf-8")
    overlay = (ROOT / "web/src/features/classroom/components/CaptureOverlay.tsx").read_text(encoding="utf-8")
    selection_hook = (ROOT / "web/src/features/classroom/hooks/useCaptureSelection.ts").read_text(encoding="utf-8")
    panel = (ROOT / "web/src/features/classroom/components/FocusCapturePanel.tsx").read_text(encoding="utf-8")
    chat_hook = (ROOT / "web/src/features/classroom/hooks/useClassroomChat.ts").read_text(encoding="utf-8")
    session_types = (ROOT / "web/src/features/classroom/services/chatSessionTypes.ts").read_text(encoding="utf-8")
    runner = (ROOT / "web/src/features/classroom/services/explainRunner.ts").read_text(encoding="utf-8")
    css = (ROOT / "web/src/styles/capture.css").read_text(encoding="utf-8")
    assert "postFocusCapture" not in hook
    # Opening the panel grabs the screen immediately; there is no "pick source" step.
    assert "void pickDisplay()" in hook
    assert "CaptureSourceStage" not in panel
    assert "capture-panel" not in panel
    assert "capture-overlay" in overlay and "capture-shot" in overlay
    assert "capture-selbox" in overlay
    assert "position: fixed" in css and "inset: 0" in css
    assert "就这块问小页" in overlay
    assert "selected && boxStyle" in overlay  # selection box only exists after the user draws
    assert "selected && !busy && !disabled" in overlay
    assert "onSend(cropped.toDataURL" in selection_hook
    assert "image?: string" in session_types
    assert "image?: string" not in chat_hook  # hook stays within the code-audit line budget
    assert "image: input.image" in runner