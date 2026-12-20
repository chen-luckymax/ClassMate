"""P0-1: single-instance "指哪问" popup lifecycle, close-on-card-events,
screen clamping and opaque-background pixel checks.

Runs offscreen. No real mouse, keyboard or second desktop window is involved.
"""

from __future__ import annotations

import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import QApplication

from classmate import segment_help, tutor
from classmate.config import Settings
from classmate.pet_card import AskCard
from classmate.pet_controller import PetController
from classmate.pet_point_menu import MENU_BG, PointMenuPopup
from PySide6.QtGui import QColor


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication(["pytest-point-menu"])
    yield app


def _make_run(settings: Settings, run_id: str = "demo", title: str = "结构体") -> None:
    folder = settings.data_dir / "videos" / run_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "timeline.json").write_text(
        json.dumps({"title": title, "source_url": ""}, ensure_ascii=False),
        encoding="utf-8",
    )
    (folder / "run.json").write_text(json.dumps({"status": "done"}), encoding="utf-8")
    (folder / "note.md").write_text("# 笔记\n结构体是自定义类型。\n", encoding="utf-8")


def _controller(tmp_path, monkeypatch) -> PetController:
    settings = Settings(data_dir=tmp_path / "data")
    _make_run(settings)
    monkeypatch.setattr(tutor, "answer_question", lambda *a, **k: "这一段讲清楚了。")
    monkeypatch.setattr(tutor, "note_markdown", lambda _dir: "# 笔记\n结构体")
    monkeypatch.setattr(segment_help, "segment_window", lambda _dir, _t: {"ok": False, "error": "x"})
    controller = PetController(settings, hotkey_spec="")
    controller.select_manual(
        {"run_id": "demo", "title": "结构体", "work_dir": str(settings.data_dir / "videos" / "demo")}
    )
    return controller


def _card(tmp_path, monkeypatch) -> AskCard:
    return AskCard(_controller(tmp_path, monkeypatch))


def _open(card: AskCard) -> PointMenuPopup:
    # Show the card first: move/hide/state-change events only fire on a
    # realized top-level window, mirroring the real on-screen flow.
    card.show()
    card._show_point_menu()  # noqa: SLF001
    menu = card._point_menu  # noqa: SLF001
    assert menu is not None
    QApplication.processEvents()
    return menu


# -- single instance / toggle ------------------------------------------------


def test_menu_is_the_same_reused_instance(qapp, tmp_path, monkeypatch):
    card = _card(tmp_path, monkeypatch)
    menu1 = card._build_point_menu()  # noqa: SLF001
    menu2 = card._build_point_menu()  # noqa: SLF001
    assert menu1 is menu2
    assert isinstance(menu1, PointMenuPopup)


def test_show_point_menu_toggles_visible_hidden(qapp, tmp_path, monkeypatch):
    card = _card(tmp_path, monkeypatch)
    menu = _open(card)
    assert menu.isVisible()

    card._show_point_menu()  # noqa: SLF001
    QApplication.processEvents()
    assert not menu.isVisible()


def test_repeated_button_clicks_do_not_stack_popups(qapp, tmp_path, monkeypatch):
    card = _card(tmp_path, monkeypatch)
    # open -> close -> open -> close: four toggles, never a second popup.
    for _ in range(4):
        card.point_btn.click()
    QApplication.processEvents()

    owned = card.findChildren(PointMenuPopup)
    assert len(owned) == 1
    assert owned[0] is card._point_menu  # noqa: SLF001
    assert not owned[0].isVisible()


# -- close when the card moves / hides / switches tabs / deactivates --------


def test_menu_closes_when_card_moves(qapp, tmp_path, monkeypatch):
    card = _card(tmp_path, monkeypatch)
    menu = _open(card)
    card.move(card.pos() + QPoint(48, 12))
    QApplication.processEvents()
    assert not menu.isVisible()


def test_menu_closes_when_card_hides(qapp, tmp_path, monkeypatch):
    card = _card(tmp_path, monkeypatch)
    menu = _open(card)
    card.hide()
    QApplication.processEvents()
    assert not menu.isVisible()


def test_menu_closes_on_tab_switch(qapp, tmp_path, monkeypatch):
    card = _card(tmp_path, monkeypatch)
    menu = _open(card)
    card.switch_tab("practice")
    QApplication.processEvents()
    assert not menu.isVisible()


def test_menu_closes_when_card_minimized(qapp, tmp_path, monkeypatch):
    card = _card(tmp_path, monkeypatch)
    menu = _open(card)
    card.showMinimized()
    QApplication.processEvents()
    assert not menu.isVisible()


# -- geometry clamping / flipping --------------------------------------------


def test_menu_geometry_clamped_to_available_area(qapp, tmp_path, monkeypatch):
    card = _card(tmp_path, monkeypatch)
    menu = card._build_point_menu()  # noqa: SLF001
    area = QRect(100, 100, 800, 600)
    anchor = QPoint(850, 650)  # outside the bottom-right of the area
    menu.show_at(anchor, area=area)
    QApplication.processEvents()

    geo = menu.geometry()
    assert geo.left() >= area.left()
    assert geo.right() <= area.right()
    assert geo.top() >= area.top()
    assert geo.bottom() <= area.bottom()


def test_menu_flips_above_button_when_near_bottom(qapp, tmp_path, monkeypatch):
    card = _card(tmp_path, monkeypatch)
    menu = card._build_point_menu()  # noqa: SLF001
    area = QRect(0, 0, 400, 300)
    button_top = QPoint(50, 150)
    anchor = QPoint(50, 152)  # just under the button
    menu.show_at(anchor, above_anchor=button_top, area=area)
    QApplication.processEvents()

    geo = menu.geometry()
    assert geo.bottom() <= button_top.y() + 2
    assert geo.top() >= area.top()


# -- opaque background --------------------------------------------------------


def test_menu_background_is_opaque_solid(qapp, tmp_path, monkeypatch):
    card = _card(tmp_path, monkeypatch)
    menu = card._build_point_menu()  # noqa: SLF001
    menu.adjustSize()
    pix = menu.grab()
    image = pix.toImage()
    cx, cy = image.width() // 2, image.height() // 2
    color = image.pixelColor(cx, cy)

    assert color.alpha() == 255
    bg = QColor(MENU_BG)
    # The center sits on a non-highlighted row (transparent over the solid
    # fill); allow only a small rounding/antialias drift from the base color.
    assert abs(color.red() - bg.red()) <= 6
    assert abs(color.green() - bg.green()) <= 6
    assert abs(color.blue() - bg.blue()) <= 6
