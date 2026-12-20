"""P6.3 round-5 feedback: presence chat, capture viewport/cancel/reopen UX."""

from pathlib import Path

from classmate.chat_reply import build_chat_messages, fallback_chat_reply
from classmate.tutor.intent import classify_intent

ROOT = Path(__file__).resolve().parent.parent


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_presence_check_is_chat_not_course_answer():
    for text in (
        "小叶小叶,听得到我说话吗?",
        "小页，能听到我说话吗",
        "听得到吗",
        "能听见吗",
        "小叶小叶，你吃饭了吗",
        "小页小页，在吗",
    ):
        assert classify_intent(text, has_run=True, settings=None, allow_llm=False) == "chat", text


def test_real_study_questions_still_route_to_course_tutor():
    for text in (
        "小页小页，结构体 tag 是干嘛的",
        "这段代码为什么报错",
        "小页小页，这个怎么用",
    ):
        assert classify_intent(text, has_run=True, settings=None, allow_llm=False) == "study", text


def test_presence_chat_reply_and_prompt_do_not_force_lesson_notes():
    assert "听得到" in fallback_chat_reply("小叶小叶,听得到我说话吗?")
    messages = build_chat_messages("小叶小叶,听得到我说话吗?", course_title="Go 结构体")
    joined = "\n".join(item["content"] for item in messages)
    assert "Go 结构体" not in joined
    assert "听得到" in joined and "别主动提课程" in joined


def test_capture_overlay_is_portaled_with_capturing_feedback_and_cancel():
    panel = _read("web/src/features/classroom/components/FocusCapturePanel.tsx")
    overlay = _read("web/src/features/classroom/components/CaptureOverlay.tsx")
    hook = _read("web/src/features/classroom/hooks/useFocusCapture.ts")
    css = _read("web/src/styles/capture.css")
    assert "createPortal" in panel and "document.body" in panel
    assert "正在截屏" in panel and "取消截图" in panel
    assert "capture-capturing-layer" in panel and "capture-capturing-layer" in css
    assert "取消截图" in overlay and "capture-tool capture-cancel" in overlay
    # Prompt is shown first, hidden for the actual physical grab, then the frame opens.
    assert hook.index("setGrabbing(false)") < hook.index("afterPaint(120)") < hook.index("setGrabbing(true)")
    assert hook.index("setGrabbing(true)") < hook.index("afterPaint(80)") < hook.index("postScreenShot()")
    assert 'event.key !== "Escape"' in hook
    assert 'document.body.style.overflow = "hidden"' in hook
    assert "decodeViewportShot" in hook


def test_desktop_capture_crops_to_browser_page_viewport_not_whole_desktop():
    frame = _read("web/src/features/classroom/services/captureFrame.ts")
    geometry = _read("web/src/features/classroom/services/captureGeometry.ts")
    screen_shot = _read("classmate/screen_shot.py")
    assert "viewportCropRect(full.width, full.height, readViewportMetrics())" in frame
    assert "cropCanvas(full, rect)" in frame
    assert "outerHeight - m.innerHeight" in geometry
    assert "const border = Math.max(0, m.outerWidth - m.innerWidth);" in geometry
    assert "m.screenX + border / 2" in geometry
    assert "left >= m.screenWidth - 40" in geometry  # window hanging over taskbar still crops, clamped
    assert "return null" in geometry  # implausible/headless metrics fall back to full frame
    assert "DEFAULT_MAX_SIDE = 1920" in screen_shot


def test_second_screenshot_entry_stays_enabled_while_answer_streams():
    pick = _read("web/src/features/classroom/components/FocusPickRow.tsx")
    chat = _read("web/src/features/classroom/components/ClassroomChat.tsx")
    overlay = _read("web/src/features/classroom/components/CaptureOverlay.tsx")
    assert pick.count("disabled={captureDisabled}") >= 2
    assert "captureDisabled={!note}" in chat
    assert "disabled={!note || asking}" in chat
    assert "等小页答完这题" in overlay