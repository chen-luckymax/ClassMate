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

from .context import list_runs, service, settings

_VERDICT_LABEL = {
    "correct": "判定：正确",
    "incorrect": "判定：还不对",
    "blocked": "代码没有进入运行（沙箱拦截或环境缺工具链）",
    "uncertain": "暂时无法自动判定对错",
}


def _render_grade_result(result: dict[str, Any]) -> None:
    if not result.get("ok", True):
        st.error(str(result.get("error") or "提交失败"))
        return
    verdict = str(result.get("verdict") or "uncertain")
    correct = result.get("correct")
    if correct is True:
        st.success(_VERDICT_LABEL["correct"])
    elif correct is False:
        st.error(_VERDICT_LABEL.get(verdict, "判定：还不对"))
    else:
        st.warning(_VERDICT_LABEL.get(verdict, _VERDICT_LABEL["uncertain"]))

    feedback = str(result.get("feedback") or "").strip()
    if feedback:
        st.markdown(feedback)
    stdout = str(result.get("stdout") or "").strip()
    stderr = str(result.get("stderr") or "").strip()
    if stdout:
        st.caption("标准输出")
        st.code(stdout[:4000], language="text")
    if stderr and correct is not True:
        st.caption("错误输出")
        st.code(stderr[:4000], language="text")
    if result.get("pitfall_recorded"):
        st.caption("已把这次的稳定报错记入错题本，后续生成会参考。")
    warnings = result.get("warnings") or []
    if warnings:
        st.caption("部分环节降级：" + "、".join(str(w) for w in warnings))


def _render_history(rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    st.markdown("**最近提交**")
    for row in rows[:6]:
        verdict = row.get("verdict") or ("passed" if row.get("passed") else "submitted")
        stamp = str(row.get("created_at") or "")
        kind = str(row.get("error_kind") or "")
        st.caption(f"{stamp} · {verdict}" + (f" · {kind}" if kind else ""))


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
        st.markdown(statement)

    code_key = f"practice_code_{scope}_{run_id}_{exercise.key}"
    if code_key not in st.session_state:
        st.session_state[code_key] = exercise.code
    st.text_area("你的代码（可直接修改）", key=code_key, height=280)

    if st.button("提交批改", type="primary", key=f"practice_submit_{scope}_{run_id}_{exercise.key}"):
        with st.spinner("运行并批改中…"):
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
        # The statement is already on screen in the note's 练习 section; repeating
        # it here would be the duplication this card exists to avoid.
        st.caption("题面和提示就在上面的「练习」一节；代码已经填好，改完点「提交批改」。")
        _render_editor(run_id, exercises, scope="note", show_statement=False)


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
        st.caption(f"来自：{entry['run_title']}（{entry['run_id']}）")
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
                    verdict = row.get("verdict") or ("passed" if row.get("passed") else "submitted")
                    st.caption(f"{row.get('created_at', '')} · {verdict} · {str(row.get('question') or '')[:40]}")
