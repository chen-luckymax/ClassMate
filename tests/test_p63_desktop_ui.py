"""P6.3 desktop small-page UI tests: point menu popup, source chip, screenshot
preview thumbnail, and the lightweight auto-focus marker.

Runs offscreen. Events are Qt synthetic events (QKeyEvent / sendEvent); no
real mouse is moved and no real keyboard is injected.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor, QKeyEvent, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

from classmate import pet_controller, segment_help, tutor
from classmate.config import Settings
from classmate.pet_card import AskCard


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication(["pytest-p63"])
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


def _controller(tmp_path, monkeypatch, run_id: str = "demo", title: str = "结构体") -> pet_controller.PetController:
    settings = Settings(data_dir=tmp_path / "data")
    _make_run(settings, run_id, title)
    monkeypatch.setattr(tutor, "answer_question", lambda *a, **k: "这一段讲清楚了。")
    monkeypatch.setattr(tutor, "note_markdown", lambda _dir: "# 笔记\n结构体")
    monkeypatch.setattr(pet_controller, "capture_foreground", lambda: {})
    controller = pet_controller.PetController(settings, hotkey_spec="")
    controller.select_manual(
        {"run_id": run_id, "title": title, "work_dir": str(settings.data_dir / "videos" / run_id)}
    )
    return controller


def _card_with_state(controller, state: dict) -> AskCard:
    card = AskCard(controller)
    controller.focus_ui_state = lambda: state  # type: ignore[attr-defined]
    card.refresh_focus_ui()
    return card


def _ready_state(source_label: str, content: str, preview_path: str = "") -> dict:
    return {
        "pending": {
            "status": "ready",
            "content": content,
            "source_label": source_label,
            "preview_path": preview_path,
            "source_kind": "screen" if preview_path else "video",
            "focus_error": "",
            "loading_text": "",
            "section": "第 2 节",
            "timecode": "01:42–02:28",
            "options": [],
        },
        "flow": None,
        "action": None,
    }


def _write_preview_png(path: Path) -> None:
    pix = QPixmap(240, 160)
    pix.fill(QColor("#FFF1E2"))
    painter = QPainter(pix)
    painter.setPen(QColor("#A74727"))
    painter.drawText(20, 50, "截图区域：代码片段")
    painter.drawText(20, 90, "tag: `name`")
    painter.end()
    pix.save(str(path))


def _key(widget, key: Qt.Key) -> None:
    event = QKeyEvent(QEvent.KeyPress, key, Qt.NoModifier)
    QApplication.sendEvent(widget, event)
    QApplication.processEvents()


# -- A1: custom-drawn point menu popup --------------------------------------


def test_point_menu_lists_three_entries_with_titles_and_subtitles(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    card = AskCard(controller)
    menu = card._build_point_menu()

    items = menu.items()
    assert [item["title"] for item in items] == [
        "识别当前播放位置",
        "框选屏幕提问",
        "划字读取文字",
    ]
    assert all(item["subtitle"].strip() for item in items)
    assert "不读桌面" in items[0]["subtitle"]
    assert "原图" in items[1]["subtitle"]
    assert "拖选" in items[2]["subtitle"]
    assert menu.current_index() == 0


def test_point_menu_row_click_emits_matching_signal(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    card = AskCard(controller)
    auto: list[int] = []
    shot: list[int] = []
    area: list[int] = []
    card.autoFocusRequested.connect(lambda: auto.append(1))
    card.pointRequested.connect(lambda: shot.append(1))
    card.areaFocusRequested.connect(lambda: area.append(1))

    menu = card._build_point_menu()
    menu._rows[0].clicked.emit(0)  # noqa: SLF001
    assert auto == [1]
    assert shot == [] and area == []

    menu2 = card._build_point_menu()
    menu2._rows[1].clicked.emit(1)  # noqa: SLF001
    assert shot == [1]

    menu3 = card._build_point_menu()
    menu3._rows[2].clicked.emit(2)  # noqa: SLF001
    assert area == [1]


def test_point_menu_keyboard_navigation_enter_and_escape(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    card = AskCard(controller)
    area: list[int] = []
    point: list[int] = []
    card.areaFocusRequested.connect(lambda: area.append(1))
    card.pointRequested.connect(lambda: point.append(1))

    menu = card._build_point_menu()
    menu.show_at(card.point_btn.mapToGlobal(card.point_btn.rect().bottomLeft()))
    QApplication.processEvents()
    assert menu.isVisible()

    # Down twice -> last row (划字读取文字), Enter triggers area focus.
    _key(menu, Qt.Key_Down)
    _key(menu, Qt.Key_Down)
    assert menu.current_index() == 2
    _key(menu, Qt.Key_Enter)
    assert area == [1]

    # New menu: wrap Up from row 0 to last, then Enter area again.
    menu2 = card._build_point_menu()
    menu2.show_at(card.point_btn.mapToGlobal(card.point_btn.rect().bottomLeft()))
    QApplication.processEvents()
    _key(menu2, Qt.Key_Up)
    assert menu2.current_index() == 2
    _key(menu2, Qt.Key_Enter)
    assert area == [1, 1]

    # Esc closes the popup without emitting a selection.
    menu3 = card._build_point_menu()
    menu3.show_at(card.point_btn.mapToGlobal(card.point_btn.rect().bottomLeft()))
    QApplication.processEvents()
    _key(menu3, Qt.Key_Escape)
    assert not menu3.isVisible()
    assert point == []


# -- A2: source chip ---------------------------------------------------------


def test_focus_panel_shows_source_label_and_full_snippet(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    source = "来自：第 2 节 · 用 tag 改 JSON 里的字段名（01:42–02:28）"
    content = "结构体里的 tag 字段用来告诉序列化库这个 JSON 键该叫什么名字。"
    card = _card_with_state(controller, _ready_state(source, content))

    block = card.focus_source_block
    assert block.source_chip.text() == source
    assert card.focus_editor.toPlainText() == content
    assert card.focus_editor.isEnabled()
    assert not card.focus_cancel_btn.isHidden()
    assert not block.bottom_note.isHidden()


def test_focus_panel_falls_back_to_section_timecode_when_label_missing(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    state = _ready_state("", "笔记句")
    state["pending"]["source_label"] = ""
    card = _card_with_state(controller, state)

    chip = card.focus_source_block.source_chip.text()
    assert chip.startswith("来自：")
    assert "第 2 节" in chip and "01:42–02:28" in chip


# -- A3: screenshot preview thumbnail ----------------------------------------


def test_focus_panel_renders_screenshot_thumbnail(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    preview = tmp_path / "focus_preview.png"
    _write_preview_png(preview)
    card = _card_with_state(
        controller,
        _ready_state("来自：截图区域", "圈出来的代码片段", preview_path=str(preview)),
    )

    block = card.focus_source_block
    pixmap = block.preview_image.pixmap()
    assert pixmap is not None and not pixmap.isNull()
    assert 120 <= pixmap.width() <= 160
    assert block.preview_caption.text() == "来自截图 · 识别到的文字"
    assert not block.preview_row_widget.isHidden()
    assert card.focus_editor.isEnabled()
    assert not block.bottom_note.isHidden()


def test_focus_panel_hides_preview_when_path_missing(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    card = _card_with_state(controller, _ready_state("来自：字幕 01:23 附近", "笔记句"))

    block = card.focus_source_block
    assert block.preview_row_widget.isHidden()
    assert block.preview_image.pixmap().isNull()


# -- G2: lightweight auto-focus marker --------------------------------------


def test_auto_focus_chip_visible_and_never_grabs_focus(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    controller._auto_focus.active = True  # type: ignore[attr-defined]
    card = AskCard(controller)
    card.refresh_focus_ui()

    assert not card.auto_focus_chip.isHidden()
    assert "专注中" in card.auto_focus_chip.text()
    # Qt.NoFocus == 0: the marker must not take keyboard focus.
    assert int(card.auto_focus_chip.focusPolicy()) == 0

    card.set_status("看到你在看课，小页自动陪你专注中")
    assert "自动陪你专注中" in card.status_label.text()


def test_auto_focus_chip_hidden_when_inactive(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    controller._auto_focus.active = False  # type: ignore[attr-defined]
    card = AskCard(controller)
    card.refresh_focus_ui()
    assert card.auto_focus_chip.isHidden()


def test_screenshot_focus_card_hides_editor_and_explains_direct_image(qapp, tmp_path, monkeypatch):
    controller = _controller(tmp_path, monkeypatch)
    image = tmp_path / "shot.png"
    _write_preview_png(image)
    assert controller.present_focus_image(str(image)) is True
    card = AskCard(controller)
    card.refresh_focus_ui()

    assert card.focus_title.text() == "你指的是这张截图"
    assert card.focus_editor.isHidden()
    assert card.focus_source_block.preview_caption.text().find("原图直接发给小页") >= 0
    assert "不做文字识别" in card.focus_source_block.preview_caption.text()
    assert card.focus_source_block.bottom_note.text() == "已截图发给小页看图"
    labels = [btn.text() for btn in card._strategy_btns]  # noqa: SLF001
    assert "这张图在讲什么" in labels and "哪里有问题" in labels
