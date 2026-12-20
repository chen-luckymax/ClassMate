"""Regression tests for the ask-card placement anchor and header drag.

User bug: switching ask -> practice/quiz -> ask drifted the card upward and
never returned it to where it was; the card also could not be dragged at all.
"""

from __future__ import annotations

import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QSize, Qt
from PySide6.QtGui import QGuiApplication, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QScrollArea

from classmate import pet_card, pet_controller, segment_help, tutor
from classmate.config import Settings
from classmate.pet_app import PetApp


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication(["pytest-pet-anchor"])
    yield app


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setattr(tutor, "answer_question", lambda *a, **k: "ok")
    monkeypatch.setattr(tutor, "note_markdown", lambda work_dir: "# 笔记\n")
    monkeypatch.setattr(
        segment_help,
        "segment_window",
        lambda work_dir, t: {"ok": True, "start": 60.0, "end": 120.0, "title": "x"},
    )
    monkeypatch.setattr(pet_controller, "capture_foreground", lambda: {})
    return Settings(data_dir=tmp_path / "data")


@pytest.fixture
def pa(qapp, settings):
    app = PetApp(settings, hotkey_spec="", hidden=True)
    yield app
    app.shutdown()
    qapp.processEvents()


def _area() -> QRect:
    screen = QGuiApplication.primaryScreen()
    assert screen is not None
    return screen.availableGeometry()


def _mouse(kind, local: QPointF, global_pos: QPointF, *, button=Qt.LeftButton, buttons=Qt.LeftButton):
    return QMouseEvent(kind, local, global_pos, button, buttons, Qt.NoModifier)


def _header_press_global(card) -> tuple[QPointF, QPointF]:
    local = QPointF(card.header.width() / 2.0, card.header.height() / 2.0)
    global_pos = QPointF(card.header.mapToGlobal(QPoint(int(local.x()), int(local.y()))))
    return local, global_pos


def _drag_header(card, dx: int, dy: int) -> None:
    local, start_global = _header_press_global(card)
    end_global = start_global + QPointF(dx, dy)
    QApplication.sendEvent(card.header, _mouse(QEvent.MouseButtonPress, local, start_global))
    QApplication.sendEvent(card.header, _mouse(QEvent.MouseMove, local, end_global, button=Qt.NoButton))
    QApplication.sendEvent(card.header, _mouse(QEvent.MouseButtonRelease, local, end_global, button=Qt.LeftButton, buttons=Qt.NoButton))
    QApplication.processEvents()


def _assert_inside(geo, area: QRect) -> None:
    assert geo.left() >= area.left(), (geo, area)
    assert geo.top() >= area.top(), (geo, area)
    assert geo.left() + geo.width() <= area.left() + area.width(), (geo, area)
    assert geo.top() + geo.height() <= area.top() + area.height(), (geo, area)


# -- pure geometry ---------------------------------------------------------


def test_clamp_card_position_strict_bounds_and_negative_screen():
    area = QRect(0, 0, 1920, 1040)
    assert pet_card.clamp_card_position(QPoint(100, 100), 412, 568, area) == QPoint(100, 100)
    assert pet_card.clamp_card_position(QPoint(3000, 3000), 412, 568, area) == QPoint(1920 - 412 - 8, 1040 - 568 - 8)
    assert pet_card.clamp_card_position(QPoint(-50, -50), 412, 568, area) == QPoint(8, 8)
    # right/bottom edge: last pixel (x + w - 1) stays inside the area.
    corner = pet_card.clamp_card_position(QPoint(9999, 9999), 520, 720, area)
    assert corner.x() + 520 <= area.left() + area.width()
    assert corner.y() + 720 <= area.top() + area.height()
    # second monitor to the left of the primary has negative coordinates.
    left_monitor = QRect(-1920, 0, 1920, 1040)
    assert pet_card.clamp_card_position(QPoint(-1500, 80), 412, 568, left_monitor) == QPoint(-1500, 80)
    assert pet_card.clamp_card_position(QPoint(-3000, -20), 412, 568, left_monitor) == QPoint(-1920 + 8, 8)


def test_fit_card_geometry_keeps_anchor_free_of_clamping_and_shrinks_to_area():
    area = QRect(0, 0, 1920, 1040)
    anchor = QPoint(200, 400)  # 568 fits, 720 does not
    w_small, h_small, pos_small = pet_card.fit_card_geometry(anchor, (412, 568), area)
    assert (w_small, h_small, pos_small) == (412, 568, anchor)
    w_big, h_big, pos_big = pet_card.fit_card_geometry(anchor, (520, 720), area)
    assert (w_big, h_big) == (520, 720)
    assert pos_big.x() == anchor.x()
    assert pos_big.y() == 1040 - 720 - 8  # minimal upward clamp only
    # The helper itself does not mutate the anchor; asking for the small size
    # from the untouched anchor gives back the exact original position.
    assert pet_card.fit_card_geometry(anchor, (412, 568), area)[2] == anchor

    small_area = QRect(0, 0, 400, 600)
    w, h, pos = pet_card.fit_card_geometry(QPoint(500, 500), (520, 720), small_area)
    assert w == 384 and h == 584  # area - 2*margin, never below the 360/480 floors
    assert pos.x() + w <= small_area.left() + small_area.width()
    assert pos.y() + h <= small_area.top() + small_area.height()

    assert pet_card.fit_card_geometry(anchor, (412, 568), None) == (412, 568, anchor)


# -- tab round trips -------------------------------------------------------


def test_tab_round_trips_restore_exact_anchor_without_going_offscreen(pa):
    pa.show_card()
    QApplication.processEvents()
    card = pa.card
    area = _area()
    anchor = card.pos()
    assert card.size() == QSize(432, 620)
    assert pa._card_anchor == anchor and pa._card_anchor_manual is False

    steps = (
        (card.practice_tab_btn, "practice"),
        (card.quiz_tab_btn, "quiz"),
        (card.ask_tab_btn, "ask"),
    )
    for _round in range(3):
        for btn, name in steps:
            QTest.mouseClick(btn, Qt.LeftButton)
            QApplication.processEvents()
            assert card._tab_index == {"ask": 0, "practice": 1, "quiz": 2}[name]
            geo = card.frameGeometry()
            _assert_inside(geo, area)
            assert card.current_anchor() == anchor, f"anchor moved during {name}"
            if name == "ask":
                assert card.size() == QSize(432, 620)
                assert card.pos() == anchor, f"ask tab drifted to {card.pos()} (anchor {anchor})"
            else:
                preferred = pet_card.card_preferred_size(1 if name == "practice" else 2, area=area)
                w, h, expected = pet_card.fit_card_geometry(anchor, preferred, area)
                assert card.size() == QSize(w, h)
                assert card.pos() == expected


def test_anchor_near_bottom_returns_after_760_high_tab(pa):
    pa.show_card()
    QApplication.processEvents()
    card = pa.card
    area = _area()
    # Bottom-most valid anchor for the compact ask card: the 760-high tab must
    # clamp upward but switching back must land on this exact anchor.
    bottom_anchor = QPoint(area.left() + 40, area.top() + area.height() - 620 - 8)
    card.set_anchor(bottom_anchor, manual=True)
    pa._card_anchor = bottom_anchor
    pa._card_anchor_manual = True
    assert card.pos() == bottom_anchor

    card.switch_tab("practice")
    QApplication.processEvents()
    preferred = pet_card.card_preferred_size(1, area=area)
    w, h, expected = pet_card.fit_card_geometry(bottom_anchor, preferred, pet_card.screen_available_area(bottom_anchor))
    assert card.size() == QSize(w, h)
    assert card.pos() == expected
    assert expected.y() <= bottom_anchor.y()
    assert card.current_anchor() == bottom_anchor, "clamping for the big tab must not overwrite the anchor"
    _assert_inside(card.frameGeometry(), area)

    card.switch_tab("ask")
    QApplication.processEvents()
    assert card.size() == QSize(432, 620)
    assert card.pos() == bottom_anchor


def test_hide_and_reopen_keep_the_anchor(pa):
    pa.show_card()
    QApplication.processEvents()
    card = pa.card
    anchor = card.pos()
    card.switch_tab("quiz")
    QApplication.processEvents()
    pa.hide_card()
    pa.show_card()
    QApplication.processEvents()
    assert card._tab_index == 2
    assert card.current_anchor() == anchor
    card.switch_tab("ask")
    QApplication.processEvents()
    assert card.pos() == anchor


# -- header drag -----------------------------------------------------------


def test_header_drag_moves_card_clamps_and_updates_anchor(pa):
    pa.show_card()
    QApplication.processEvents()
    card = pa.card
    area = _area()
    start = card.pos()
    dx, dy = 32, 24
    if start.x() + dx + card.width() > area.left() + area.width() - 8:
        dx = -32
    if start.y() + dy + card.height() > area.top() + area.height() - 8:
        dy = -24
    _drag_header(card, dx, dy)
    dragged = start + QPoint(dx, dy)
    assert card.pos() == dragged
    assert card.current_anchor() == dragged
    assert pa._card_anchor == dragged and pa._card_anchor_manual is True
    assert card.header.cursor().shape() == Qt.OpenHandCursor

    saved = json.loads((pa.settings.data_dir / "pet_ui.json").read_text(encoding="utf-8"))
    assert saved["card_pos"] == {"x": dragged.x(), "y": dragged.y()}

    # Subsequent tab switches use the dragged anchor, not the old pet-derived one.
    card.switch_tab("practice")
    QApplication.processEvents()
    assert card.current_anchor() == dragged
    _assert_inside(card.frameGeometry(), area)
    card.switch_tab("ask")
    QApplication.processEvents()
    assert card.pos() == dragged

    # Dragging far past the screen edge clamps into the available area.
    _drag_header(card, 5000, 5000)
    _assert_inside(card.frameGeometry(), area)
    assert pa._card_anchor == card.pos()


def test_drag_follows_pointer_continuously_and_release_ends_drag(pa):
    pa.show_card()
    QApplication.processEvents()
    card = pa.card
    local, start_global = _header_press_global(card)
    offset = start_global - QPointF(card.pos())
    QApplication.sendEvent(card.header, _mouse(QEvent.MouseButtonPress, local, start_global))
    assert card._dragging is True and card.header.cursor().shape() == Qt.ClosedHandCursor
    mid_global = start_global + QPointF(-18, -12)
    QApplication.sendEvent(card.header, _mouse(QEvent.MouseMove, local, mid_global, button=Qt.NoButton))
    assert card.pos() == (mid_global - offset).toPoint()
    end_global = start_global + QPointF(-40, -20)
    QApplication.sendEvent(card.header, _mouse(QEvent.MouseButtonRelease, local, end_global, button=Qt.LeftButton, buttons=Qt.NoButton))
    QApplication.processEvents()
    assert card._dragging is False and card._drag_offset is None
    assert card.pos() == (end_global - offset).toPoint()
    assert card.current_anchor() == card.pos()
    assert card.header.cursor().shape() == Qt.OpenHandCursor


def test_press_on_header_button_does_not_start_drag(pa):
    pa.show_card()
    QApplication.processEvents()
    card = pa.card
    start = card.pos()
    anchor = card.current_anchor()
    btn = card.switch_btn
    local = QPointF(10, 10)
    press_global = QPointF(btn.mapToGlobal(QPoint(10, 10)))
    QApplication.sendEvent(btn, _mouse(QEvent.MouseButtonPress, local, press_global))
    move_global = press_global + QPointF(40, 30)
    QApplication.sendEvent(btn, _mouse(QEvent.MouseMove, local, move_global, button=Qt.NoButton))
    QApplication.sendEvent(
        btn,
        _mouse(QEvent.MouseButtonRelease, QPointF(-80, -80), move_global, button=Qt.LeftButton, buttons=Qt.NoButton),
    )
    QApplication.processEvents()
    assert card.pos() == start
    assert card.current_anchor() == anchor
    assert card._drag_offset is None
    assert pa._card_anchor_manual is False
    assert card.header.cursor().shape() == Qt.OpenHandCursor
    if QApplication.activePopupWidget() is not None:
        QApplication.activePopupWidget().close()


def test_window_deactivate_during_drag_does_not_emit_focus_lost(pa):
    pa.show_card()
    QApplication.processEvents()
    card = pa.card
    lost: list[int] = []
    card.focusLost.connect(lambda: lost.append(1))
    local, start_global = _header_press_global(card)
    QApplication.sendEvent(card.header, _mouse(QEvent.MouseButtonPress, local, start_global))
    QApplication.sendEvent(card, QEvent(QEvent.Type.WindowDeactivate))
    QApplication.processEvents()
    assert lost == [], "dragging must not be mistaken for losing focus"
    end_global = start_global + QPointF(12, 8)
    QApplication.sendEvent(card.header, _mouse(QEvent.MouseButtonRelease, local, end_global, button=Qt.LeftButton, buttons=Qt.NoButton))
    QApplication.processEvents()
    QApplication.sendEvent(card, QEvent(QEvent.Type.WindowDeactivate))
    QApplication.processEvents()
    QTest.qWait(10)
    QApplication.processEvents()
    assert lost, "normal WindowDeactivate should still notify focusLost"


# -- pet / placement coordination -----------------------------------------


def test_auto_card_follows_pet_but_dragged_card_keeps_its_anchor(pa):
    pa.show_card()
    QApplication.processEvents()
    card = pa.card
    start_anchor = card.current_anchor()
    assert pa._card_anchor_manual is False

    pa.pet.move(pa.pet.pos() + QPoint(-120, 60))
    pa.pet.moved.emit(pa.pet.pos())
    QApplication.processEvents()
    assert pa._card_anchor_manual is False
    assert pa._card_anchor == card.current_anchor()
    assert card.current_anchor() != start_anchor, "auto-placed card should follow the pet"

    # Drag the card: now the anchor is the user's and pet moves must not move it.
    _drag_header(card, 24, 16)
    dragged = card.pos()
    assert pa._card_anchor_manual is True
    pa.pet.move(pa.pet.pos() + QPoint(90, -50))
    pa.pet.moved.emit(pa.pet.pos())
    QApplication.processEvents()
    assert card.pos() == dragged and pa._card_anchor == dragged
    # Pet size changes keep the dragged card fixed as well.
    pa._set_pet_size(112)
    QApplication.processEvents()
    assert card.pos() == dragged and pa._card_anchor == dragged


def test_default_placement_sets_anchor_and_stays_inside_screen(pa):
    pa.show_card()
    QApplication.processEvents()
    card = pa.card
    area = _area()
    assert card.isVisible()
    _assert_inside(card.frameGeometry(), area)
    assert pa._card_anchor == card.pos()
    assert pa._card_anchor_manual is False
    assert card.current_anchor() == card.pos()
    if area.width() >= 432 + pa.pet.width() + 30:
        assert not card.frameGeometry().intersects(pa.pet.frameGeometry())


def test_dragged_anchor_persists_across_restart(qapp, settings):
    first = PetApp(settings, hotkey_spec="", hidden=True)
    first.show_card()
    QApplication.processEvents()
    _drag_header(first.card, 26, 18)
    anchor = first.card.pos()
    assert first._card_anchor_manual is True
    first.hide_card()
    first.shutdown()
    qapp.processEvents()

    second = PetApp(settings, hotkey_spec="", hidden=True)
    try:
        second.show_card()
        QApplication.processEvents()
        assert second._card_anchor_manual is True
        assert second.card.current_anchor() == anchor
        assert second.card.pos() == anchor
        second.hide_card()
        second.show_card()
        QApplication.processEvents()
        assert second.card.pos() == anchor
    finally:
        second.shutdown()
        qapp.processEvents()

def test_hidden_big_pages_do_not_inflate_ask_minimum_size(qapp, pa):
    """Real Windows fonts enforce the window's layout minimum; the hidden
    560x760 pages must not force the ask card taller than its 432x620 fixed size."""
    card = pa.card
    card.switch_tab("ask", focus=False)
    qapp.processEvents()
    assert card.ask_page.minimumSizeHint().height() < card.practice_page.minimumSizeHint().height()
    assert card.stack.minimumSizeHint().height() == card.ask_page.minimumSizeHint().height()
    assert card.minimumSizeHint().height() <= 620
    card.switch_tab("practice", focus=False)
    qapp.processEvents()
    assert card.stack.minimumSizeHint().height() == card.practice_scroll.minimumSizeHint().height()
    assert (card.size().width(), card.size().height()) == (560, 760)
    card.switch_tab("ask", focus=False)
    qapp.processEvents()
    assert (card.size().width(), card.size().height()) == (432, 620)


# -- wide / dock placement --------------------------------------------------


def _drag_header_to_global(card, target: QPoint) -> None:
    """Press the header, move so the card top-left lands on ``target``, release."""
    local = QPointF(card.header.width() / 2.0, card.header.height() / 2.0)
    start = QPointF(card.header.mapToGlobal(QPoint(int(local.x()), int(local.y()))))
    grab = start - QPointF(card.pos())
    end = QPointF(target) + grab
    QApplication.sendEvent(card.header, _mouse(QEvent.MouseButtonPress, local, start))
    QApplication.sendEvent(card.header, _mouse(QEvent.MouseMove, local, end, button=Qt.NoButton))
    QApplication.sendEvent(
        card.header,
        _mouse(QEvent.MouseButtonRelease, local, end, button=Qt.LeftButton, buttons=Qt.NoButton),
    )
    QApplication.processEvents()


def test_wide_compact_round_trip_keeps_rect_and_emits_placement(pa):
    pa.show_card()
    QApplication.processEvents()
    card = pa.card
    area = _area()
    anchor = card.current_anchor()
    compact_rect = card.geometry()

    placements: list[int] = []
    card.placementChanged.connect(lambda: placements.append(1))

    w_exp, h_exp = pet_card.card_preferred_size(0, wide=True, area=area)
    assert pet_card.CARD_WIDE_MIN <= w_exp <= pet_card.CARD_WIDE_MAX
    assert w_exp <= area.width() - 2 * pet_card.CARD_SCREEN_MARGIN
    assert h_exp == max(480, area.height() - 2 * pet_card.CARD_SCREEN_MARGIN)

    card.toggle_wide()
    QApplication.processEvents()
    assert card.is_wide() is True
    assert (card.width(), card.height()) == (w_exp, h_exp)
    assert card.wide_btn.text() == "收起对照"
    assert placements == [1]

    # Tab switches under wide mode must not drift the anchor; geometry follows
    # the current tab's wide preset but the anchor itself is untouched.
    for name in ("practice", "quiz", "ask"):
        card.switch_tab(name)
        QApplication.processEvents()
        assert card.current_anchor() == anchor, f"anchor drifted on {name}"
        index = {"ask": 0, "practice": 1, "quiz": 2}[name]
        w_exp, h_exp = pet_card.card_preferred_size(index, wide=True, area=area)
        _, _, pos_exp = pet_card.fit_card_geometry(anchor, (w_exp, h_exp), area, dock=card.dock_side())
        assert (card.width(), card.height()) == (w_exp, h_exp)
        assert card.pos() == pos_exp

    card.set_wide(False)
    QApplication.processEvents()
    assert card.is_wide() is False
    assert card.geometry() == compact_rect


def test_dock_left_right_pins_edge_and_wide_keeps_dock(pa):
    pa.show_card()
    QApplication.processEvents()
    card = pa.card
    area = _area()
    anchor = card.current_anchor()

    card.set_dock("left", emit=False)
    QApplication.processEvents()
    assert card.dock_side() == "left"
    assert card.x() == area.left() + pet_card.CARD_SCREEN_MARGIN

    card.set_wide(True, emit=False)
    QApplication.processEvents()
    assert card.dock_side() == "left"
    assert card.x() == area.left() + pet_card.CARD_SCREEN_MARGIN

    card.set_dock("right", emit=False)
    QApplication.processEvents()
    assert card.dock_side() == "right"
    assert card.x() == area.left() + area.width() - card.width() - pet_card.CARD_SCREEN_MARGIN

    card.set_wide(False, emit=False)
    QApplication.processEvents()
    card.set_dock(None, emit=False)
    QApplication.processEvents()
    assert card.dock_side() is None
    assert card.pos() == anchor


def test_drag_release_snaps_to_edges_and_persists_dock(pa):
    pa.show_card()
    QApplication.processEvents()
    card = pa.card
    area = _area()

    left_target = QPoint(area.left() + pet_card.CARD_SCREEN_MARGIN, card.y())
    _drag_header_to_global(card, left_target)
    assert card.dock_side() == "left"
    assert card.x() == area.left() + pet_card.CARD_SCREEN_MARGIN
    saved = json.loads((pa.settings.data_dir / "pet_ui.json").read_text(encoding="utf-8"))
    assert saved["card_pos"] == {"x": card.x(), "y": card.y()}
    assert saved["card_dock"] == "left"

    right_target = QPoint(area.left() + area.width() - card.width() - pet_card.CARD_SCREEN_MARGIN, card.y())
    _drag_header_to_global(card, right_target)
    assert card.dock_side() == "right"
    saved = json.loads((pa.settings.data_dir / "pet_ui.json").read_text(encoding="utf-8"))
    assert saved["card_pos"] == {"x": card.x(), "y": card.y()}
    assert saved["card_dock"] == "right"

    middle_target = QPoint(area.left() + (area.width() - card.width()) // 2, card.y())
    _drag_header_to_global(card, middle_target)
    assert card.dock_side() is None
    saved = json.loads((pa.settings.data_dir / "pet_ui.json").read_text(encoding="utf-8"))
    assert "card_dock" not in saved
    assert saved["card_pos"] == {"x": card.x(), "y": card.y()}


def test_wide_dock_and_pos_persist_across_restart(qapp, settings):
    first = PetApp(settings, hotkey_spec="", hidden=True)
    first.show_card()
    QApplication.processEvents()
    first.card.set_wide(True)
    first.card.set_dock("right")
    first._on_card_placement_changed()
    anchor = first.card.pos()
    first.hide_card()
    first.shutdown()
    qapp.processEvents()

    second = PetApp(settings, hotkey_spec="", hidden=True)
    try:
        second.show_card()
        QApplication.processEvents()
        assert second.card.is_wide() is True
        assert second.card.dock_side() == "right"
        assert second.card.pos() == anchor
        second.hide_card()
        second.show_card()
        QApplication.processEvents()
        assert second.card.pos() == anchor
    finally:
        second.shutdown()
        qapp.processEvents()


# -- one-screen practice / quiz geometry ------------------------------------


def test_practice_fits_one_screen_without_outer_scroll(pa):
    note = """# Go 结构体

## 练习

- 改这里：把输出改成 `ok`。

```go
package main

func main() {
\tfmt.Println("hello")
}
```
"""
    note_dir = pa.settings.data_dir / "videos" / "demo"
    note_dir.mkdir(parents=True, exist_ok=True)
    (note_dir / "timeline.json").write_text('{"title": "Go", "duration": 600, "source_url": ""}', encoding="utf-8")
    (note_dir / "run.json").write_text('{"status": "done", "source": "demo"}', encoding="utf-8")
    (note_dir / "note.md").write_text(note, encoding="utf-8")
    pa.controller.refresh()
    pa.show_practice()
    QApplication.processEvents()
    card = pa.card

    assert not hasattr(card, "practice_pick")
    # The practice page is wrapped by the single outer scroll area; the inner
    # page itself stays a plain widget.
    assert not isinstance(card.practice_page, QScrollArea)
    assert isinstance(card.practice_scroll, QScrollArea)
    for widget in (card.practice_statement, card.practice_code, card.practice_result):
        assert widget.geometry().bottom() <= card.height(), widget.objectName()
    assert card.practice_code.height() >= 120
    # The result box grows to its natural height and never opens an internal scroll.
    assert card.practice_result.verticalScrollBar().maximum() == 0
    assert card.practice_result.height() >= 28

    total = len(card._practice_exercises)
    if total:
        assert card.practice_count.text() == f"第 1 / {total} 题"
        assert card.practice_prev_btn.isEnabled() is False
        if total > 1:
            assert card.practice_next_btn.isEnabled()
            QTest.mouseClick(card.practice_next_btn, Qt.LeftButton)
            QApplication.processEvents()
            assert card.practice_count.text() == f"第 2 / {total} 题"
            assert card.practice_prev_btn.isEnabled() is True
            QTest.mouseClick(card.practice_prev_btn, Qt.LeftButton)
            QApplication.processEvents()
            assert card.practice_count.text() == f"第 1 / {total} 题"


def test_quiz_fits_one_screen_without_outer_scroll(pa):
    note = """# 笔记

切片：`slice` 是引用底层数组的视图。
映射：`map` 用键查找值，`key` 对应索引位置。
循环：`range` 生成连续整数序列。
"""
    note_dir = pa.settings.data_dir / "videos" / "demo"
    note_dir.mkdir(parents=True, exist_ok=True)
    (note_dir / "timeline.json").write_text('{"title": "Go", "duration": 600, "source_url": ""}', encoding="utf-8")
    (note_dir / "run.json").write_text('{"status": "done", "source": "demo"}', encoding="utf-8")
    (note_dir / "note.md").write_text(note, encoding="utf-8")
    pa.controller.refresh()
    pa.show_quiz()
    QApplication.processEvents()
    card = pa.card
    page = card.quiz_page

    assert not hasattr(page, "pick")
    assert not isinstance(page, QScrollArea)
    assert len(page._questions) >= 1
    total = len(page._questions)
    assert page.count.text() == f"第 1 题 / 共 {total} 题"
    for widget in (page.statement, page.result, *page.option_btns):
        if not widget.isHidden():
            assert widget.geometry().bottom() <= card.height(), widget.objectName()
    assert page.result.height() <= 120
    assert page.prev_btn.isEnabled() is False


def test_saved_anchor_covering_pet_is_nudged_clear(qapp, settings):
    """A legacy card_pos sitting on the pet must not bury the orb on open."""
    first = PetApp(settings, hotkey_spec="", hidden=True)
    center = first.pet.frameGeometry().center()
    first.shutdown()
    qapp.processEvents()
    saved = QPoint(center.x() - 100, center.y() - 100)
    ui = settings.data_dir / "pet_ui.json"
    ui.write_text(json.dumps({"card_pos": {"x": saved.x(), "y": saved.y()}}), encoding="utf-8")
    second = PetApp(settings, hotkey_spec="", hidden=True)
    try:
        second.show_card()
        qapp.processEvents()
        card_rect = second.card.frameGeometry()
        pet_geo = second.pet.frameGeometry()
        assert not card_rect.contains(pet_geo.center())
        assert not card_rect.intersects(pet_geo)
        assert second.card.current_anchor() != saved
    finally:
        second.shutdown()
        qapp.processEvents()
