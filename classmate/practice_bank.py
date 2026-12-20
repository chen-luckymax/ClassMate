"""Tk-free helpers shared by the desktop ask card's practice flow.

Loading a run's Go exercises, submitting starter code through the same service
as the HTTP API, and turning the grading result into a headline + plain-language
body. Kept free of Tkinter/Qt so both tests and the Qt pet can import it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from .exercises import ExerciseStarter, extract_exercises
from .practice_text import result_view

# tone -> colour, matching the web card's success / error / warning.
_TONE_COLORS = {"success": "#116b63", "error": "#9b2c1d", "warning": "#9a5b16"}
FAILED_COLOR = "#9b2c1d"
MUTED_COLOR = "#6d756f"


def load_run_exercises(work_dir: str | Path) -> list[ExerciseStarter]:
    """Exercises in a run's note; empty when the note is missing or has none."""
    try:
        markdown = (Path(work_dir) / "note.md").read_text(encoding="utf-8")
    except OSError:
        return []
    return extract_exercises(markdown)


def submit_exercise(
    settings: Any,
    *,
    run_id: str,
    exercise: ExerciseStarter,
    code: str,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """One submission through the same service the HTTP API and the web UI use."""
    from .service import TaskService

    payload = {
        "code": code,
        "question": exercise.question,
        "language": exercise.language,
        "run_id": run_id,
    }
    reference_answer = str(getattr(exercise, "reference_answer", "") or "")
    if reference_answer:
        payload["reference_answer"] = reference_answer
    return TaskService(settings).submit_exercise(payload, progress=progress)


def describe_result(result: dict[str, Any]) -> tuple[str, str]:
    """(headline, colour) for the status line above the result box."""
    view = result_view(result)
    if view["detail"]:
        return f"提交失败：{view['detail']}", FAILED_COLOR
    return str(view["title"]), _TONE_COLORS.get(str(view["tone"]), MUTED_COLOR)


def result_body(result: dict[str, Any]) -> str:
    """Plain-language blocks in reading order: output, error, meaning, how to fix."""
    view = result_view(result)
    if view["detail"]:
        return str(view["detail"])
    parts: list[str] = []
    for block in view["blocks"]:
        parts.append(f"{block['label']}：\n{block['text']}")
    parts.extend(view["notes"])
    return "\n\n".join(parts) or "（没有额外说明）"