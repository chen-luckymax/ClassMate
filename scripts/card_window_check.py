"""Real Windows-window check for ask-card layout, modes, docking and drag.

Runs on the *real* Qt platform (never offscreen): opens a pet app in a temp
data dir seeded from the real ``data/videos/speed_p17_2`` run and verifies:

* compact / side-by-side ("对照") sizes and that toggling never drifts the anchor;
* focused ask state (L1 action bar + multi-line answer) has no duplicate feedback
  bar and enough room for 7+ lines of Chinese;
* practice / quiz pages (no long combo boxes, bounded prev/next navigation, full
  stem without inner scrolling, bounded result height, all widgets inside card);
* tab round-trips, synthetic header drag, native OS mouse drag (startSystemMove)
  and left/right edge snapping with persistence.

Writes ``artifacts/self-check/latest/card-window.json`` and screenshots
``card-ask-focus.png``, ``card-ask-wide.png``, ``card-practice.png``,
``card-quiz.png`` (+ ``card-quiz-answered.png``).
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

OUT_DIR = ROOT / "artifacts" / "self-check" / "latest"
REAL_RUN_ID = "speed_p17_2"
REAL_RUN_DIR = ROOT / "data" / "videos" / REAL_RUN_ID
SHOTS = (
    "card-ask-focus.png",
    "card-ask-wide.png",
    "card-practice.png",
    "card-quiz.png",
    "card-quiz-answered.png",
)


def _rect_dict(r) -> dict:
    return {"x": r.x(), "y": r.y(), "w": r.width(), "h": r.height()}


def _inside(geo: dict, area: dict) -> bool:
    return (
        geo["x"] >= area["x"]
        and geo["y"] >= area["y"]
        and geo["x"] + geo["w"] <= area["x"] + area["w"]
        and geo["y"] + geo["h"] <= area["y"] + area["h"]
    )


def _settle(ms: int = 120) -> None:
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    QApplication.processEvents()
    QTest.qWait(ms)
    QApplication.processEvents()


def _mouse(kind, local, global_pos, *, button=None, buttons=None):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QMouseEvent

    return QMouseEvent(
        kind,
        local,
        global_pos,
        Qt.LeftButton if button is None else button,
        Qt.LeftButton if buttons is None else buttons,
        Qt.NoModifier,
    )


def _seed_real_run(settings) -> dict:
    """Copy the real speed_p17_2 run into the temp data dir."""
    if not (REAL_RUN_DIR / "note.md").is_file():
        raise SystemExit(f"缺少真实课程数据：{REAL_RUN_DIR}")
    target = Path(settings.data_dir) / "videos" / REAL_RUN_ID
    shutil.copytree(
        REAL_RUN_DIR,
        target,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("download", "*.docx", "figures"),
    )
    return {"run_id": REAL_RUN_ID, "copied_to": str(target)}


def _select_real_run(pa) -> dict:
    runs = pa.controller.runs()
    run = next((r for r in runs if str(r.get("run_id")) == REAL_RUN_ID), None)
    if run is None:
        raise SystemExit(f"临时数据目录里没加载到 {REAL_RUN_ID}：{[r.get('run_id') for r in runs]}")
    pa.controller.select_manual(run)
    _settle(150)
    return run


def _widget_rect(card, widget) -> dict:
    from PySide6.QtCore import QPoint

    top_left = widget.mapTo(card, QPoint(0, 0))
    return {"x": top_left.x(), "y": top_left.y(), "w": widget.width(), "h": widget.height()}


def _assert_widgets_inside(card, widgets: list[tuple[str, object]], label: str) -> dict:
    report: dict = {}
    cw, ch = card.width(), card.height()
    for name, widget in widgets:
        if widget is None or widget.isHidden():
            continue
        rect = _widget_rect(card, widget)
        report[name] = rect
        assert rect["x"] >= -1 and rect["y"] >= -1, f"{label}:{name} 左上越出卡片：{rect}"
        assert rect["x"] + rect["w"] <= cw + 1, f"{label}:{name} 右侧被截：{rect} / 卡宽 {cw}"
        assert rect["y"] + rect["h"] <= ch + 1, f"{label}:{name} 底部被截：{rect} / 卡高 {ch}"
        assert widget.width() > 0 and widget.height() > 0, f"{label}:{name} 尺寸为 0：{rect}"
        assert not widget.visibleRegion().isEmpty(), f"{label}:{name} 可见区域为空（被遮挡/裁掉）"
    return report


def _assert_no_overlap(container, widgets: list[tuple[str, object]], label: str) -> None:
    from PySide6.QtCore import QPoint

    boxes: list[tuple[str, object]] = []
    for name, widget in widgets:
        if widget is None or widget.isHidden():
            continue
        top_left = widget.mapTo(container, QPoint(0, 0))
        boxes.append((name, (top_left.x(), top_left.y(), widget.width(), widget.height())))
    for i in range(len(boxes)):
        n1, (x1, y1, w1, h1) = boxes[i]
        for j in range(i + 1, len(boxes)):
            n2, (x2, y2, w2, h2) = boxes[j]
            ix = min(x1 + w1, x2 + w2) - max(x1, x2)
            iy = min(y1 + h1, y2 + h2) - max(y1, y2)
            assert ix <= 1 or iy <= 1, f"{label}:{n1} 与 {n2} 重叠 {ix}x{iy}"


def _assert_no_outer_scroll(card, allow: tuple[str, ...] = ()) -> None:
    """Reject unexpected visible outer scroll areas while hidden tabs are ignored.

    P6.2 gives the practice tab exactly one outer ``practiceScroll`` area so
    results can grow naturally; every other page must stay scroll-free.
    """
    from PySide6.QtWidgets import QScrollArea

    areas = [
        area
        for area in card.findChildren(QScrollArea)
        if area.isVisible() and area.objectName() not in allow
    ]
    assert not areas, f"卡片里出现了外层 QScrollArea：{[a.objectName() for a in areas]}"


def _focus_state(pa) -> None:
    """Put the real controller into an active L1 focus flow with an answer."""
    controller = pa.controller
    run = controller.run
    assert run, "真实课程没有接上"
    run_id = str(run.get("run_id") or "")
    answer = "\n".join(
        [
            "json.Marshal 把结构体变成 JSON 字节串。",
            "1. 字段名默认沿用结构体里的名字。",
            "2. 只有大写开头的字段才会输出。",
            "3. 第二个返回值是 error，这里忽略了。",
            "4. []byte 要 string(data) 才能打印。",
            "5. 想改小写名，就给字段加 json tag。",
            "6. tag 写在字段后的反引号里。",
        ]
    )
    controller._chat(run_id).extend(
        [
            {"role": "user", "content": "这里为什么打印出来是大写？", "t": 30.0},
            {"role": "assistant", "content": answer, "source": "依据课程"},
        ]
    )
    controller.focus_flow = {
        "run_id": run_id,
        "level": "L1",
        "strategy": "what",
        "context": {
            "kind": "code",
            "content": "func main() { data, _ := json.Marshal(u) }",
            "section": "把结构体转成 JSON",
            "timecode": "00:30",
        },
        "explanation_id": "",
        "concept": "",
        "media_id": "",
        "misses": 0,
    }


def _ask_focus_check(pa, area: dict) -> dict:
    from PySide6.QtWidgets import QApplication

    from classmate import pet_card

    card = pa.card
    card.switch_tab("ask", focus=False)
    _focus_state(pa)
    card.refresh_focus_ui()
    card.refresh_conversation()
    _settle(180)
    assert (card.width(), card.height()) == pet_card.CARD_SIZES["ask"], card.size()
    geo = _rect_dict(card.geometry())
    assert _inside(geo, area), f"紧凑问课伴越界：{geo} / {area}"
    assert not card.level_bar.isHidden(), "L1 操作条应显示"
    assert len(card._level_btns) == 3, [b.text() for b in card._level_btns]
    assert card.feedback_bar.isHidden(), "有层级操作条时不应再显示重复的“懂了/还没懂”反馈条"
    assert card.quick_frame.isHidden(), "聚焦回答时快捷行应折叠让位"
    _assert_no_outer_scroll(card)

    line_spacing = max(1, card.chat.fontMetrics().lineSpacing())
    viewport_h = card.chat.viewport().height()
    visible_lines = viewport_h // line_spacing
    assert visible_lines >= 7, f"紧凑问课伴回答区只够 {visible_lines} 行（视口 {viewport_h}px / 行高 {line_spacing}px）"
    scroll_max = card.chat.verticalScrollBar().maximum()
    assert scroll_max == 0, f"7 行典型回答在紧凑问课伴里仍需滚动 {scroll_max}px doc_h={card.chat.document().size().height()} vp_h={card.chat.viewport().height()} chat_h={card.chat.height()} text_w={card.chat.document().textWidth()} vp_w={card.chat.viewport().width()}"
    rects = _assert_widgets_inside(
        card,
        [
            ("course_label", card.course_label),
            ("meta_label", card.meta_label),
            ("ask_tab_btn", card.ask_tab_btn),
            ("wide_btn", card.wide_btn),
            ("chat", card.chat),
            ("level_bar", card.level_bar),
            ("input", card.input),
            ("send_btn", card.send_btn),
            ("voice_btn", card.voice_btn),
            ("point_btn", card.point_btn),
            ("status_label", card.status_label),
        ],
        "ask-compact",
    )
    assert card.wide_btn.isVisible() and card.wide_btn.text() == "展开对照"
    card.grab().save(str(OUT_DIR / "card-ask-focus.png"))
    return {
        "size": [card.width(), card.height()],
        "pos": [card.x(), card.y()],
        "chat_viewport_h": viewport_h,
        "line_spacing": line_spacing,
        "visible_lines": visible_lines,
        "chat_scroll_max": scroll_max,
        "level_buttons": [b.text() for b in card._level_btns],
        "feedback_hidden": card.feedback_bar.isHidden(),
        "quick_hidden": card.quick_frame.isHidden(),
        "widgets": rects,
        "screenshot": "card-ask-focus.png",
    }


def _wide_check(pa, area: dict) -> dict:
    from PySide6.QtTest import QTest
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from classmate import pet_card

    card = pa.card
    before = _rect_dict(card.geometry())
    anchor_before = card.current_anchor()
    chat_before = card.chat.viewport().height()
    QTest.mouseClick(card.wide_btn, Qt.LeftButton)
    _settle(180)
    assert card.is_wide() and card.wide_btn.text() == "收起对照"
    wide = _rect_dict(card.geometry())
    assert _inside(wide, area), f"对照模式越界：{wide} / {area}"
    expected_w = min(
        pet_card.CARD_WIDE_MAX,
        max(pet_card.CARD_WIDE_MIN, int(area["w"] * 0.40)),
        area["w"] - 2 * pet_card.CARD_SCREEN_MARGIN,
    )
    assert wide["w"] == expected_w, (wide, expected_w)
    assert wide["h"] == min(max(480, area["h"] - 2 * pet_card.CARD_SCREEN_MARGIN), area["h"] - 2 * pet_card.CARD_SCREEN_MARGIN) or wide["h"] >= 480, wide
    assert card.current_anchor() == anchor_before, "切换对照模式不应改写锚点"
    chat_wide = card.chat.viewport().height()
    assert chat_wide > chat_before, (chat_wide, chat_before)
    rects = _assert_widgets_inside(
        card,
        [
            ("chat", card.chat),
            ("level_bar", card.level_bar),
            ("input", card.input),
            ("send_btn", card.send_btn),
            ("status_label", card.status_label),
        ],
        "ask-wide",
    )
    card.grab().save(str(OUT_DIR / "card-ask-wide.png"))

    QTest.mouseClick(card.wide_btn, Qt.LeftButton)
    _settle(180)
    assert not card.is_wide() and card.wide_btn.text() == "展开对照"
    after = _rect_dict(card.geometry())
    assert after == before, f"紧凑→对照→紧凑 位置/尺寸漂移：{before} -> {after}"
    assert card.current_anchor() == anchor_before
    saved = json.loads((Path(pa.settings.data_dir) / "pet_ui.json").read_text(encoding="utf-8"))
    assert saved.get("card_wide") is False, saved.get("card_wide")
    return {
        "compact": before,
        "wide": wide,
        "wide_expected_w": expected_w,
        "chat_viewport_compact": chat_before,
        "chat_viewport_wide": chat_wide,
        "back_to_compact": after,
        "anchor_unchanged": True,
        "widgets_wide": rects,
        "screenshot": "card-ask-wide.png",
    }


def _clear_focus(pa) -> None:
    controller = pa.controller
    controller.focus_flow = None
    pa.card.refresh_focus_ui()
    pa.card.refresh_conversation()
    _settle(80)


def _tab_rounds(card, area: dict, anchor_xy: tuple[int, int], rounds: int) -> list[dict]:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from classmate import pet_card

    records: list[dict] = []
    anchor = QPoint(*anchor_xy)
    screen = QGuiApplication.screenAt(anchor) or QGuiApplication.primaryScreen()
    qarea = screen.availableGeometry()
    for rnd in range(rounds):
        for name, index, attr in (
            ("practice", 1, "practice_tab_btn"),
            ("quiz", 2, "quiz_tab_btn"),
            ("ask", 0, "ask_tab_btn"),
        ):
            QTest.mouseClick(getattr(card, attr), Qt.LeftButton)
            _settle(100)
            geo = _rect_dict(card.geometry())
            cur_anchor = card.current_anchor()
            records.append({"round": rnd + 1, "tab": name, **geo, "anchor": {"x": cur_anchor.x(), "y": cur_anchor.y()}})
            assert _inside(geo, area), f"越界：{records[-1]} / {area}"
            assert (cur_anchor.x(), cur_anchor.y()) == anchor_xy, f"切换 tab 改写了锚点：{cur_anchor} != {anchor_xy}"
            preferred = pet_card.card_preferred_size(index, wide=card.is_wide(), area=qarea)
            w, h, expected = pet_card.fit_card_geometry(anchor, preferred, qarea, dock=card.dock_side())
            assert (geo["w"], geo["h"]) == (w, h), (name, geo, (w, h))
            assert (geo["x"], geo["y"]) == (expected.x(), expected.y()), (name, geo, expected)
            if name == "ask":
                assert (geo["x"], geo["y"]) == anchor_xy, f"第 {rnd + 1} 轮切回问课伴后位置漂移：{geo} 应回到 {anchor_xy}"
    return records


def _practice_check(pa, area: dict) -> dict:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    card = pa.card
    QTest.mouseClick(card.practice_tab_btn, Qt.LeftButton)
    _settle(220)
    assert card._tab_index == 1 and card.stack.currentIndex() == 1
    assert not hasattr(card, "practice_pick"), "做题页仍有旧的下拉选择框 practice_pick"
    total = len(card._practice_exercises)
    assert total >= 1, "真实课程应至少加载到一道 Go 题"
    assert card.practice_count.text() == f"第 1 / {total} 题", card.practice_count.text()
    if total == 1:
        assert not card.practice_prev_btn.isEnabled() and not card.practice_next_btn.isEnabled()
    else:
        assert not card.practice_prev_btn.isEnabled() and card.practice_next_btn.isEnabled()
    assert "Age" in card.practice_statement.toPlainText() or "改这里" in card.practice_statement.toPlainText()
    assert card.practice_statement.verticalScrollBar().maximum() == 0, f"题干被截断/需要内部滚动 max={card.practice_statement.verticalScrollBar().maximum()} pageStep={card.practice_statement.verticalScrollBar().pageStep()} blocks={card.practice_statement.document().blockCount()} h={card.practice_statement.height()} w={card.practice_statement.width()} vp={card.practice_statement.viewport().width()}x{card.practice_statement.viewport().height()} lineSpacing={card.practice_statement.fontMetrics().lineSpacing()}"
    assert "package main" in card.practice_code.toPlainText()
    code_h = card.practice_code.height()
    assert code_h >= 200, f"代码框高度不足（应能完整显示常见 Go 题）：{code_h}px"
    result_h = card.practice_result.height()
    assert 28 <= result_h <= 150, f"做题结果区初始高度不合理：{result_h}px"
    _assert_no_outer_scroll(card, allow=("practiceScroll",))
    widgets = [
        ("count", card.practice_count),
        ("title", card.practice_title),
        ("prev", card.practice_prev_btn),
        ("next", card.practice_next_btn),
        ("statement", card.practice_statement),
        ("code", card.practice_code),
        ("submit", card.practice_submit_btn),
        ("reset", card.practice_reset_btn),
        ("result", card.practice_result),
    ]
    rects = _assert_widgets_inside(card, widgets, "practice")
    _assert_no_overlap(card.stack.currentWidget(), widgets, "practice")
    geo = _rect_dict(card.geometry())
    assert _inside(geo, area), f"做题页越界：{geo} / {area}"
    card.grab().save(str(OUT_DIR / "card-practice.png"))
    return {
        "size": [card.width(), card.height()],
        "pos": [card.x(), card.y()],
        "exercise_count": total,
        "count_text": card.practice_count.text(),
        "title": card.practice_title.toolTip(),
        "statement_h": card.practice_statement.height(),
        "statement_scroll_max": card.practice_statement.verticalScrollBar().maximum(),
        "code_h": code_h,
        "code_lines": len(card.practice_code.toPlainText().splitlines()),
        "code_scroll_max": card.practice_code.verticalScrollBar().maximum(),
        "result_h": result_h,
        "widgets": rects,
        "screenshot": "card-practice.png",
    }


def _quiz_check(pa, area: dict) -> dict:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    card = pa.card
    QTest.mouseClick(card.quiz_tab_btn, Qt.LeftButton)
    _settle(220)
    page = card.quiz_page
    assert card._tab_index == 2 and card.stack.currentIndex() == 2
    assert not hasattr(page, "pick"), "小测页仍有旧的下拉选择框 pick"
    total = len(page._questions)
    assert total >= 2, f"真实课程应加载多道小测，实际 {total}"
    assert page.count.text() == f"第 1 题 / 共 {total} 题", page.count.text()
    assert not page.prev_btn.isEnabled() and page.next_btn.isEnabled()
    assert total == 1 or page.next_btn.isEnabled()
    assert page.statement.verticalScrollBar().maximum() == 0, f"小测题干被截断/需要内部滚动 max={page.statement.verticalScrollBar().maximum()} h={page.statement.height()} doc_h={page.statement.document().size().height()} vp_h={page.statement.viewport().height()}"
    visible_opts = [b for b in page.option_btns if not b.isHidden()]
    assert len(visible_opts) == 4, len(visible_opts)
    result_seed_h = page.result.height()
    assert 28 <= result_seed_h <= 130, f"小测结果区初始高度不合理：{result_seed_h}px"
    _assert_no_outer_scroll(card)
    widgets = [
        ("count", page.count),
        ("subtitle", page.subtitle),
        ("prev", page.prev_btn),
        ("next", page.next_btn),
        ("progress", page.progress),
        ("statement", page.statement),
        ("option0", page.option_btns[0]),
        ("option1", page.option_btns[1]),
        ("option2", page.option_btns[2]),
        ("option3", page.option_btns[3]),
        ("submit", page.submit_btn),
        ("result", page.result),
    ]
    rects = _assert_widgets_inside(card, widgets, "quiz")
    _assert_no_overlap(page, widgets, "quiz")
    geo = _rect_dict(card.geometry())
    assert _inside(geo, area), f"小测页越界：{geo} / {area}"
    page_shot = {"initial": {
        "size": [card.width(), card.height()],
        "pos": [card.x(), card.y()],
        "count_text": page.count.text(),
        "statement_h": page.statement.height(),
        "statement_scroll_max": page.statement.verticalScrollBar().maximum(),
        "option_h": [b.height() for b in visible_opts],
        "result_h": result_seed_h,
        "widgets": rects,
    }}
    card.grab().save(str(OUT_DIR / "card-quiz.png"))

    q = page._questions[0]
    page.option_btns[q.answer_index].setChecked(True)
    QTest.mouseClick(page.submit_btn, Qt.LeftButton)
    _settle(220)
    answered_text = page.result.toPlainText()
    assert "来源：" in answered_text or "来源：" in page.result.toHtml(), "提交后结果没显示来源"
    assert 28 <= page.result.height() <= 130, f"答后结果区高度异常：{page.result.height()}px"
    assert not page.prev_btn.isEnabled() and page.next_btn.isEnabled()
    rects_after = _assert_widgets_inside(card, widgets, "quiz-answered")
    _assert_no_overlap(page, widgets, "quiz-answered")
    card.grab().save(str(OUT_DIR / "card-quiz-answered.png"))
    QTest.mouseClick(page.next_btn, Qt.LeftButton)
    _settle(180)
    assert page._index == 1 and page.count.text() == f"第 2 题 / 共 {total} 题", (page._index, page.count.text())
    assert page.prev_btn.isEnabled()
    _assert_widgets_inside(card, widgets, "quiz-next")
    page_shot["answered"] = {
        "result_h": page.result.height(),
        "result_has_source": True,
        "widgets": rects_after,
        "screenshot": "card-quiz-answered.png",
    }
    page_shot["after_next"] = {"index": page._index, "count_text": page.count.text(), "prev_enabled": page.prev_btn.isEnabled()}
    return page_shot


def _drag_synthetic_to(card, target_x: int, target_y: int) -> None:
    """Drag the header with synthetic Qt events so the card ends at target."""
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtWidgets import QApplication

    header = card.header
    local = QPointF(header.width() / 2.0, header.height() / 2.0)
    start_global = QPointF(header.mapToGlobal(QPoint(int(local.x()), int(local.y()))))
    offset = start_global - QPointF(card.pos())
    end_global = QPointF(target_x, target_y) + offset
    QApplication.sendEvent(header, _mouse(QEvent.MouseButtonPress, local, start_global))
    QApplication.sendEvent(
        header,
        _mouse(QEvent.MouseMove, local, start_global + (end_global - start_global) / 2.0, button=Qt.NoButton),
    )
    QApplication.sendEvent(header, _mouse(QEvent.MouseMove, local, end_global, button=Qt.NoButton))
    QApplication.sendEvent(header, _mouse(QEvent.MouseButtonRelease, local, end_global))
    _settle(160)


def _drag_with_synthetic_events(pa, settings, area: dict) -> dict:
    """Synthetic Qt mouse events go through the non-spontaneous fallback path."""
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtWidgets import QApplication

    from classmate import pet_card

    card = pa.card
    header = card.header
    local = QPointF(header.width() / 2.0, header.height() / 2.0)
    start_global = QPointF(header.mapToGlobal(QPoint(int(local.x()), int(local.y()))))
    before = card.pos()
    margin = pet_card.CARD_SCREEN_MARGIN
    snap = pet_card.CARD_SNAP_EDGE
    dx = dy = 0
    for cand_dx, cand_dy in ((-36, -28), (36, 28), (-36, 28), (36, -28)):
        tx, ty = before.x() + cand_dx, before.y() + cand_dy
        in_bounds = (
            area["x"] + margin <= tx <= area["x"] + area["w"] - card.width() - margin
            and area["y"] + margin <= ty <= area["y"] + area["h"] - card.height() - margin
        )
        away_from_edges = (
            tx > area["x"] + snap and tx + card.width() < area["x"] + area["w"] - snap
        )
        if in_bounds and away_from_edges:
            dx, dy = cand_dx, cand_dy
            break
    assert dx or dy, f"找不到不吸附的安全拖拽方向：{_rect_dict(card.geometry())} / {area}"
    end_global = start_global + QPointF(dx, dy)
    QApplication.sendEvent(header, _mouse(QEvent.MouseButtonPress, local, start_global))
    QApplication.sendEvent(
        header,
        _mouse(QEvent.MouseMove, local, start_global + QPointF(dx / 2, dy / 2), button=Qt.NoButton),
    )
    QApplication.sendEvent(header, _mouse(QEvent.MouseMove, local, end_global, button=Qt.NoButton))
    QApplication.sendEvent(header, _mouse(QEvent.MouseButtonRelease, local, end_global))
    _settle(160)
    after = card.pos()
    assert (after.x(), after.y()) == (before.x() + dx, before.y() + dy), (before, after, dx, dy)
    assert card.dock_side() is None, f"中间松手不该吸附：{card.dock_side()}"
    assert (pa._card_anchor.x(), pa._card_anchor.y()) == (after.x(), after.y())
    assert pa._card_anchor_manual is True
    saved = json.loads((settings.data_dir / "pet_ui.json").read_text(encoding="utf-8"))
    assert saved.get("card_pos") == {"x": after.x(), "y": after.y()}, saved.get("card_pos")
    return {
        "before": {"x": before.x(), "y": before.y()},
        "after": {"x": after.x(), "y": after.y()},
        "delta": [dx, dy],
        "saved_card_pos": saved.get("card_pos"),
        "dock": card.dock_side(),
    }


def _button_press_does_not_drag(card) -> bool:
    """Pressing on a header button must not move the window."""
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtWidgets import QApplication

    btn = card.switch_btn
    btn_local = QPointF(10, 10)
    btn_global = QPointF(btn.mapToGlobal(QPoint(10, 10)))
    stayed = card.pos()
    QApplication.sendEvent(btn, _mouse(QEvent.MouseButtonPress, btn_local, btn_global))
    QApplication.sendEvent(btn, _mouse(QEvent.MouseMove, btn_local, btn_global + QPointF(40, 30), button=Qt.NoButton))
    QApplication.sendEvent(btn, _mouse(QEvent.MouseButtonRelease, QPointF(-90, -90), btn_global + QPointF(40, 30)))
    _settle(80)
    assert card.pos() == stayed, "按钮上按下不应拖动窗口"
    if QApplication.activePopupWidget() is not None:
        QApplication.activePopupWidget().close()
    return True


def _native_os_drag(pa, settings, screen, dx_log: int = -36, dy_log: int = -28) -> dict:
    """Real OS mouse input: press/move/release via Win32 so the drag takes the
    native ``windowHandle().startSystemMove()`` path (spontaneous events).

    Real input is gated by :func:`classmate.win_mouse.real_mouse_enabled`:
    without ``CLASSMATE_ALLOW_REAL_MOUSE=1`` this returns ``ran=False`` and the
    synthetic-event drag path above still covers the geometry checks.
    """
    from classmate import win_mouse

    if not win_mouse.real_mouse_enabled():
        return {"ran": False, "skipped": "real mouse disabled; set CLASSMATE_ALLOW_REAL_MOUSE=1"}

    import ctypes
    import threading
    import time
    from ctypes import wintypes

    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    primary = QGuiApplication.primaryScreen()
    if screen != primary:
        return {"ran": False, "reason": "卡片不在主屏，跳过真实鼠标拖拽（合成事件路径已验证）"}
    user32 = ctypes.windll.user32
    dpr = float(screen.devicePixelRatio()) or 1.0
    card = pa.card
    header = card.header
    hg = header.mapToGlobal(QPoint(header.width() // 2, header.height() // 2))
    sx, sy = int(round(hg.x() * dpr)), int(round(hg.y() * dpr))
    ndx_phys, ndy_phys = int(round(dx_log * dpr)), int(round(dy_log * dpr))
    nbefore = card.pos()
    saved = win_mouse.get_cursor_pos()
    native: dict = {"ran": False}
    try:
        win_mouse.set_cursor_pos(sx, sy)
        QTest.qWait(150)
        hit_rect = wintypes.RECT()
        user32.GetWindowRect(user32.WindowFromPoint(wintypes.POINT(sx, sy)), ctypes.byref(hit_rect))
        assert hit_rect.left - 2 <= sx <= hit_rect.right + 2 and hit_rect.top - 2 <= sy <= hit_rect.bottom + 2

        def _driver() -> None:
            # Give Qt/Windows time to deliver the press and enter the native move
            # loop before moving the cursor (startSystemMove may block until
            # release on some Windows builds, so do not wait on Qt state here).
            time.sleep(0.95)
            for step in range(1, 11):
                win_mouse.set_cursor_pos(
                    sx + int(round(ndx_phys * step / 10)),
                    sy + int(round(ndy_phys * step / 10)),
                )
                time.sleep(0.03)
            time.sleep(0.14)
            win_mouse.mouse_up("left")

        card.raise_()
        card.activateWindow()
        QTest.qWait(120)
        hit_hwnd = user32.WindowFromPoint(wintypes.POINT(sx, sy))
        hit_pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hit_hwnd, ctypes.byref(hit_pid))
        assert hit_pid.value == os.getpid(), f"光标处不是小页窗口（pid={hit_pid.value}）"
        win_mouse.mouse_down("left")
        driver = threading.Thread(target=_driver, daemon=True)
        driver.start()
        QTest.qWait(1900)
        driver.join(timeout=3.0)
        QTest.qWait(300)
        QApplication.processEvents()
        nafter = card.pos()
        n_saved = json.loads((settings.data_dir / "pet_ui.json").read_text(encoding="utf-8"))
        ndx = nafter.x() - nbefore.x()
        ndy = nafter.y() - nbefore.y()
        tol = max(4, int(round(10 / dpr)) + 2)
        assert ndx * dx_log > 0 and ndy * dy_log > 0 and abs(ndx) >= abs(dx_log) // 2, (
            f"真实鼠标拖拽方向/距离异常：{nbefore} → {nafter}"
        )
        assert abs(ndx - dx_log) <= tol and abs(ndy - dy_log) <= tol, (
            f"真实鼠标拖拽位移异常：{nbefore} → {nafter}，期望 Δ({dx_log},{dy_log})±{tol}"
        )
        assert card.isVisible(), "真实拖拽后卡片被误隐藏"
        assert (pa._card_anchor.x(), pa._card_anchor.y()) == (nafter.x(), nafter.y()), (
            f"原生移动后锚点没跟上：{pa._card_anchor} vs {nafter}"
        )
        assert pa._card_anchor_manual is True
        assert n_saved.get("card_pos") == {"x": nafter.x(), "y": nafter.y()}, n_saved.get("card_pos")
        assert not card._dragging and not card._system_move_pending
        native.update(
            {
                "ran": True,
                "before": {"x": nbefore.x(), "y": nbefore.y()},
                "after": {"x": nafter.x(), "y": nafter.y()},
                "delta": [ndx, ndy],
                "expected_delta": [dx_log, dy_log],
                "saved_card_pos": n_saved.get("card_pos"),
                "visible_after": True,
            }
        )
    finally:
        # Never leave the OS left button logically held down after a failure.
        win_mouse.mouse_up("left")
        if saved is not None:
            win_mouse.set_cursor_pos(saved[0], saved[1])
    return native


def _dock_snap_checks(pa, area: dict) -> dict:
    """Drag to the left/right screen edge: dock snap + wide toggle keeps edge."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from classmate import pet_card

    card = pa.card
    settings = pa.settings
    margin = pet_card.CARD_SCREEN_MARGIN
    result: dict = {}

    def _saved() -> dict:
        return json.loads((Path(settings.data_dir) / "pet_ui.json").read_text(encoding="utf-8"))

    def _toggle_wide_check(side: str) -> dict:
        QTest.mouseClick(card.wide_btn, Qt.LeftButton)
        _settle(180)
        wide_geo = _rect_dict(card.geometry())
        assert card.is_wide() and _inside(wide_geo, area), wide_geo
        expected_x = area["x"] + margin if side == "left" else area["x"] + area["w"] - wide_geo["w"] - margin
        assert wide_geo["x"] == expected_x, f"{side} 吸附后展开对照没贴边：{wide_geo} 期望 x={expected_x}"
        assert card.dock_side() == side and card.is_wide()
        QTest.mouseClick(card.wide_btn, Qt.LeftButton)
        _settle(180)
        compact_geo = _rect_dict(card.geometry())
        assert not card.is_wide() and card.dock_side() == side
        return {"wide": wide_geo, "compact_again": compact_geo, "wide_saved_while_wide": True}

    # left edge
    y_left = area["y"] + 120
    _drag_synthetic_to(card, area["x"] + margin + 1, y_left)
    left_geo = _rect_dict(card.geometry())
    assert card.dock_side() == "left", f"拖到左边缘未吸附：{left_geo} / {area}"
    assert left_geo["x"] == area["x"] + margin, (left_geo, margin)
    saved = _saved()
    assert saved.get("card_dock") == "left", saved.get("card_dock")
    assert saved.get("card_pos") == {"x": left_geo["x"], "y": left_geo["y"]}, saved.get("card_pos")
    wide_left = _toggle_wide_check("left")
    assert _rect_dict(card.geometry()) == left_geo, (card.geometry(), left_geo)
    result["left"] = {"rect": left_geo, "saved": saved, "wide_toggle": wide_left}

    # right edge
    y_right = area["y"] + 110
    target_rx = area["x"] + area["w"] - card.width() - margin - 1
    _drag_synthetic_to(card, target_rx, y_right)
    right_geo = _rect_dict(card.geometry())
    assert card.dock_side() == "right", f"拖到右边缘未吸附：{right_geo} / {area}"
    assert right_geo["x"] + right_geo["w"] == area["x"] + area["w"] - margin, (right_geo, area, margin)
    saved_r = _saved()
    assert saved_r.get("card_dock") == "right", saved_r.get("card_dock")
    assert saved_r.get("card_pos") == {"x": right_geo["x"], "y": right_geo["y"]}, saved_r.get("card_pos")
    wide_right = _toggle_wide_check("right")
    assert _rect_dict(card.geometry()) == right_geo, (card.geometry(), right_geo)
    result["right"] = {"rect": right_geo, "saved": saved_r, "wide_toggle": wide_right}

    # middle: drag away and release -> undock
    mid_x = area["x"] + max(margin, (area["w"] - card.width()) // 2)
    _drag_synthetic_to(card, mid_x, area["y"] + 130)
    mid_geo = _rect_dict(card.geometry())
    assert card.dock_side() is None, f"中间松手未解除吸附：{card.dock_side()} {mid_geo}"
    saved_m = _saved()
    assert saved_m.get("card_dock") in (None, ""), saved_m.get("card_dock")
    assert saved_m.get("card_pos") == {"x": mid_geo["x"], "y": mid_geo["y"]}, saved_m.get("card_pos")
    result["middle"] = {"rect": mid_geo, "saved": saved_m}
    return result


def main() -> int:
    os.environ.pop("QT_QPA_PLATFORM", None)  # force the real platform plugin
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication

    from classmate import pet_card
    from classmate.config import Settings
    from classmate.pet_app import PetApp

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for name in (*SHOTS, "card-window-ask.png", "card-window-practice.png"):
        (OUT_DIR / name).unlink(missing_ok=True)
    app = QApplication.instance() or QApplication(["classmate-card-check"])
    platform = QGuiApplication.platformName()
    if sys.platform == "win32" and platform != "windows":
        raise SystemExit(f"需要真实 windows 平台，当前：{platform}")
    evidence: dict = {"ok": False, "platform": platform, "rounds": [], "drag": {}}
    with tempfile.TemporaryDirectory(prefix="classmate_card_window_") as tmp:
        settings = Settings(data_dir=Path(tmp) / "data")
        evidence["seeded"] = _seed_real_run(settings)
        pa = PetApp(settings, hotkey_spec="", hidden=True)
        try:
            evidence["run"] = _select_real_run(pa)
            pa.show_card()
            _settle(280)
            card = pa.card
            assert card.isVisible() and card.windowHandle() is not None
            screen = QGuiApplication.screenAt(card.frameGeometry().center()) or QGuiApplication.primaryScreen()
            area = _rect_dict(screen.availableGeometry())
            evidence["screen"] = area
            anchor = card.pos()
            a_xy = (anchor.x(), anchor.y())
            evidence["anchor"] = {"x": anchor.x(), "y": anchor.y()}
            assert (card.width(), card.height()) == pet_card.CARD_SIZES["ask"], card.size()

            evidence["focus"] = _ask_focus_check(pa, area)
            evidence["wide"] = _wide_check(pa, area)
            _clear_focus(pa)
            evidence["rounds"] = _tab_rounds(card, area, a_xy, 3)

            evidence["practice"] = _practice_check(pa, area)
            evidence["quiz"] = _quiz_check(pa, area)
            from PySide6.QtCore import Qt
            from PySide6.QtTest import QTest

            QTest.mouseClick(card.ask_tab_btn, Qt.LeftButton)
            _settle(160)

            drag = _drag_with_synthetic_events(pa, settings, area)
            drag["button_press_kept_pos"] = _button_press_does_not_drag(card)
            after = card.pos()
            drag["after_drag_rounds"] = _tab_rounds(card, area, (after.x(), after.y()), 1)
            evidence["drag"] = drag

            evidence["native_drag"] = _native_os_drag(pa, settings, screen)
            native = evidence["native_drag"]
            if native.get("ran"):
                npos = card.pos()
                native["after_native_rounds"] = _tab_rounds(card, area, (npos.x(), npos.y()), 1)

            evidence["dock"] = _dock_snap_checks(pa, area)
            assert card.isVisible(), "验收结束后卡片不可见"
            evidence["ok"] = True
        finally:
            try:
                pa.shutdown()
            except Exception:
                pass
            app.processEvents()

    (OUT_DIR / "card-window.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        "CARD_WINDOW_OK",
        json.dumps(
            {k: evidence.get(k) for k in ("platform", "anchor", "focus", "wide", "drag", "native_drag", "dock")},
            ensure_ascii=False,
        )[:4000],
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())