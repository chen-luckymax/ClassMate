"""Answering exercises: the card under a note and the cross-course practice page.

Both use the same editor, so a learner who learned the card already knows the
page. Submission goes through ``TaskService`` — the same path the HTTP API
uses — so nothing here duplicates grading logic.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import streamlit as st

from classmate.archive import Archive
from classmate.exercises import ExerciseStarter, extract_exercises, question_for_display
from classmate.practice_text import history_label, result_view, statement_guide

from .context import list_runs, service, settings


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


def render_card(run_id: str, note_path: Path) -> None:
    """The answer card right under a note. Never hidden behind a collapsed panel:
    a learner who cannot find the button simply does not practise."""
    try:
        markdown = note_path.read_text(encoding="utf-8")
    except OSError:
        return
    exercises = extract_exercises(markdown)
    if not exercises:
        return
    with st.container(border=True, key="practice-card"):
        st.markdown("#### 动手练习")
        st.caption(f"这一节有 {len(exercises)} 段可提交代码 · 在本机沙箱真实运行，并对照题面批改。")
        st.caption("先看懂题面的 ① ② ③ 再改代码；提交后会先给你看运行输出和报错，再解释哪里不对、怎么改。")
        _render_editor(run_id, exercises, scope="note")


@st.cache_data(ttl=10, show_spinner=False)
def _collect(items: tuple[tuple[str, str, str, float], ...]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for run_id, title, path, _mtime in items:
        try:
            markdown = Path(path).read_text(encoding="utf-8")
        except OSError:
            continue
        for exercise in extract_exercises(markdown):
            found.append({"run_id": run_id, "run_title": title, "exercise": exercise})
    return found


def _all_exercises() -> list[dict[str, Any]]:
    items: list[tuple[str, str, str, float]] = []
    for run in list_runs():
        note = Path(str(run.get("work_dir", ""))) / "note.md"
        try:
            mtime = note.stat().st_mtime
        except OSError:
            continue
        items.append((run["run_id"], str(run.get("title") or run["run_id"]), str(note), mtime))
    return _collect(tuple(items))


def render_page() -> None:
    st.markdown("### 练习")
    st.caption("跨课选题。代码在本机沙箱真实运行，对照题面批改；稳定的报错会归并进错题本。")
    entries = _all_exercises()
    if not entries:
        st.info("还没有可提交的练习。生成一节带「试一试 / 练习」的笔记后，题目会出现在这里。")
        return

    chosen = st.selectbox(
        "选择题目",
        options=list(range(len(entries))),
        format_func=lambda i: f"{entries[i]['run_title'][:28]} · {entries[i]['exercise'].label}",
        key="practice_page_pick",
    )
    entry = entries[chosen]
    with st.container(border=True, key="practice-page"):
        st.caption(f"来自：{entry['run_title']}")
        _render_editor(entry["run_id"], [entry["exercise"]], scope="page")

    with Archive(settings()) as archive:
        if not archive.available():
            return
        digest = archive.style_digest()
        if digest["pitfalls_top"]:
            with st.expander("错题本 · 反复出现的报错", expanded=False):
                for pit in digest["pitfalls_top"]:
                    st.caption(f"{pit['error']} · 出现 {pit['hit_count']} 次")
        recent = archive.recent_submissions(limit=10)
        if recent:
            with st.expander("全部最近提交", expanded=False):
                for row in recent:
                    st.caption(f"{history_label(row)} · {str(row.get('question') or '')[:40]}")
