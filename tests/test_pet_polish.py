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
from PySide6.QtCore import Qt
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
    actions: list[str] = []
    monkeypatch.setattr(pa.pet, "play_action", lambda key, **kwargs: actions.append(key) or True)
    pa.show_quiz()
    QApplication.processEvents()
    page = pa.card.quiz_page
    assert pa.card._tab_index == 2 and pa.card.stack.currentIndex() == 2
    assert page.pick.count() >= 1 and len(page._questions) >= 1
    assert "____" in page.statement.toPlainText()
    visible = [b for b in page.option_btns if not b.isHidden()]
    assert len(visible) == 4
    q = page._questions[0]
    page.option_btns[q.answer_index].setChecked(True)
    results: list[dict] = []
    pa.card.quizFinished.connect(results.append)
    QTest.mouseClick(page.submit_btn, Qt.LeftButton)
    QApplication.processEvents()
    assert len(results) == 1 and results[0]["verdict"] == "correct"
    assert actions and actions[-1] == "happy"
    assert "来源：" in page.result.toPlainText() or "来源：" in page.result.toHtml()
    if len(page._questions) > 1:
        before = page._index
        QTest.mouseClick(page.next_btn, Qt.LeftButton)
        QApplication.processEvents()
        assert page._index == (before + 1) % len(page._questions)
    assert pa.card.status_label.geometry().bottom() <= pa.card.height()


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
    state = json.loads((pa.settings.data_dir / "pet_review.json").read_text(encoding="utf-8"))
    assert state["last_ping"] == pa._today()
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