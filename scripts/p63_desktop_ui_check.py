"""P6.3 desktop UI self-check: focus menu, source chip, screenshot preview, auto focus.

Produces under ``artifacts/self-check/latest/``:
  * ``p63-focus-menu.png``        custom-drawn "指哪问" popup (A1)
  * ``p63-auto-focus-source.png`` pending panel with the "来自：…" source chip (A2)
  * ``p63-screenshot-preview.png`` pending panel with a screenshot thumbnail (A3)
  * ``p63-desktop-auto-focus.png`` lightweight auto-focus marker + status copy (G2)

The script does not move the real mouse, does not inject real keyboard events,
and reads geometry / pixmaps from live Qt widgets via ``widget.grab()``. No
``CLASSMATE_ALLOW_REAL_MOUSE`` opt-in is required.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

OUT_DIR = ROOT / "artifacts" / "self-check" / "latest"

SOURCE_LABEL = "来自：第 2 节 · 用 tag 改 JSON 里的字段名（01:42–02:28）"
NOTE_SENTENCE = "结构体里的 tag 字段用来告诉序列化库这个 JSON 键该叫什么名字。"
PREVIEW_CAPTION = "来自截图 · 识别到的文字"
AUTO_FOCUS_STATUS = "看到你在看课，小页自动陪你专注中"


def _make_preview_png(path: Path) -> None:
    """Paint a local placeholder screenshot; the check does not touch the backend."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QPainter, QPixmap

    pix = QPixmap(320, 200)
    pix.fill(QColor("#FFF1E2"))
    painter = QPainter(pix)
    painter.setPen(QColor("#A74727"))
    painter.drawText(20, 60, "截图区域：代码片段")
    painter.drawText(20, 100, "tag: `name`")
    painter.end()
    pix.save(str(path))


def _ready_pending(source_label: str, content: str, preview_path: str = "") -> dict:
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


def main() -> int:
    # Force the real platform plugin: offscreen cannot match the Windows CJK
    # font, so the panel shots would render tofu. No real mouse/keyboard is
    # touched; events are Qt synthetic events and widget.grab().
    os.environ.pop("QT_QPA_PLATFORM", None)
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication

    from classmate import pet_controller, segment_help, tutor
    from classmate.config import Settings
    from classmate.pet_app import PetApp

    tutor.answer_question = lambda *a, **k: "ok"
    segment_help.segment_window = lambda work_dir, t: {
        "ok": True, "start": 60.0, "end": 120.0, "title": "x"
    }
    pet_controller.capture_foreground = lambda: {}

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication(["p63-desktop-ui"])
    platform = QGuiApplication.platformName()
    if sys.platform == "win32" and platform != "windows":
        raise SystemExit(f"需要真实 windows 平台，当前：{platform}")

    report: dict = {"screenshots": {}, "assertions": {}, "platform": platform}

    with tempfile.TemporaryDirectory(prefix="classmate_p63_") as tmp:
        settings = Settings(data_dir=Path(tmp) / "data")
        folder = settings.data_dir / "videos" / "demo"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "timeline.json").write_text(
            '{"title":"Go 结构体","duration":600,"source_url":""}', encoding="utf-8"
        )
        (folder / "run.json").write_text('{"status":"done","source":"demo"}', encoding="utf-8")
        (folder / "note.md").write_text("# 笔记\n结构体是自定义类型。\n", encoding="utf-8")

        pa = PetApp(settings, hotkey_spec="", hidden=True)
        pa.controller.refresh()
        pa.show_card()
        app.processEvents()
        card = pa.card

        # -- A1: custom-drawn point menu popup --------------------------------
        menu = card._build_point_menu()  # type: ignore[attr-defined]
        anchor = card.point_btn.mapToGlobal(card.point_btn.rect().bottomLeft())
        menu.show_at(anchor)
        app.processEvents()
        items = menu.items()
        titles = [item["title"] for item in items]
        assert titles == ["自动识别当前内容", "截图/框选屏幕", "划字读取文字"], titles
        assert menu.isVisible()
        assert menu.current_index() == 0
        menu.grab().save(str(OUT_DIR / "p63-focus-menu.png"))
        report["screenshots"]["focus_menu"] = "p63-focus-menu.png"
        report["assertions"]["focus_menu"] = {
            "titles": titles,
            "visible": menu.isVisible(),
            "current_index": menu.current_index(),
        }
        menu.close()
        app.processEvents()
        # The popup deactivated the card; restore it for the later panel shots.
        pa.show_card()
        app.processEvents()

        # -- A2: source chip over the full multi-line snippet preview ---------
        card.controller.focus_ui_state = lambda: _ready_pending(SOURCE_LABEL, NOTE_SENTENCE)  # type: ignore[attr-defined]
        card.refresh_focus_ui()
        app.processEvents()
        source_text = card.focus_source_block.source_chip.text()
        snippet = card.focus_editor.toPlainText()
        assert source_text == SOURCE_LABEL, source_text
        assert snippet == NOTE_SENTENCE, snippet
        assert card.focus_editor.isEnabled()
        assert not card.focus_cancel_btn.isHidden()
        card.grab().save(str(OUT_DIR / "p63-auto-focus-source.png"))
        report["screenshots"]["auto_focus_source"] = "p63-auto-focus-source.png"
        report["assertions"]["auto_focus_source"] = {
            "source_label": source_text,
            "content": snippet,
            "editor_enabled": card.focus_editor.isEnabled(),
            "cancel_visible": not card.focus_cancel_btn.isHidden(),
        }

        # -- A3: screenshot thumbnail with the editable snippet ---------------
        preview_png = Path(tmp) / "focus_preview.png"
        _make_preview_png(preview_png)
        card.controller.focus_ui_state = lambda: _ready_pending(  # type: ignore[attr-defined]
            SOURCE_LABEL, NOTE_SENTENCE, preview_path=str(preview_png)
        )
        card.refresh_focus_ui()
        app.processEvents()
        preview_pixmap = card.focus_source_block.preview_image.pixmap()
        caption = card.focus_source_block.preview_caption.text()
        assert preview_pixmap is not None and not preview_pixmap.isNull()
        assert 120 <= preview_pixmap.width() <= 160, preview_pixmap.width()
        assert caption == PREVIEW_CAPTION, caption
        assert card.focus_editor.isEnabled()
        assert not card.focus_source_block.preview_row_widget.isHidden()
        assert card.focus_source_block.bottom_note.isVisible()
        card.grab().save(str(OUT_DIR / "p63-screenshot-preview.png"))
        report["screenshots"]["screenshot_preview"] = "p63-screenshot-preview.png"
        report["assertions"]["screenshot_preview"] = {
            "preview_width": preview_pixmap.width(),
            "caption": caption,
            "editor_enabled": card.focus_editor.isEnabled(),
            "bottom_note": card.focus_source_block.bottom_note.text(),
        }

        # -- G2: lightweight auto-focus marker + backend status copy ----------
        # ``auto_focus_active`` is a read-only property over the tracker; flip
        # the tracker flag synthetically. No real focus is grabbed.
        card.controller._auto_focus.active = True  # type: ignore[attr-defined]
        card.set_status(AUTO_FOCUS_STATUS)
        card.refresh_focus_ui()
        app.processEvents()
        chip_visible = not card.auto_focus_chip.isHidden()
        status_text = card.status_label.text()
        chip_focus_policy = int(card.auto_focus_chip.focusPolicy())
        assert chip_visible
        assert AUTO_FOCUS_STATUS in status_text, status_text
        assert chip_focus_policy == 0  # Qt.NoFocus: marker never grabs focus
        card.grab().save(str(OUT_DIR / "p63-desktop-auto-focus.png"))
        report["screenshots"]["desktop_auto_focus"] = "p63-desktop-auto-focus.png"
        report["assertions"]["desktop_auto_focus"] = {
            "chip_visible": chip_visible,
            "status": status_text,
            "chip_focus_policy": chip_focus_policy,
        }

        pa.shutdown()
        app.processEvents()

    report["note"] = "No real mouse movement or real keyboard injection; geometry read from live Qt widgets."
    (OUT_DIR / "p63-desktop-ui.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
