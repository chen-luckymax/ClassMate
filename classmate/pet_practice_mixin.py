"""Practice-page state, draft retention and grading submission for the ask card.

Split out of ``pet_card`` so the card widget class stays under the code-audit
line budget. The mixin only touches ``self`` attributes and widgets the card
builds in ``_build_practice_page``; it holds no widget itself.
"""

from __future__ import annotations

import threading

from PySide6.QtCore import QRect, Qt

from .exercises import question_for_display
from .pet_card_input import elide_text
from .pet_practice_editor import CodeZoomDialog
from .pet_practice_state import (
    fit_practice_result,
    stage_text,
    sync_result_toggle,
)
from .practice_bank import (
    describe_result,
    load_run_exercises,
    result_body,
    submit_exercise,
)
from .pet_review import (
    concept_for_exercise,
    load_review_queue,
    prioritize_exercises,
    record_review_pass,
)


class PracticePageMixin:
    """Practice tab behaviour: exercise loading, drafts, submit and grading."""

    def _is_text_exercise(self, exercise) -> bool:
        return str(getattr(exercise, "language", "go") or "go") == "text"

    def refresh_practice(self, *, force: bool = False) -> None:
        run = self.controller.run
        run_id = str(run.get("run_id") or "") if run else ""
        stamp = self._note_stamp(run)
        if not force and run_id == self._practice_run_id and stamp == self._practice_note_stamp:
            return
        self._practice_token += 1
        self._practice_busy = False
        self._practice_run_id = run_id
        self._practice_note_stamp = stamp
        self._practice_index = 0
        self._practice_entries.clear()
        self._practice_result_expanded = True
        exercises: list = []
        if run:
            try:
                exercises = list(load_run_exercises(str(run.get("work_dir") or "")))
            except Exception:
                exercises = []
        try:
            queue = load_review_queue(self.controller.settings)
        except Exception:
            queue = []
        exercises, wrong_keys = prioritize_exercises(exercises, queue)
        self._practice_wrong_keys = wrong_keys
        self._practice_exercises = exercises
        self._sync_practice_count()
        self._sync_practice_title()
        self._show_practice_exercise()

    def _sync_practice_count(self) -> None:
        total = len(self._practice_exercises)
        if total:
            self.practice_count.setText(f"第 {self._practice_index + 1} / {total} 题")
        else:
            self.practice_count.setText("")

    def _sync_practice_title(self) -> None:
        exercise = self._current_practice()
        if exercise is None:
            self.practice_title.setText("")
            self.practice_title.setToolTip("")
            return
        label = str(getattr(exercise, "label", "") or "")
        if getattr(exercise, "key", "") in self._practice_wrong_keys:
            label = "🔁 错题 · " + label
        self.practice_title.setText(elide_text(label, 260, self.practice_title))
        self.practice_title.setToolTip(label)

    def _show_practice_exercise(self) -> None:
        exercise = self._current_practice()
        entry = (
            self._practice_entries.entry_for(exercise, self._practice_index)
            if exercise is not None
            else None
        )
        if not self.controller.run:
            self.practice_statement.setPlainText("还没有接上课程。先点右上角「打开网页」导入或生成一节课，再回来做练习。")
            self._fit_practice_statement()
            self.practice_code.setPlainText("")
            self.practice_result.setPlainText("小页只批改当前课程笔记里的练习题。")
            self._practice_result_expanded = True
            self._sync_result_toggle()
            self._fit_practice_result()
            self.set_status("还没有接上课程，先打开网页选一节课。")
            self._sync_practice_count()
            self._sync_practice_title()
            self._update_practice_controls()
            return
        if exercise is None:
            self.practice_statement.setPlainText(
                "这节课的笔记里还没有可提交的练习题。\n"
                "可以先去网页里听完/重新生成练习，或者切回「问课伴」让小页讲讲这一段。"
            )
            self._fit_practice_statement()
            self.practice_code.setPlainText("")
            self.practice_result.setPlainText("有题时这里会显示批改结果和下一步怎么改。")
            self._practice_result_expanded = True
            self._sync_result_toggle()
            self._fit_practice_result()
            self.set_status("这节课还没有可提交的练习题。")
            self._sync_practice_count()
            self._sync_practice_title()
            self._update_practice_controls()
            return
        is_text = self._is_text_exercise(exercise)
        self.practice_code_label.setText("你的答案（可直接修改）" if is_text else "你的代码（可直接修改）")
        self.practice_reset_btn.setText("清空作答" if is_text else "重置代码")
        self.practice_zoom_btn.setText("放大写答案" if is_text else "放大写代码")
        self.practice_code.setPlaceholderText("在这里写下你的答案…" if is_text else "")
        statement = question_for_display(exercise.question) or exercise.label
        self.practice_statement.setPlainText(statement.replace("`", ""))
        self._fit_practice_statement()
        self.practice_code.setPlainText(
            entry.draft_code if entry.draft_code is not None else exercise.code
        )
        is_wrong = getattr(exercise, "key", "") in self._practice_wrong_keys
        if entry.result is not None:
            headline, color = describe_result(entry.result)
            self.practice_result.setPlainText(entry.result_body or result_body(entry.result))
            self.set_status(headline, color)
        elif is_wrong:
            self.practice_result.setPlainText("🔁 这是错题复习：上次没通过。再做对一次，就能从错题本里划掉并记进已掌握概念。")
            action = "写完后点「提交批改」" if is_text else "改完点「提交批改」"
            self.set_status(f"🔁 错题复习：{exercise.label}。{action}。")
        elif is_text:
            self.practice_result.setPlainText("写完答案点「提交批改」：小页会对照题目和参考答案批改，不靠猜。")
            self.set_status(f"已加载：{exercise.label}。写完后点「提交批改」。")
        else:
            self.practice_result.setPlainText("改完代码点「提交批改」：本机沙箱真实运行并对照题面批改，不靠猜。")
            self.set_status(f"已加载：{exercise.label}。改完代码点「提交批改」。")
        self._practice_result_expanded = True
        self._sync_result_toggle()
        self._fit_practice_result()
        self._sync_practice_count()
        self._sync_practice_title()
        self._update_practice_controls()

    def _fit_practice_statement(self) -> None:
        text = self.practice_statement.toPlainText()
        # Leave room for card/page margins and the editor's internal document
        # margin so wrapping matches what QPlainTextEdit actually lays out.
        width = max(260, self.width() - 84)
        rect = self.practice_statement.fontMetrics().boundingRect(
            QRect(0, 0, width, 3000), Qt.TextWordWrap, text
        )
        # Extra slack for QPlainTextEdit frame/viewport insets and real Windows
        # font line spacing, so the full stem never needs an internal scroll.
        self.practice_statement.setFixedHeight(max(56, rect.height() + 34))

    def _fit_practice_result(self) -> None:
        fit_practice_result(
            self.practice_result,
            expanded=self._practice_result_expanded,
            text_width=self.width() - 64,
        )

    def _sync_result_toggle(self) -> None:
        natural = int(self.practice_result.document().size().height())
        sync_result_toggle(
            self.practice_result_toggle,
            natural_height=natural,
            expanded=self._practice_result_expanded,
        )

    def _toggle_practice_result(self) -> None:
        self._practice_result_expanded = not self._practice_result_expanded
        self._sync_result_toggle()
        self._fit_practice_result()

    def _save_current_draft(self) -> None:
        exercise = self._current_practice()
        if exercise is not None:
            self._practice_entries.save_draft(
                exercise, self._practice_index, self.practice_code.toPlainText()
            )

    def _current_practice(self):
        if 0 <= self._practice_index < len(self._practice_exercises):
            return self._practice_exercises[self._practice_index]
        return None

    def _update_practice_controls(self) -> None:
        has = self._current_practice() is not None
        busy = self._practice_busy
        total = len(self._practice_exercises)
        self.practice_code.setEnabled(has and not busy)
        self.practice_reset_btn.setEnabled(has and not busy)
        self.practice_prev_btn.setEnabled(has and not busy and self._practice_index > 0)
        self.practice_next_btn.setEnabled(has and not busy and self._practice_index < total - 1)
        self.practice_submit_btn.setEnabled(has and not busy)
        is_text = self._is_text_exercise(self._current_practice()) if has else False
        if busy:
            self.practice_submit_btn.setText("批改中…" if is_text else "运行并批改…")
        else:
            self.practice_submit_btn.setText("提交批改")

    def _open_code_zoom(self) -> None:
        """Open the large editor; sync any edit back to the card draft."""
        is_text = self._is_text_exercise(self._current_practice())
        dialog = CodeZoomDialog(
            self.practice_code.toPlainText(),
            self,
            title="放大写答案" if is_text else "放大写代码",
            wrap=is_text,
        )
        dialog.exec()
        self.practice_code.setPlainText(dialog.code())
        self._save_current_draft()

    def _reset_practice_code(self) -> None:
        exercise = self._current_practice()
        if exercise is None or self._practice_busy:
            return
        is_text = self._is_text_exercise(exercise)
        self.practice_code.setPlainText(exercise.code)
        self._save_current_draft()
        self.set_status("已清空作答。" if is_text else "已恢复为初始代码。")

    def _next_practice(self) -> None:
        if self._practice_busy or self._practice_index >= len(self._practice_exercises) - 1:
            return
        self._save_current_draft()
        self._practice_index += 1
        self._show_practice_exercise()

    def _prev_practice(self) -> None:
        if self._practice_busy or self._practice_index <= 0:
            return
        self._save_current_draft()
        self._practice_index -= 1
        self._show_practice_exercise()

    def _submit_practice(self) -> None:
        if self._practice_busy:
            return
        exercise = self._current_practice()
        run = self.controller.run
        if exercise is None or not run:
            self.set_status("这节课还没有可提交的练习题。")
            return
        code = self.practice_code.toPlainText()
        is_text = self._is_text_exercise(exercise)
        if not code.strip():
            self.set_status("答案还是空的，先写点东西再提交。" if is_text else "代码是空的，先写点东西再提交。")
            return
        self._save_current_draft()
        token = self._practice_token + 1
        self._practice_token = token
        self._practice_busy = True
        self._update_practice_controls()
        running_text = stage_text("running", is_text=is_text)
        self.set_status(running_text)
        self.practice_result.setPlainText(running_text)
        self._practice_result_expanded = True
        self._sync_result_toggle()
        self._fit_practice_result()
        settings = self.controller.settings
        run_id = str(run.get("run_id") or "")

        def worker() -> None:
            def report_stage(stage: str) -> None:
                self._practiceStageArrived.emit(token, stage)

            try:
                result = submit_exercise(
                    settings,
                    run_id=run_id,
                    exercise=exercise,
                    code=code,
                    progress=report_stage,
                )
            except Exception as exc:  # a crash in grading must not kill the card
                result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            passed = False
            if isinstance(result, dict) and result.get("ok"):
                result = dict(result)
                verdict = str(result.get("verdict") or "")
                result["review_verdict"] = verdict
                result["exercise_key"] = getattr(exercise, "key", "")
                passed = verdict == "correct" or result.get("correct") is True
            self._practiceArrived.emit(token, result)
            if passed:
                # Writing the concept back may touch the optional profile service;
                # keep it off the result path so the card updates immediately.
                threading.Thread(
                    target=record_review_pass,
                    args=(settings, getattr(exercise, "key", ""), concept_for_exercise(exercise)),
                    name="classmate-pet-review",
                    daemon=True,
                ).start()

        threading.Thread(target=worker, name="classmate-pet-practice", daemon=True).start()

    def _on_practice_result(self, token: int, result: dict) -> None:
        if token != self._practice_token:
            return
        self._practice_busy = False
        self._update_practice_controls()
        headline, color = describe_result(result)
        exercise = self._current_practice()
        key = getattr(exercise, "key", "") if exercise is not None else ""
        verdict = str(result.get("review_verdict") or result.get("verdict") or "") if isinstance(result, dict) else ""
        if key and verdict == "correct":
            if key in self._practice_wrong_keys:
                self._practice_wrong_keys.discard(key)
                headline = f"{headline} · 已从错题本移除，记进已掌握概念"
        elif key and verdict == "incorrect":
            self._practice_wrong_keys.add(key)
        self._sync_practice_title()
        self.set_status(headline, color)
        try:
            body = result_body(result)
        except Exception as exc:
            body = f"{headline}\n（整理结果时出错：{type(exc).__name__}: {exc}）"
        self.practice_result.setPlainText(body)
        if exercise is not None:
            self._practice_entries.save_result(exercise, self._practice_index, result, body)
        self._sync_result_toggle()
        self._fit_practice_result()
        self.practiceFinished.emit(result)

    def _on_practice_stage(self, token: int, stage: str) -> None:
        """Worker stage update; ignore stale tokens from an earlier submission."""
        if token != self._practice_token:
            return
        is_text = self._is_text_exercise(self._current_practice())
        text = stage_text(stage, is_text=is_text)
        self.set_status(text)
        self.practice_result.setPlainText(text)
        self._sync_result_toggle()
        self._fit_practice_result()
