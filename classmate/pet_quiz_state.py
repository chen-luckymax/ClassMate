"""Per-question answer retention for the quiz page.

The page used to clear the selection and result on every navigation, so going
back to an answered question lost the chosen option, the ✓/✗ marks, the
explanation and the locked submit state. This store keeps one snapshot per
question index; the page restores it when the question comes back on screen.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class QuizAnswer:
    """Saved answer state for one question."""

    selected_index: int | None = None
    answered: bool = False
    result: dict[str, Any] | None = None
    option_texts: list[str] = field(default_factory=list)
    result_html: str = ""
    statement_expanded: bool = False


class QuizState:
    """Index-keyed snapshots; ``clear`` resets on course/note change."""

    def __init__(self) -> None:
        self._answers: dict[int, QuizAnswer] = {}

    def get(self, index: int) -> QuizAnswer | None:
        return self._answers.get(index)

    def save(self, index: int, answer: QuizAnswer) -> None:
        self._answers[index] = answer

    def discard(self, index: int) -> None:
        self._answers.pop(index, None)

    def answered_indexes(self) -> set[int]:
        return {i for i, answer in self._answers.items() if answer.answered}

    def verdicts(self) -> dict[int, str]:
        """Map answered question index -> ``correct`` / ``incorrect`` / ``uncertain``."""
        result: dict[int, str] = {}
        for index, answer in self._answers.items():
            if not answer.answered:
                continue
            verdict = str((answer.result or {}).get("verdict") or "")
            if verdict:
                result[index] = verdict
        return result

    def clear(self) -> None:
        self._answers.clear()
