"""Offscreen tests for the P1–P3 pet polish work.

Covers blink frames and non-mirrored motion, throw physics, grounded quiz
extraction and grading, wrong-answer review queue + daily reminder, focus
journal summaries, and the app/card integration (quiz tab, quick care menu,
quiet-mode foreground privacy gate).
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from classmate import pet_controller, tutor
from classmate.archive import Archive
from classmate.config import Settings
from classmate.pet_animations import ACTIONS, FRAME_FILES, POSES, compute_pose, get_action
from classmate.pet_app import QUICK_INTERACTS, PetApp
from classmate.pet_journal import record_focus_event, summarize_focus, summary_line
from classmate.pet_physics import (
    BOUNCE_MIN_SPEED,
    MAX_LAUNCH_SPEED,
    MIN_THROW_SPEED,
    is_settled,
    launch,
    launch_velocity,
    predict_bbox,
    settle_immediately,
    step_throw,
)
from classmate.pet_review import (
    ReviewItem,
    build_review_queue,
    concept_for_exercise,
    load_review_state,
    pick_daily_reminder,
    prioritize_exercises,
    record_review_pass,
)
from classmate.structured_quiz import (
    StructuredQuestion,
    build_note_questions,
    grade_structured,
    quiz_result_html,
)

QUIZ_NOTE = """# 笔记

## 1. 把结构体转成 JSON

先建一个结构体变量，再调 `json.Marshal` 把它变成 JSON 字节切片。
反过来把字节切片变回结构体要用 `json.Unmarshal`。
序列化通常在 `encoding/json` 包里完成。

## 2. 改了会怎样

改了会怎样：如果不先检查 err 就调用 `json.Marshal`，可能会拿到空结果。
调试时也可以用 `%+v` 打印结构体看看字段。

## 练习

练习：把这里的 `json.Marshal` 改一改。
"""


def _make_settings(tmp_path: Path) -> Settings:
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
    return data


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication(["pytest-pet-polish"])
    yield app


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setattr(tutor, "answer_question", lambda *a, **k: "ok")
    monkeypatch.setattr(pet_controller, "capture_foreground", lambda: {})
    return _make_settings(tmp_path)


@pytest.fixture
def pa(qapp, settings):
    app = PetApp(settings, hotkey_spec="", hidden=True)
    app.controller.refresh()
    yield app
    app.shutdown()
    qapp.processEvents()


# -- P1: blink frame + non-mirrored motion ------------------------------


def test_manifest_lists_frames_keyframes_and_actions():
    manifest_path = Path(__file__).resolve().parents[1] / "assets" / "pet" / "manifest.json"
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert data["canvas"]["width"] == 512 and data["canvas"]["height"] == 512
    assert "idle_blink" in data["frames"]
    assert set(data["actions"]) == set(ACTIONS)
    idle = data["actions"]["idle"]
    assert idle["keyframes"] and idle["keyframes"][0]["pose"] == "idle_blink"
    assert (manifest_path.parent / data["frames"]["idle_blink"]).exists()


def test_idle_blinks_and_no_action_mirrors_the_whole_sprite(qapp):
    assert "idle_blink" in FRAME_FILES
    assert compute_pose("idle", 1.62).pose == "idle_blink"
    assert compute_pose("idle", 0.4).pose == "idle"
    # Keyframe only applies inside its window.
    assert compute_pose("idle", 1.80).pose == "idle"
    for key, spec in ACTIONS.items():
        for i in range(24):
            frame = compute_pose(key, spec.duration * i / 24.0, loop=True)
            assert frame.pose in POSES or frame.pose in FRAME_FILES
            assert not getattr(frame, "mirror", False), f"{key} must not flip the whole sprite"


def test_idle_and_read_emit_wind_for_hair_ribbon_sway(qapp):
    winds = [compute_pose("idle", t).wind for t in (0.1, 0.4, 0.7, 1.0)]
    assert any(abs(w) > 0.02 for w in winds), "breathing should drive gentle layer sway"
    read_winds = [compute_pose("read", t).wind for t in (0.2, 0.6, 1.0, 1.4)]
    assert any(abs(w) > 0.02 for w in read_winds)
    assert get_action("idle").duration > 0


# -- P2: throw physics --------------------------------------------------


def test_throw_velocity_gate_and_clamp():
    assert launch_velocity(10.0, 20.0) is None
    assert launch_velocity(float("nan"), 400.0) is None
    assert launch_velocity(0.0, MIN_THROW_SPEED) is not None
    vx, vy = launch_velocity(10000.0, 10000.0)
    assert abs((vx * vx + vy * vy) ** 0.5 - MAX_LAUNCH_SPEED) < 1e-3


def test_throw_falls_bounces_and_settles_inside_screen():
    bounds = (0.0, 0.0, 1280.0, 720.0)
    body = launch(600.0, 200.0, 900.0, -500.0)
    assert body is not None
    saw_wall = False
    for _ in range(1200):
        prev = body
        body = step_throw(body, 1.0 / 60.0, bounds, 160.0, 160.0)
        if prev.x > 0 and body.x == bounds[2] - 160.0:
            saw_wall = True
        left, top, right, bottom = predict_bbox(body, bounds, 160.0, 160.0)
        assert left >= 0 and top >= 0 and right <= 1280.0 + 1e-6 and bottom <= 720.0 + 1e-6
        if is_settled(body):
            break
    assert is_settled(body)
    assert body.bounces >= 1 and body.y == pytest.approx(720.0 - 160.0)
    assert saw_wall
    assert BOUNCE_MIN_SPEED > 0

    snapped = settle_immediately(launch(5000.0, -300.0, 400.0, 0.0), bounds, 160.0, 160.0)
    assert snapped.x == 1280.0 - 160.0 and snapped.y == 0.0 and is_settled(snapped)


# -- P3: structured quiz ------------------------------------------------


def test_structured_quiz_extracts_grounded_questions_from_note():
    questions = build_note_questions(QUIZ_NOTE, limit=6)
    assert questions, "note should yield at least one grounded question"
    confirmed = [q for q in questions if q.certainty == "confirmed"]
    assert confirmed
    q = next(q for q in confirmed if q.answer_text == "json.Marshal")
    assert "____" in q.prompt and "`json.Marshal`" not in q.prompt
    assert len(q.options) == 4 and len(set(q.options)) == 4
    assert q.options[q.answer_index] == "json.Marshal"
    assert "json.Marshal" in q.explanation
    assert q.source_anchor.startswith("1. 把结构体转成 JSON") or "第" in q.source_anchor
    assert "练习" not in q.source_anchor

    right = grade_structured(q, q.answer_index)
    assert right["verdict"] == "correct" and right["correct"] is True
    wrong_index = (q.answer_index + 1) % 4
    wrong = grade_structured(q, wrong_index)
    assert wrong["verdict"] == "incorrect" and wrong["correct"] is False
    assert grade_structured(q, None)["verdict"] == "uncertain"
    html_out = quiz_result_html(q, right)
    assert "来源：" in html_out and "正确答案" in html_out

    uncertain_note = "## 改了会怎样\n改了会怎样：如果不先检查 err 就调用 `foo.Bar` 可能出错。\n"
    sparse = build_note_questions(uncertain_note, limit=3)
    assert len(sparse) == 1 and sparse[0].certainty == "uncertain"
    graded = grade_structured(sparse[0], 0)
    assert graded["verdict"] == "uncertain" and graded["correct"] is None


def test_structured_quiz_html_escapes_html():
    q = StructuredQuestion(
        key="k",
        kind="cloze",
        title="<b>t</b>",
        prompt="p",
        options=("a", "b", "c", "d"),
        answer_index=0,
        answer_text="<script>x</script>",
        explanation="<img src=x onerror=1>",
        source_anchor="<i>src</i>",
    )
    html_out = quiz_result_html(q, {"verdict": "correct", "title": "<b>ok</b>", "answer_index": 0,
                                    "answer_text": q.answer_text, "explanation": q.explanation,
                                    "source_anchor": q.source_anchor})
    assert "<script>" not in html_out and "&lt;script&gt;" in html_out
    assert "<img" not in html_out and "&lt;img" in html_out


def test_structured_quiz_html_order_and_long_answer_truncation():
    q = StructuredQuestion(
        key="k",
        kind="cloze",
        title="t",
        prompt="p",
        options=("a", "b", "c", "d"),
        answer_index=0,
        answer_text="x" * 60,
        explanation="解析：先检查 err 再调用 Marshal。",
        source_anchor="结构体 · 第 1 段",
        certainty="confirmed",
    )
    html_out = quiz_result_html(q, {"verdict": "correct", "title": "答对啦！", "answer_index": 0,
                                     "answer_text": q.answer_text, "explanation": q.explanation,
                                     "source_anchor": q.source_anchor})
    assert html_out.index("答对啦") < html_out.index("正确答案")
    assert html_out.index("正确答案") < html_out.index("解析")
    assert html_out.index("解析") < html_out.index("来源")
    assert "…" in html_out  # over-long answer text is truncated


# -- P3: wrong-answer review queue --------------------------------------


def _rows():
    return [
        {"id": 1, "exercise_key": "k_a", "run_id": "demo", "question": "A 第一遍", "passed": 0,
         "verdict": "incorrect", "feedback": "错", "code": "a", "created_at": "2026-12-16T09:00:00"},
        {"id": 2, "exercise_key": "k_b", "run_id": "demo", "question": "B 通过", "passed": 1,
         "verdict": "correct", "feedback": "对", "code": "b", "created_at": "2026-12-16T09:01:00"},
        {"id": 3, "exercise_key": "k_a", "run_id": "demo", "question": "A 第二遍", "passed": 0,
         "verdict": "incorrect", "feedback": "又错", "code": "a2", "created_at": "2026-12-16T09:02:00"},
        {"id": 4, "exercise_key": "k_b", "run_id": "demo", "question": "B 又错", "passed": 0,
         "verdict": "incorrect", "feedback": "错", "code": "b2", "created_at": "2026-12-16T09:03:00"},
        {"id": 5, "exercise_key": "k_c", "run_id": "demo", "question": "C 不确定", "passed": 0,
         "verdict": "uncertain", "feedback": "", "code": "", "created_at": "2026-12-16T09:04:00"},
    ]


def test_review_queue_aggregates_since_last_pass_and_prioritizes():
    queue = build_review_queue(_rows(), run_id="demo")
    keys = [item.exercise_key for item in queue]
    assert keys == ["k_a", "k_b"]
    by_key = {item.exercise_key: item for item in queue}
    assert by_key["k_a"].fail_count == 2 and by_key["k_a"].last_feedback == "又错"
    assert by_key["k_b"].fail_count == 1, "pass resets the wrong streak"
    assert build_review_queue(_rows(), run_id="other") == []
    assert build_review_queue(
        [*_rows(), {"id": 6, "exercise_key": "k_a", "run_id": "demo", "passed": 1, "verdict": "correct"}],
        run_id="demo",
    ) == [item for item in build_review_queue(
        [*_rows(), {"id": 6, "exercise_key": "k_a", "run_id": "demo", "passed": 1, "verdict": "correct"}],
        run_id="demo",
    ) if item.exercise_key == "k_b"]

    class Ex:
        def __init__(self, key):
            self.key = key
            self.title = "标题"
            self.source = "出处"

    exercises = [Ex("x"), Ex("k_b"), Ex("y"), Ex("k_a")]
    ordered, wrong_keys = prioritize_exercises(exercises, queue)
    assert wrong_keys == {"k_a", "k_b"}
    assert [ex.key for ex in ordered] == ["k_b", "k_a", "x", "y"]
    assert concept_for_exercise(exercises[0]) == "标题"


def test_daily_review_reminder_fires_once_per_day_and_records_state():
    queue = build_review_queue(_rows(), run_id="demo")
    item, state = pick_daily_reminder(queue, {"version": 1, "reminded": {}, "mastered": {}}, "2026-12-16")
    assert item is not None and item.exercise_key == "k_a"
    assert state["last_ping"] == "2026-12-16"
    again, same = pick_daily_reminder(queue, state, "2026-12-16")
    assert again is None and same == state
    next_day, state2 = pick_daily_reminder(queue, state, "2026-12-17")
    assert next_day is not None and state2["last_ping"] == "2026-12-17"


def test_record_review_pass_writes_concept_and_mastered_marker(tmp_path, settings, monkeypatch):
    calls: list[str] = []

    class FakeStore:
        def __init__(self, settings):
            self.settings = settings

        def add_learned_concept(self, concept):
            calls.append(concept)

        def close(self):
            calls.append("closed")

    import classmate.profile as profile_mod

    monkeypatch.setattr(profile_mod, "ProfileStore", FakeStore)
    assert record_review_pass(settings, "k_a", "把结构体转成 JSON", today="2026-12-16") is True
    assert calls == ["把结构体转成 JSON", "closed"]
    state = load_review_state(settings)
    assert state["mastered"]["k_a"] == "2026-12-16"
    assert record_review_pass(settings, "") is False


# -- P3: focus journal --------------------------------------------------


def test_focus_journal_summarizes_today_week_and_streak(tmp_path):
    path = tmp_path / "pet_focus_log.json"
    day1 = datetime(2026, 12, 15, 20, 0, 0)
    day2 = datetime(2026, 12, 16, 10, 0, 0)
    record_focus_event(path, kind="focus", planned_seconds=1500, elapsed_seconds=1500, completed=True, now=day1)
    record_focus_event(path, kind="focus", planned_seconds=1500, elapsed_seconds=1500, completed=True, now=day2)
    record_focus_event(path, kind="focus", planned_seconds=300, elapsed_seconds=300, completed=True, now=day2)
    record_focus_event(path, kind="break", planned_seconds=300, elapsed_seconds=300, completed=True, now=day2)
    record_focus_event(path, kind="focus", planned_seconds=1500, elapsed_seconds=200, completed=False, now=day2)
    summary = summarize_focus(path, today="2026-12-16")
    assert summary["today_sessions"] == 2
    assert summary["today_minutes"] == 30.0
    assert summary["today_break_minutes"] == 5.0
    assert summary["week_minutes"] == 55.0
    assert summary["streak_days"] == 2
    line = summary_line(summary)
    assert "今日专注 2 次" in line and "30 分钟" in line and "连续 2 天" in line
    assert summary_line(summarize_focus(path, today="2026-12-20")) == ""
    # History is bounded so the journal never grows without limit.
    for i in range(205):
        record_focus_event(path, kind="focus", planned_seconds=60, elapsed_seconds=60, completed=True,
                           now=datetime(2026, 12, 16, 11, 0, 0) + timedelta(seconds=i))
    assert len(json.loads(path.read_text(encoding="utf-8"))["events"]) == 200


# -- integration: card quiz tab, quick care, focus log, reminder, DND ---


def test_card_quiz_tab_loads_note_grades_and_emits(pa, monkeypatch):
    note = """# 笔记

切片：`slice` 是引用底层数组的视图。
映射：`map` 用键查找值，`key` 对应索引位置。
循环：`range` 生成连续整数序列。
"""
    (pa.settings.data_dir / "videos" / "demo" / "note.md").write_text(note, encoding="utf-8")
    actions: list[str] = []
    monkeypatch.setattr(pa.pet, "play_action", lambda key, **kwargs: actions.append(key) or True)
    pa.show_quiz()
    QApplication.processEvents()
    page = pa.card.quiz_page
    assert pa.card._tab_index == 2 and pa.card.stack.currentIndex() == 2
    assert not hasattr(page, "pick")
    assert len(page._questions) >= 1
    total = len(page._questions)
    assert page.count.text() == f"第 1 题 / 共 {total} 题"
    assert "____" in page.statement.toPlainText()
    visible = [b for b in page.option_btns if not b.isHidden()]
    assert len(visible) == 4
    q = page._questions[0]
    assert page.prev_btn.isEnabled() is False
    page.option_btns[q.answer_index].setChecked(True)
    results: list[dict] = []
    pa.card.quizFinished.connect(results.append)
    QTest.mouseClick(page.submit_btn, Qt.LeftButton)
    QApplication.processEvents()
    assert len(results) == 1 and results[0]["verdict"] == "correct"
    assert actions and actions[-1] == "happy"
    assert "来源：" in page.result.toPlainText() or "来源：" in page.result.toHtml()
    assert page._state.answered_indexes() == {0}
    if total > 1:
        before = page._index
        QTest.mouseClick(page.next_btn, Qt.LeftButton)
        QApplication.processEvents()
        assert page._index == before + 1
        assert page.count.text() == f"第 {before + 2} 题 / 共 {total} 题"
        assert page.prev_btn.isEnabled() is True
        assert page.next_btn.isEnabled() is False
        QTest.mouseClick(page.prev_btn, Qt.LeftButton)
        QApplication.processEvents()
        assert page._index == before
    assert pa.card.status_label.geometry().bottom() <= pa.card.height()


def test_card_controls_show_pressed_feedback(pa):
    """Buttons/radios inside the pet card must visibly react while pressed."""
    from PySide6.QtGui import QImage

    pa.show_card()
    QApplication.processEvents()

    def pixels(widget) -> bytes:
        image = widget.grab().toImage().convertToFormat(QImage.Format_RGBA8888)
        return bytes(image.constBits())

    controls = [
        pa.card.quick_btns[0],
        pa.card.send_btn,
        pa.card.voice_btn,
        pa.card.switch_btn,
        pa.card.ask_tab_btn,
        pa.card.practice_tab_btn,
    ]
    for control in controls:
        assert control.isEnabled() and control.width() > 0 and control.height() > 0
        normal = pixels(control)
        control.setDown(True)
        QApplication.processEvents()
        pressed = pixels(control)
        control.setDown(False)
        QApplication.processEvents()
        assert pressed != normal, f"{control.text()} has no visible pressed feedback"

    pa.card.switch_tab("quiz")
    QApplication.processEvents()
    radio = pa.card.quiz_page.option_btns[0]
    assert not radio.isHidden()
    normal = pixels(radio)
    radio.setDown(True)
    QApplication.processEvents()
    pressed = pixels(radio)
    radio.setDown(False)
    QApplication.processEvents()
    assert pressed != normal, "quiz option has no visible pressed feedback"
    # Re-pressing an already selected option still needs visible feedback.
    radio.setChecked(True)
    QApplication.processEvents()
    checked_normal = pixels(radio)
    radio.setDown(True)
    QApplication.processEvents()
    checked_pressed = pixels(radio)
    radio.setDown(False)
    QApplication.processEvents()
    assert checked_pressed != checked_normal, "checked quiz option has no pressed feedback"
    # Recording state keeps the same border width, and a busy/disabled voice
    # button must look disabled even if the recording flag is still set.
    voice = pa.card.voice_btn
    width_before = voice.width()
    voice.setProperty("recording", True)
    voice.style().unpolish(voice)
    voice.style().polish(voice)
    QApplication.processEvents()
    assert voice.width() == width_before
    recording_enabled = pixels(voice)
    voice.setEnabled(False)
    QApplication.processEvents()
    recording_disabled = pixels(voice)
    assert recording_disabled != recording_enabled, "recording voice button looks active while disabled"
    voice.setEnabled(True)
    voice.setProperty("recording", False)
    voice.style().unpolish(voice)
    voice.style().polish(voice)
    QApplication.processEvents()


def test_pet_feedback_records_learner_signal(pa, settings):
    """The pet card's got-it / not-yet buttons must write learner evidence."""
    from classmate.core import Database

    db = Database.from_settings(settings)
    assert db.initialize() == Database.supported_version()
    pa.show_card()
    pa.controller.last_feedback = {
        "concept": "结构体",
        "explanation_id": "expl_demo",
        "media_id": "demo",
    }
    pa.controller.feedback_recorded = ""
    pa.card._sync_feedback_bar()
    QApplication.processEvents()
    assert not pa.card.feedback_bar.isHidden()
    assert pa.card.feedback_yes.isEnabled() and pa.card.feedback_no.isEnabled()

    assert pa.controller.record_feedback("just_right") is True
    QApplication.processEvents()
    assert pa.controller.feedback_state()["recorded"] == "just_right"
    assert "懂了" in pa.card.feedback_label.text()
    assert not pa.card.feedback_yes.isEnabled() and not pa.card.feedback_no.isEnabled()
    assert pa.controller.record_feedback("not_understood") is False, "feedback must be recorded once per answer"
    with db.read() as conn:
        row = conn.execute(
            "SELECT concept, signal, source_ref, media_id, detail_json FROM mastery_evidence ORDER BY id DESC LIMIT 1"
        ).fetchone()
    assert row["concept"] == "结构体" and row["signal"] == "just_right"
    assert row["source_ref"] == "pet:ask" and row["media_id"] == "demo"
    assert "expl_demo" in row["detail_json"]
    assert pa.controller.record_feedback("unknown") is False


def test_blink_crossfade_keeps_body_opaque_and_changes_only_eyes(qapp):
    from PySide6.QtCore import Qt as _Qt
    from PySide6.QtGui import QImage, QPainter

    from classmate.pet_animations import PoseFrame
    from classmate.pet_render import SpriteBank, draw_character

    bank = SpriteBank()
    size = 160

    def render(frame: PoseFrame) -> QImage:
        image = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
        image.fill(_Qt.transparent)
        painter = QPainter(image)
        draw_character(painter, size, size, frame, bank)
        painter.end()
        return image

    def rgba(image: QImage) -> bytes:
        return bytes(image.convertToFormat(QImage.Format_RGBA8888).constBits())

    idle = render(PoseFrame("idle"))
    blink = render(PoseFrame("idle_blink"))
    fade = render(PoseFrame("idle_blink", prev_pose="idle", blend=0.5))
    idle_bytes, blink_bytes, fade_bytes = rgba(idle), rgba(blink), rgba(fade)
    idle_alpha = idle_bytes[3::4]
    fade_alpha = fade_bytes[3::4]
    # The old crossfade painted two half-transparent sprites over each other,
    # dropping the body to ~75% alpha and flashing the whole character.
    assert max(fade_alpha) == 255
    assert abs(sum(fade_alpha) / len(fade_alpha) - sum(idle_alpha) / len(idle_alpha)) < 0.5
    xs: list[int] = []
    ys: list[int] = []
    for index in range(0, len(idle_bytes), 4):
        if idle_bytes[index:index + 4] != blink_bytes[index:index + 4]:
            pixel = index // 4
            xs.append(pixel % size)
            ys.append(pixel // size)
    assert len(xs) >= 100, "blink frame must differ from idle at the eyes"
    out_of_face = sum(
        1 for x, y in zip(xs, ys)
        if not (size * 0.25 <= x <= size * 0.75 and size * 0.20 <= y <= size * 0.55)
    )
    bbox = f"x={min(xs)}..{max(xs)} y={min(ys)}..{max(ys)} diff_px={len(xs)} outside={out_of_face}"
    assert out_of_face <= max(2, len(xs) // 50), f"blink changed pixels outside the face ({bbox})"


def test_quick_interact_actions_and_menu_entries(pa):
    from PySide6.QtWidgets import QMenu

    menu = pa._build_pet_menu()
    texts = [a.text() for a in menu.actions()]
    assert "🧠 小测一题" in texts
    assert any(a.menu() and "互动小页" in a.text() for a in menu.actions())
    submenu = QMenu()
    added = pa._populate_interact_menu(submenu)
    assert [a.text() for a in added] == [label for _key, label, _line in QUICK_INTERACTS]
    for key, _label, line in QUICK_INTERACTS:
        assert pa.quick_interact(key) is True
        assert pa.pet.active_action() == key
        assert line in pa.pet.bubble.text()
        pa.pet._active_key = None
    assert pa.quick_interact("nope") is False


def test_focus_events_are_logged_and_summarized_in_card(pa):
    pa.show_card()
    QApplication.processEvents()
    pa._start_focus("focus")
    QApplication.processEvents()
    assert not pa.card.focus_chip.isHidden() and "专注中" in pa.card.focus_chip.text()
    pa.controller.tick_focus(now=pa.controller.focus.ends_at + 0.2)
    QApplication.processEvents()
    log_path = pa.settings.data_dir / "pet_focus_log.json"
    events = json.loads(log_path.read_text(encoding="utf-8"))["events"]
    assert len(events) == 1 and events[0]["completed"] is True and events[0]["minutes"] == 25.0
    assert "今日专注 1 次" in pa.card.focus_chip.text()
    # A manually stopped session is logged as not completed and does not count toward today.
    pa._start_focus("focus")
    QTest.qWait(30)
    pa._stop_focus()
    QApplication.processEvents()
    events = json.loads(log_path.read_text(encoding="utf-8"))["events"]
    assert len(events) == 2 and events[1]["completed"] is False
    assert "今日专注 1 次" in pa.card.focus_chip.text()


def test_daily_review_reminder_respects_dnd_and_focus(pa):
    with Archive(pa.settings) as archive:
        archive.add_submission(
            run_id="demo",
            exercise_key="wrong_key_1",
            question="把这段 Go 代码的输出改对",
            passed=False,
            verdict="incorrect",
            feedback="输出不对",
            code="package main",
        )
    pa.controller.set_dnd(True)
    QApplication.processEvents()
    assert pa._maybe_review_reminder() is False
    pa.controller.set_dnd(False)
    pa._start_focus("focus")
    QApplication.processEvents()
    assert pa._maybe_review_reminder() is False
    pa._stop_focus()
    QApplication.processEvents()
    assert pa._maybe_review_reminder() is True
    state = load_review_state(pa.settings)
    assert state["last_ping"] == pa._today()
    assert not (pa.settings.data_dir / "pet_review.json").exists()
    assert pa._maybe_review_reminder() is False, "only one reminder per day"


def test_window_throw_integration_settles_inside_bounds(pa):
    pa.pet.move(300, 180)
    moved: list[object] = []
    pa.pet.moved.connect(moved.append)
    assert pa.pet.start_throw(700.0, -420.0) is True
    assert pa.pet.throw_active() and pa.pet.active_action() == "drag"
    assert pa.pet.start_throw(10.0, 10.0) is False
    for _ in range(1200):
        pa.pet._step_throw(1.0 / 60.0)
        if not pa.pet.throw_active():
            break
    assert not pa.pet.throw_active(), "throw should settle"
    assert moved, "landing should emit moved once so position is persisted"
    left, top, right, bottom = pa.pet._throw_bounds()
    assert left <= pa.pet.x() <= right - pa.pet.width() + 1
    assert top <= pa.pet.y() <= bottom - pa.pet.height() + 1
    # Reduced motion safely settles an in-flight pet immediately.
    assert pa.pet.start_throw(500.0, -300.0) is True
    pa.pet.set_reduced_motion(True)
    assert not pa.pet.throw_active()
    pa.pet.set_reduced_motion(False)


def test_dnd_refresh_does_not_capture_foreground(pa, monkeypatch):
    calls: list[int] = []
    monkeypatch.setattr(pet_controller, "capture_foreground", lambda: calls.append(1) or {})
    pa.controller.set_dnd(True)
    calls.clear()
    pa.controller.refresh()
    assert calls == [], "quiet mode must not probe the foreground window"
    pa.controller.set_dnd(False)
    calls.clear()
    pa.controller.refresh()
    assert calls, "normal mode still tracks the foreground course"


# -- next round: action frames, idle director integration, sound, web DND --


def test_action_keyframes_add_distinct_frames_for_main_actions():
    import hashlib

    from PIL import Image

    root = Path(__file__).resolve().parents[1]
    manifest = json.loads((root / "assets" / "pet" / "manifest.json").read_text(encoding="utf-8"))
    required = {"wave_alt", "eat_alt", "sleep_alt", "jump_alt"}
    assert required <= set(FRAME_FILES)
    assert required <= set(manifest["frames"])
    hashes: list[str] = []
    for pose, filename in FRAME_FILES.items():
        path = root / "assets" / "pet" / filename
        assert path.exists(), f"missing frame {filename}"
        image = Image.open(path)
        assert image.mode == "RGBA" and image.size == (512, 512)
        assert image.getchannel("A").getpixel((0, 0)) == 0
        hashes.append(hashlib.md5(path.read_bytes()).hexdigest())
    assert len(set(hashes)) == len(hashes), "frame files must all be distinct"
    expectations = (
        ("wave", "wave_alt", "wave"),
        ("happy", "jump_alt", "happy"),
        ("jump", "jump_alt", "happy"),
        ("bounce", "jump_alt", "happy"),
        ("sleep", "sleep_alt", "sleep"),
        ("eat", "eat_alt", "eat"),
    )
    for key, alt, base in expectations:
        spec = ACTIONS[key]
        assert spec.keyframes, f"{key} lost its mid-action frame"
        assert any(kf.pose == alt for kf in spec.keyframes)
        manifest_poses = [kf["pose"] for kf in manifest["actions"][key]["keyframes"]]
        assert alt in manifest_poses
        first = next(kf for kf in spec.keyframes if kf.pose == alt)
        middle = (first.start + first.end) / 2.0
        assert compute_pose(key, middle).pose == alt
        assert compute_pose(key, 0.0).pose == base
    # Every action: base pose holds at t=0 and each declared keyframe wins at
    # its own midpoint. Pure function of explicit time, no wall clock involved.
    for key, spec in ACTIONS.items():
        assert compute_pose(key, 0.0).pose == spec.pose, key
        for kf in spec.keyframes:
            middle = (kf.start + kf.end) / 2.0
            assert kf.start < middle < kf.end
            assert compute_pose(key, middle).pose == kf.pose, (key, kf)


def test_window_samples_pose_keyframes_at_explicit_instants(pa):
    """Pose lookups on the live window are pinned to action offsets, not wall time."""
    pa.pet.show()
    pa.pet._director.defer(time.monotonic(), 999.0)
    for key in ("bounce", "wave", "eat", "jump", "happy", "sleep"):
        assert pa.pet.play_action(key, announce=False) is True, key
        spec = ACTIONS[key]
        start = pa.pet._active_start
        assert pa.pet.current_frame(start + 0.01).pose == spec.pose, key
        assert pa.pet.current_frame(start + spec.duration - 0.01).pose == spec.pose, key
        for kf in spec.keyframes:
            middle = (kf.start + kf.end) / 2.0
            assert pa.pet.current_frame(start + middle).pose == kf.pose, (key, kf)
    pa.pet._active_key = None
    pa.pet.set_state("idle")
    pa.pet._director.defer(time.monotonic(), 999.0)


def test_window_manual_action_preempts_active_idle_action(pa):
    pa.pet.show()
    QApplication.processEvents()
    pa.pet._director.defer(time.monotonic(), 0.0)
    first = pa.pet._maybe_trigger_idle()
    assert first is not None
    assert pa.pet.play_action("spin", announce=False) is True
    assert pa.pet.current_action() == "spin"
    assert pa.pet._director.last_action == "spin"
    pa.pet._director.defer(time.monotonic(), 0.0)
    assert pa.pet._maybe_trigger_idle() is None, "manual action owns the stage"
    pa.pet._active_start -= 10.0
    assert pa.pet._maybe_trigger_idle() is not None


def test_drag_release_defers_idle_action(pa):
    from classmate.pet_director import INITIAL_IDLE_DELAY

    class ReleaseEvent:
        def button(self):
            return Qt.LeftButton

        def accept(self):
            pass

    pa.pet.show()
    QApplication.processEvents()
    pa.pet._press_global = QPoint(10, 10)
    pa.pet._drag_active = True
    pa.pet._drag_started = time.monotonic()
    pa.pet._drag_last_t = time.monotonic()
    pa.pet._drag_vx = 0.0
    pa.pet._drag_vy = 0.0
    pa.pet._director.defer(time.monotonic(), 0.0)
    pa.pet.mouseReleaseEvent(ReleaseEvent())
    assert pa.pet._director.next_at >= time.monotonic() + INITIAL_IDLE_DELAY[0] - 0.05


def test_sound_cues_mute_persist_and_respect_quiet(pa, monkeypatch):
    from classmate import pet_sound, pet_window

    for filename in pet_sound.SOUND_FILES.values():
        path = pet_sound.SOUND_DIR / filename
        assert path.is_file() and path.stat().st_size > 1000, f"missing sound {filename}"
    assert pet_sound.cue_for_action("bounce") == "tap"
    assert pet_sound.cue_for_action("happy") == "chime"
    assert pet_sound.cue_for_action("eat") == "nom"
    assert pet_sound.cue_for_action("sleep") == "lullaby"

    calls: list[tuple[str, bool]] = []
    monkeypatch.setattr(pet_window, "_audio_platform_ready", lambda: True)
    monkeypatch.setattr(
        pet_window,
        "play_sound",
        lambda cue, enabled=True: calls.append((cue, enabled)) or True,
    )
    pa.pet.show()
    QApplication.processEvents()
    pa.pet.set_quiet(False)
    pa.pet._director.defer(time.monotonic(), 999.0)
    assert pa.pet.play_action("bounce", announce=False) is True
    assert calls and calls[-1] == ("tap", True)

    pa._set_sound_enabled(False)
    assert pa.pet.sound_enabled is False
    saved = json.loads((pa.settings.data_dir / "pet_ui.json").read_text(encoding="utf-8"))
    assert saved["sound"] is False
    calls.clear()
    pa.pet.play_action("eat", announce=False)
    assert calls == [], "muted pet must stay silent"

    pa.pet._last_sound_at = -999.0
    pa._set_sound_enabled(True)
    assert pa.pet.sound_enabled is True
    assert calls and calls[-1] == ("tap", True), "unmuting gives an audible cue"
    menu = pa._build_pet_menu()
    by_text = {action.text(): action for action in menu.actions() if not action.isSeparator()}
    assert "🔔 短音效" in by_text and by_text["🔔 短音效"].isChecked()
    calls.clear()
    pa.pet.set_quiet(True)
    assert pa.pet.play_cue("notice") is False
    assert calls == [], "quiet/DND mode silences cues"
    pa.pet.set_quiet(False)


def test_sound_backend_uses_async_winsound(monkeypatch):
    import sys
    import types

    from classmate import pet_sound

    played: list[tuple[str, int]] = []
    fake = types.SimpleNamespace(
        SND_FILENAME=1,
        SND_ASYNC=2,
        SND_NODEFAULT=4,
        PlaySound=lambda path, flags: played.append((path, flags)),
    )
    monkeypatch.setitem(sys.modules, "winsound", fake)
    monkeypatch.setattr(pet_sound.sys, "platform", "win32")
    assert pet_sound.play_sound("tap", enabled=True) is True
    assert played and played[-1][0].endswith("tap.wav")
    assert played[-1][1] == 7
    count = len(played)
    assert pet_sound.play_sound("tap", enabled=False) is False
    assert pet_sound.play_sound("unknown") is False
    assert len(played) == count


def test_web_dnd_command_and_shared_prefs_stay_in_sync(pa):
    from classmate import pet_prefs
    from classmate.desktop_runs import desktop_command_path, write_desktop_command

    cmd_path = desktop_command_path(pa.settings)
    pet_prefs.update_pet_ui(pa.settings, size=112, pos={"x": 1, "y": 2})
    updated = pet_prefs.update_pet_ui(pa.settings, dnd=True)
    assert updated["size"] == 112 and updated["pos"] == {"x": 1, "y": 2}
    assert pet_prefs.dnd_enabled(pa.settings) is True

    write_desktop_command(pa.settings, "set_dnd", dnd=True)
    pa._check_command()
    QApplication.processEvents()
    assert pa.controller.dnd is True and pa.pet.quiet is True
    assert pet_prefs.dnd_enabled(pa.settings) is True
    assert not cmd_path.exists(), "命令处理完后应删除，避免重启重放"

    time.sleep(0.02)
    write_desktop_command(pa.settings, "set_dnd", dnd=False)
    pa._check_command()
    QApplication.processEvents()
    assert pa.controller.dnd is False and pa.pet.quiet is False
    assert pet_prefs.dnd_enabled(pa.settings) is False
    assert not cmd_path.exists()

    # 重启前残留的旧命令不能在启动后重放并覆盖较新的勿扰状态。
    cmd_path.write_text(
        json.dumps({"action": "set_dnd", "ts": pa._started_at - 5.0, "dnd": True}),
        encoding="utf-8",
    )
    pa._check_command()
    QApplication.processEvents()
    assert pa.controller.dnd is False and pet_prefs.dnd_enabled(pa.settings) is False
    assert not cmd_path.exists(), "过期命令也应被清理"


def test_reduced_motion_command_round_trip_and_bool_guard(pa):
    from classmate import pet_prefs
    from classmate.desktop_runs import desktop_command_path, write_desktop_command

    cmd_path = desktop_command_path(pa.settings)
    pa.pet.set_reduced_motion(False)
    write_desktop_command(pa.settings, "set_reduced_motion", reduced_motion=True)
    pa._check_command()
    QApplication.processEvents()
    assert pa.pet.reduced_motion is True
    assert pet_prefs.load_pet_ui(pa.settings).get("reduced_motion") is True
    assert not cmd_path.exists(), "命令处理完后应删除，避免重启重放"

    # 非布尔 payload 不能被 truthy 语义误当成 True。
    time.sleep(0.02)
    write_desktop_command(pa.settings, "set_reduced_motion", reduced_motion="false")
    pa._check_command()
    QApplication.processEvents()
    assert pa.pet.reduced_motion is True
    assert not cmd_path.exists()

    time.sleep(0.02)
    write_desktop_command(pa.settings, "set_reduced_motion", reduced_motion=False)
    pa._check_command()
    QApplication.processEvents()
    assert pa.pet.reduced_motion is False
    assert pet_prefs.load_pet_ui(pa.settings).get("reduced_motion") is False
    assert not cmd_path.exists()

    # 网页设置也能同步短音效开关，同样拒绝非布尔 payload。
    pa.pet.set_sound_enabled(True)
    write_desktop_command(pa.settings, "set_sound", sound=False)
    pa._check_command()
    QApplication.processEvents()
    assert pa.pet.sound_enabled is False
    assert pet_prefs.load_pet_ui(pa.settings).get("sound") is False
    assert not cmd_path.exists()

    time.sleep(0.02)
    write_desktop_command(pa.settings, "set_sound", sound="true")
    pa._check_command()
    QApplication.processEvents()
    assert pa.pet.sound_enabled is False
    assert not cmd_path.exists()


def test_apply_prefs_command_updates_batch(pa):
    from classmate.desktop_runs import write_desktop_command

    time.sleep(0.02)
    write_desktop_command(
        pa.settings,
        "apply_prefs",
        prefs={"dnd": True, "sound": False, "reduced_motion": True, "bubble": False, "pinned": False, "size": 112},
    )
    pa._check_command()
    QApplication.processEvents()
    assert pa.controller.dnd is True and pa.pet.quiet is True
    assert pa.pet.sound_enabled is False
    assert pa.pet.reduced_motion is True
    assert pa.pet.bubble_enabled is False
    assert pa.pet.is_pinned() is False
    assert pa.pet.sprite_size() == 112
    # 非布尔/非法大小不生效，也不抛出。
    write_desktop_command(pa.settings, "apply_prefs", prefs={"dnd": "true", "size": 999, "sound": 1})
    pa._check_command()
    QApplication.processEvents()
    assert pa.controller.dnd is True
    assert pa.pet.sprite_size() == 112


def test_web_ui_links_dnd_toggle_and_voice_gate(tmp_path):
    from classmate import pet_prefs
    from classmate.config import Settings

    root = Path(__file__).resolve().parents[1]
    assistant_src = (root / "ui" / "assistant.py").read_text(encoding="utf-8")
    assert "pet_prefs.web_voice_enabled(settings())" in assistant_src
    assert "st.audio_input(" in assistant_src
    assert "暂停麦克风录音与语音转写" in assistant_src
    panels_src = (root / "ui" / "panels.py").read_text(encoding="utf-8")
    for key in ("desktop_dnd_toggle", "desktop_sound_toggle", "desktop_reduced_motion_toggle"):
        assert key in panels_src
    assert '_desktop_flag_toggle(' in panels_src
    listen_src = (root / "ui" / "listen.py").read_text(encoding="utf-8")
    assert "勿扰中 · 仅可打字问" in listen_src

    settings = Settings(data_dir=tmp_path / "data")
    pet_prefs.update_pet_ui(settings, dnd=False)
    assert pet_prefs.web_voice_enabled(settings) is True
    pet_prefs.update_pet_ui(settings, dnd=True)
    assert pet_prefs.web_voice_enabled(settings) is False


def test_update_pet_ui_serializes_concurrent_writes(tmp_path):
    import threading

    from classmate import pet_prefs
    from classmate.config import Settings

    settings = Settings(data_dir=tmp_path / "data")
    barrier = threading.Barrier(8)
    errors: list[BaseException] = []

    def worker(index: int) -> None:
        try:
            barrier.wait(timeout=5)
            pet_prefs.update_pet_ui(settings, **{f"key_{index}": index})
        except BaseException as exc:  # pragma: no cover - surfaced by assertion below
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert not errors, errors
    data = pet_prefs.load_pet_ui(settings)
    assert all(data.get(f"key_{i}") == i for i in range(8)), data

    # 跨进程：4 个独立 Python 进程同时 update，任何一个字段都不能被覆盖丢失。
    import subprocess
    import sys

    code = (
        "import sys; sys.path.insert(0, r'%s');"
        "from pathlib import Path;"
        "from classmate import pet_prefs; from classmate.config import Settings;"
        "pet_prefs.update_pet_ui(Settings(data_dir=Path(r'%s')), **{'proc_' + sys.argv[1]: int(sys.argv[1])})"
    ) % (str(Path(__file__).resolve().parents[1]), str(tmp_path / "data"))
    procs = [subprocess.Popen([sys.executable, "-c", code, str(i)]) for i in range(4)]
    assert all(p.wait(timeout=20) == 0 for p in procs)
    data = pet_prefs.load_pet_ui(settings)
    assert all(data.get(f"proc_{i}") == i for i in range(4)), data