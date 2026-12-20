"""P6.1 regression tests: the ask-card input row buttons must never clip labels.

The point/voice/send buttons used fixed narrow widths that clipped Chinese
labels ("指哪问", "识别中…", "发送") once QSS side padding was added. Buttons
now size to their own font metrics plus padding/border. These tests check the
default 432 width and the 360 narrow floor, across every voice button state.
"""

from __future__ import annotations

import json
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import QApplication

from classmate import segment_help, tutor
from classmate.config import Settings
from classmate.pet_app import PetApp
from classmate.pet_card_input import expected_width


# objectName -> (side padding px, border px) matching the QSS sheet.
_PADDING = {"point": (4, 1), "voice": (10, 1), "primary": (12, 0)}


@pytest.fixture(scope="session")
def qapp():
    return QApplication.instance() or QApplication(["pytest-pet-input"])


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setattr(tutor, "answer_question", lambda *a, **k: "ok")
    monkeypatch.setattr(tutor, "note_markdown", lambda work_dir: "# 笔记\n结构体是自定义类型。\n")
    monkeypatch.setattr(
        segment_help,
        "segment_window",
        lambda work_dir, t: {"ok": True, "start": 60.0, "end": 120.0, "title": "x"},
    )
    data = Settings(data_dir=tmp_path / "data")
    folder = data.data_dir / "videos" / "demo"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "timeline.json").write_text(
        json.dumps({"title": "结构体入门", "duration": 600, "source_url": ""}), encoding="utf-8"
    )
    (folder / "run.json").write_text(json.dumps({"status": "done", "source": "demo"}), encoding="utf-8")
    (folder / "note.md").write_text("# 笔记\n结构体是自定义类型。\n", encoding="utf-8")
    os.utime(folder, (time.time(), time.time()))
    return data


@pytest.fixture
def pa(qapp, settings):
    app = PetApp(settings, hotkey_spec="", hidden=True)
    app.controller.refresh()
    yield app
    app.shutdown()
    qapp.processEvents()


def _card_geo(widget, card) -> QRect:
    top_left = widget.mapTo(card, widget.rect().topLeft())
    return QRect(top_left.x(), top_left.y(), widget.width(), widget.height())


def _assert_row_fits(card, *, width: int) -> None:
    card.resize(width, 760)
    QApplication.processEvents()

    buttons = [card.point_btn, card.voice_btn, card.send_btn]
    geometries = [_card_geo(btn, card) for btn in buttons]
    for btn, geo in zip(buttons, geometries):
        pad, border = _PADDING[btn.objectName()]
        expected = expected_width(btn, btn.text(), side_padding=pad, border=border)
        assert btn.width() >= expected, (
            f"{btn.objectName()} 文案被裁切：width={btn.width()} expected={expected} text={btn.text()!r}"
        )
        assert geo.width() >= expected

    # Buttons must not overlap each other.
    for left, right in zip(geometries, geometries[1:]):
        assert left.right() <= right.left(), (
            f"按钮重叠：{left} 与 {right}"
        )

    # The text edit still has a usable input width at both widths.
    input_geo = _card_geo(card.input, card)
    assert input_geo.width() >= 80, f"输入框过窄：{input_geo.width()}px"


def test_input_row_fits_default_width(pa) -> None:
    _assert_row_fits(pa.card, width=432)


def test_input_row_fits_narrow_floor(pa) -> None:
    _assert_row_fits(pa.card, width=360)


def test_voice_button_refits_every_state(pa) -> None:
    card = pa.card
    controller = pa.controller
    card.resize(360, 760)
    QApplication.processEvents()

    states = [
        ("ready", False, False, False, {"status": "ready"}),
        ("recording", True, False, False, {"status": "ready"}),
        ("voice_busy", False, True, False, {"status": "ready"}),
        ("warming", False, False, False, {"status": "warming", "progress": 45}),
        ("disabled", False, False, True, {"status": "ready"}),
    ]
    for _label, recording, voice_busy, busy, warmup in states:
        controller.recording = recording
        controller.voice_busy = voice_busy
        controller.busy = busy
        controller.voice_warmup = lambda warmup=warmup: warmup
        card.apply_voice_state()
        QApplication.processEvents()

        pad, border = _PADDING["voice"]
        expected = expected_width(card.voice_btn, card.voice_btn.text(), side_padding=pad, border=border)
        assert card.voice_btn.width() >= expected, (
            f"语音按钮 {_label} 文案被裁切：width={card.voice_btn.width()} "
            f"expected={expected} text={card.voice_btn.text()!r}"
        )
