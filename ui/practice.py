"""Answering exercises: the editor shown inside the note block that contains one.

Submission goes through ``TaskService`` — the same path the HTTP API uses — so
nothing here duplicates grading logic. There is no second copy of the exercise
under the note or behind a separate tab: the question text and its editor live
in the same block.
"""

from __future__ import annotations

from typing import Any

import streamlit as st

from classmate.exercises import ExerciseStarter, question_for_display
from classmate.practice_text import history_label, result_view, statement_guide

from .context import service


def _render_grade_result(result: dict[str, Any]) -> None:
    view = result_view(result)
    tone = view["tone"]
    if tone == "success":
        st.success(str(view["title"]))
    elif tone == "error":
        st.error(str(view["title"]))
    else:
        st.warning(str(view["title"]))
    if view["detail"]:
        st.code(str(view["detail"]), language="text")
        return
    for block in view["blocks"]:
        st.markdown(f"**{block['label']}**")
        if block["kind"] in {"output", "error"}:
            st.code(block["text"], language="text")
        elif block["kind"] == "hint":
            st.info(block["text"])
        else:
            st.markdown(block["text"])
    for note in view["notes"]:
        st.caption(note)


def _render_statement(statement: str) -> None:
    """Show the statement as three steps: what to do, what you'll see, why."""
    guide = statement_guide(statement)
    if not (guide["goal"] or guide["expect"] or guide["why"]):
        st.markdown(statement)
        return
    if guide["other"]:
        st.markdown(guide["other"])
    steps = (
        ("① 你要做的事", guide["goal"]),
        ("② 改完应该看到", guide["expect"]),
        ("③ 为什么这样改", guide["why"]),
    )
    for heading, body in steps:
        if body:
            st.markdown(f"{heading}：{body}")


def _render_history(rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    st.markdown("**最近提交**")
    for row in rows[:6]:
        st.caption(history_label(row))


def _render_editor(run_id: str, exercises: list[ExerciseStarter], scope: str, show_statement: bool = True) -> None:
    exercise = exercises[0]
    if len(exercises) > 1:
        chosen = st.selectbox(
            "选择练习",
            options=list(range(len(exercises))),
            format_func=lambda i: exercises[i].label,
            key=f"practice_pick_{scope}_{run_id}",
        )
        exercise = exercises[chosen]
    statement = question_for_display(exercise.question)
    if statement and show_statement:
        _render_statement(statement)

    code_key = f"practice_code_{scope}_{run_id}_{exercise.key}"
    if code_key not in st.session_state:
        st.session_state[code_key] = exercise.code
    st.text_area("你的代码（可直接修改）", key=code_key, height=280)

    if st.button("提交批改", type="primary", key=f"practice_submit_{scope}_{run_id}_{exercise.key}"):
        with st.spinner("正在运行你的代码并批改…"):
            try:
                result = service().submit_exercise(
                    {
                        "code": st.session_state[code_key],
                        "question": exercise.question,
                        "language": exercise.language,
                        "run_id": run_id,
                    }
                )
            except Exception as exc:  # surface ServiceError/unexpected without killing the page
                result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        st.session_state[f"practice_result_{scope}_{run_id}_{exercise.key}"] = result

    result = st.session_state.get(f"practice_result_{scope}_{run_id}_{exercise.key}")
    if result:
        _render_grade_result(result)
    _render_history(service().exercise_history(exercise.key))


def render_inline(run_id: str, exercises: list[ExerciseStarter], scope: str) -> None:
    """Render the editor right inside the note block that holds the exercise.

    ``scope`` names the block, so state keys stay unique if a note has several
    exercises. The question text is already in the block above, so the editor
    starts with the starter code and a clear submit button.
    """
    if not exercises:
        return
    st.markdown('<div class="practice-head">动手做一下</div>', unsafe_allow_html=True)
    st.caption("照着上面的要求改代码，改完点「提交批改」：会真实运行，先看输出或报错，再用大白话告诉你哪里不对、怎么改。")
    _render_editor(run_id, exercises, scope=scope, show_statement=False)
