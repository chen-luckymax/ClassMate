"""Knowledge mini-quiz grounded in one course note (read-only)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .. import review_bank as bank
from ..core import Database, NotFoundError, ValidationError, now_iso
from ..desktop_runs import load_runs
from ..library import get_note
from ..structured_quiz import build_note_questions, grade_structured
from ..learner.concepts import clean_concept_name

QUIZ_LIMIT = 5


def _pick_run_id(settings: Any) -> str:
    try:
        runs = load_runs(settings)
    except Exception:
        runs = []
    for run in runs:
        run_id = str(run.get("run_id") or "").strip()
        work = Path(str(run.get("work_dir") or ""))
        if run_id and (work / "note.md").is_file():
            return run_id
    raise NotFoundError("还没有可出小测的笔记，先学完一节再来。")


def _clean_run_id(run_id: Any) -> str:
    if not isinstance(run_id, str):
        raise ValidationError("run_id 必须是字符串")
    value = run_id.strip()
    if len(value) > 160 or any(ord(ch) < 32 for ch in value):
        raise ValidationError("run_id 不合法")
    return value


def _note_and_href(settings: Any, db: Database | None, run_id: str) -> tuple[dict[str, Any], str]:
    target = _clean_run_id(run_id) or _pick_run_id(settings)
    note = get_note(settings, db, target)
    return note, f"/classroom?run={note['run_id']}"


def quiz_for(settings: Any, db: Database | None, run_id: str = "") -> dict[str, Any]:
    note, href = _note_and_href(settings, db, run_id)
    questions = build_note_questions(str(note.get("markdown") or ""), limit=QUIZ_LIMIT)
    return {
        "run_id": str(note.get("run_id") or ""),
        "title": str(note.get("title") or ""),
        "course": str(note.get("course") or ""),
        "source_href": href,
        "questions": [
            {
                "key": q.key,
                "title": q.title,
                "prompt": q.prompt,
                "options": list(q.options),
                "certainty": q.certainty,
                "reason": q.reason,
            }
            for q in questions
        ],
    }


def grade_quiz(
    settings: Any,
    db: Database | None,
    *,
    run_id: str,
    question_key: str,
    selected_index: int,
) -> dict[str, Any]:
    key = _clean_run_id(question_key)
    if not key:
        raise ValidationError("question_key 不能为空")
    if isinstance(selected_index, bool) or not isinstance(selected_index, int):
        raise ValidationError("selected_index 必须是整数")
    note, href = _note_and_href(settings, db, run_id)
    questions = build_note_questions(str(note.get("markdown") or ""), limit=QUIZ_LIMIT)
    question = next((item for item in questions if item.key == key), None)
    if question is None:
        raise NotFoundError("这道小测题已经过期，请重新生成小测", details={"question_key": key})
    if not 0 <= selected_index < len(question.options):
        raise ValidationError("选项不在范围内", details={"options": len(question.options)})
    result = grade_structured(question, selected_index)
    if result.get("correct") is False and db is not None:
        # Definite quiz misses flow into the review bank with source, source_title
        # and concept so they can be revisited later. Uncertain/unguessable
        # questions (correct is None) are kept in the answer record only.
        try:
            with db.transaction() as conn:
                item_key = f"quiz:{question.key}"
                concept = clean_concept_name(question.title) or clean_concept_name(
                    str(result.get("answer_text") or "")
                )
                bank.upsert_quiz_item(
                    conn,
                    item_key=item_key,
                    question=question.prompt,
                    answer=str(result.get("answer_text") or ""),
                    concept=concept,
                    source_ref=run_id,
                    source_title=str(note.get("title") or ""),
                    now_text=now_iso(),
                )
                bank.record_answer(
                    conn,
                    item_key=item_key,
                    result="forgot",
                    correct=False,
                    source="quiz",
                    detail={
                        "question_key": question.key,
                        "selected_index": selected_index,
                        "answer_index": result.get("answer_index"),
                    },
                    now_text=now_iso(),
                )
        except Exception:
            # Banking must never break the quiz grading response.
            pass
    return {
        "correct": result.get("correct"),
        "verdict": str(result.get("verdict") or "uncertain"),
        "answer_index": result.get("answer_index"),
        "answer_text": str(result.get("answer_text") or ""),
        "explanation": str(result.get("explanation") or ""),
        "source_anchor": str(result.get("source_anchor") or ""),
        "source_href": href,
    }