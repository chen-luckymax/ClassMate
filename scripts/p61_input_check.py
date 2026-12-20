"""P6.1 self-check: render the ask-card input row at 432 and 360 widths.

Saves ``p61-input-432.png`` and ``p61-input-360.png`` under
``artifacts/self-check/latest/`` and asserts the point/voice/send buttons fit
their own label metrics at both widths, with no overlap and a usable input.

Runs offscreen so no window flashes on the desktop.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

OUT_DIR = ROOT / "artifacts" / "self-check" / "latest"

NOTE = """# Go 结构体

## 练习 一

- 改这里：把输出改成 `one`。

```go
package main

func main() {}
```
"""

_PADDING = {"point": (4, 1), "voice": (10, 1), "primary": (12, 0)}


def _check_row(card, width: int) -> None:
    from PySide6.QtWidgets import QApplication

    card.resize(width, 760)
    QApplication.processEvents()
    buttons = [card.point_btn, card.voice_btn, card.send_btn]
    for btn in buttons:
        pad, border = _PADDING[btn.objectName()]
        from classmate.pet_card_input import expected_width

        expected = expected_width(btn, btn.text(), side_padding=pad, border=border)
        assert btn.width() >= expected, (
            f"{btn.objectName()} clipped at {width}px: width={btn.width()} "
            f"expected={expected} text={btn.text()!r}"
        )
    assert card.input.width() >= 80, f"input too narrow at {width}px"


def main() -> int:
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
    app = QApplication.instance() or QApplication(["p61-input-check"])

    with tempfile.TemporaryDirectory(prefix="classmate_p61_") as tmp:
        settings = Settings(data_dir=Path(tmp) / "data")
        folder = settings.data_dir / "videos" / "demo"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "timeline.json").write_text(
            '{"title":"Go 结构体","duration":600,"source_url":""}', encoding="utf-8"
        )
        (folder / "run.json").write_text(
            '{"status":"done","source":"demo"}', encoding="utf-8"
        )
        (folder / "note.md").write_text(NOTE, encoding="utf-8")

        pa = PetApp(settings, hotkey_spec="", hidden=True)
        pa.controller.refresh()
        pa.show_card()
        app.processEvents()
        card = pa.card

        _check_row(card, 432)
        card.grab().save(str(OUT_DIR / "p61-input-432.png"))

        # Narrow floor with the longest voice label ("识别中…").
        pa.controller.voice_busy = True
        card.apply_voice_state()
        _check_row(card, 360)
        card.grab().save(str(OUT_DIR / "p61-input-360.png"))

        pa.shutdown()
        app.processEvents()

    print("saved:", OUT_DIR / "p61-input-432.png")
    print("saved:", OUT_DIR / "p61-input-360.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
