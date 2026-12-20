"""P6.1 regression tests: per-exercise code draft and grading result retention.

The practice card used to reset code and result on every question switch.
These tests check that an edited draft and the last graded result survive
navigation and tab round-trips for the same course/note, and are cleared when
the note changes.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from classmate import pet_card, pet_controller, pet_practice_mixin, segment_help, tutor
from classmate.config import Settings
from classmate.pet_app import PetApp

NOTE = """# Go 结构体

## 练习 一

- 改这里：把输出改成 `one`。

```go
package main

func main() {}
```

## 练习 二

- 改这里：把输出改成 `two`。

```go
package main

func main() {}
```
"""


@pytest.fixture(scope="session")
def qapp():
    return QApplication.instance() or QApplication(["pytest-pet-practice-state"])


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setattr(tutor, "answer_question", lambda *a, **k: "ok")
    monkeypatch.setattr(pet_controller, "capture_foreground", lambda: {})
    monkeypatch.setattr(
        segment_help,
        "segment_window",
        lambda work_dir, t: {"ok": True, "start": 60.0, "end": 120.0, "title": "x"},
    )
    data = Settings(data_dir=tmp_path / "data")
    folder = data.data_dir / "videos" / "demo"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "timeline.json").write_text(
        json.dumps({"title": "Go 结构体", "duration": 600, "source_url": ""}), encoding="utf-8"
    )
    (folder / "run.json").write_text(json.dumps({"status": "done", "source": "demo"}), encoding="utf-8")
    (folder / "note.md").write_text(NOTE, encoding="utf-8")
    os.utime(folder, (time.time(), time.time()))
    return data


@pytest.fixture
def pa(qapp, settings):
    app = PetApp(settings, hotkey_spec="", hidden=True)
    app.controller.refresh()
    app.card.practice_tab_btn.click()
    qapp.processEvents()
    yield app
    app.shutdown()
    qapp.processEvents()


def _wait_until(predicate, timeout_ms: int = 4000) -> bool:
    deadline = time.time() + timeout_ms / 1000.0
    from PySide6.QtTest import QTest

    while time.time() < deadline:
        QApplication.processEvents()
        if predicate():
            return True
        QTest.qWait(20)
    return bool(predicate())


def test_draft_survives_prev_next(pa) -> None:
    card = pa.card
    assert len(card._practice_exercises) == 2

    card.practice_code.setPlainText("// draft one")
    card.practice_next_btn.click()
    QApplication.processEvents()
    assert "// draft one" not in card.practice_code.toPlainText()

    card.practice_prev_btn.click()
    QApplication.processEvents()
    assert card.practice_code.toPlainText() == "// draft one"


def test_result_survives_prev_next(pa, monkeypatch) -> None:
    card = pa.card

    def fake_submit(settings, *, run_id, exercise, code, progress=None):
        return {
            "ok": True,
            "verdict": "correct",
            "correct": True,
            "feedback": "改对了。",
            "stdout": "ok",
        }

    monkeypatch.setattr(pet_practice_mixin, "submit_exercise", fake_submit)
    card.practice_code.setPlainText("// edited one")
    card.practice_submit_btn.click()
    assert _wait_until(lambda: not card._practice_busy)
    assert "改对了" in card.practice_result.toPlainText()
    assert "做对了" in card.status_label.text()

    card.practice_next_btn.click()
    QApplication.processEvents()
    card.practice_prev_btn.click()
    QApplication.processEvents()
    assert "改对了" in card.practice_result.toPlainText()
    assert "做对了" in card.status_label.text()
    assert "// edited one" in card.practice_code.toPlainText()


def test_tab_round_trip_keeps_draft(pa) -> None:
    card = pa.card
    card.practice_code.setPlainText("// draft round trip")

    card.ask_tab_btn.click()
    QApplication.processEvents()
    card.practice_tab_btn.click()
    QApplication.processEvents()
    assert card.practice_code.toPlainText() == "// draft round trip"


def test_note_change_resets_draft(pa, settings) -> None:
    card = pa.card
    card.practice_code.setPlainText("// stale draft")

    note = Path(settings.data_dir) / "videos" / "demo" / "note.md"
    note.write_text(NOTE, encoding="utf-8")
    os.utime(note.parent, (time.time(), time.time()))
    card.refresh_practice(force=True)
    QApplication.processEvents()

    assert "// stale draft" not in card.practice_code.toPlainText()
    assert "package main" in card.practice_code.toPlainText()


def test_zoom_editor_syncs_back_to_card_draft(pa, monkeypatch) -> None:
    card = pa.card
    card.practice_code.setPlainText("package main\n// starter")

    class FakeDialog:
        def __init__(self, code: str, parent=None, **_kwargs) -> None:
            self._code = code

        def exec(self) -> None:
            self._code = "package main\n// zoom edited"

        def code(self) -> str:
            return self._code

    monkeypatch.setattr(pet_practice_mixin, "CodeZoomDialog", FakeDialog)
    card._open_code_zoom()
    QApplication.processEvents()
    assert "// zoom edited" in card.practice_code.toPlainText()
    # The edited zoom text is also retained in the per-question draft.
    card.practice_next_btn.click()
    QApplication.processEvents()
    card.practice_prev_btn.click()
    QApplication.processEvents()
    assert "// zoom edited" in card.practice_code.toPlainText()
