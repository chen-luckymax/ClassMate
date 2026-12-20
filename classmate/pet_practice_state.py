"""Per-exercise draft and grading-result retention for the practice card.

The card used to reset code and result on every question switch; this store
keeps each exercise's edited draft and last graded result so going back and
forth (or switching tabs) restores them. State is keyed by exercise key,
falling back to the index when an exercise has no key.

The result-box geometry helpers live here too, keeping the card widget class
small enough for the code-audit line budget.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PySide6.QtWidgets import QPushButton, QTextBrowser

# Coarse grading stages reported by the worker (matches practice.py grader).
STAGE_TEXT: dict[str, str] = {
    "running": "正在本机沙箱运行代码…",
    "grading": "已运行，正在对照题面批改…",
    "formatting": "已运行，正在整理批改结果…",
}

STAGE_TEXT_ANSWER: dict[str, str] = {
    "running": "正在提交你的答案…",
    "grading": "正在对照题目和参考答案批改…",
    "formatting": "正在整理批改结果…",
}


def stage_text(stage: str, *, is_text: bool = False) -> str:
    table = STAGE_TEXT_ANSWER if is_text else STAGE_TEXT
    return table.get(str(stage), table["running"])

# Result box minimum height for a one-line hint. The result now grows to its
# natural height instead of being capped by an internal scrolling box.
RESULT_MIN_HEIGHT = 28


def _entry_key(exercise: Any, index: int) -> str:
    key = str(getattr(exercise, "key", "") or "")
    return key or f"__index_{index}"


@dataclass
class PracticeEntry:
    """Saved draft and last result for one exercise."""

    draft_code: str | None = None
    result: dict[str, Any] | None = None
    result_body: str = ""


class PracticeState:
    """Dictionary-backed store; ``clear`` drops everything on course/note change."""

    def __init__(self) -> None:
        self._entries: dict[str, PracticeEntry] = {}

    def entry_for(self, exercise: Any, index: int) -> PracticeEntry:
        return self._entries.setdefault(_entry_key(exercise, index), PracticeEntry())

    def save_draft(self, exercise: Any, index: int, code: str) -> None:
        self.entry_for(exercise, index).draft_code = code

    def save_result(self, exercise: Any, index: int, result: dict[str, Any], body: str) -> None:
        entry = self.entry_for(exercise, index)
        entry.result = result
        entry.result_body = body

    def clear(self) -> None:
        self._entries.clear()


def fit_practice_result(
    box: QTextBrowser,
    *,
    expanded: bool,
    text_width: int,
) -> int:
    """Size the result box to its full natural height; no internal scroll.

    The practice page owns the single outer scroll. When collapsed the box is
    hidden outright instead of showing a truncated capped block.
    """
    doc = box.document()
    doc.setTextWidth(max(300, text_width))
    natural = int(doc.size().height())
    if not expanded:
        box.setFixedHeight(0)
        box.hide()
        return 0
    box.show()
    height = max(RESULT_MIN_HEIGHT, natural + 12)
    box.setFixedHeight(height)
    return height


def sync_result_toggle(button: QPushButton, *, natural_height: int, expanded: bool) -> None:
    """Show/hide the expand toggle and set its label from the natural height."""
    needs = natural_height + 12 > RESULT_MIN_HEIGHT
    button.setVisible(needs)
    button.setText("收起结果" if expanded else "展开结果")
