"""Compact grounded quiz page for the desktop ask card.

Presents non-code multiple-choice questions extracted from the current note.
No Qt-free logic lives here; extraction and grading are in ``structured_quiz``.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QSizePolicy,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from .structured_quiz import StructuredQuestion, build_note_questions, grade_structured, quiz_result_html


class QuizPage(QWidget):
    quizFinished = Signal(dict)

    def __init__(self, controller) -> None:
        super().__init__()
        self.controller = controller
        self.setObjectName("page")
        self._run_id: str | None = None
        self._note_stamp: float | None = None
        self._questions: list[StructuredQuestion] = []
        self._index = 0
        self._build()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        top = QHBoxLayout()
        top.setSpacing(6)
        self.pick = QComboBox()
        self.pick.setObjectName("practicePick")
        self.pick.setCursor(Qt.PointingHandCursor)
        self.pick.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.pick.currentIndexChanged.connect(self._on_pick)
        top.addWidget(self.pick, 1)
        self.count = QLabel("")
        self.count.setObjectName("practiceMeta")
        top.addWidget(self.count)
        layout.addLayout(top)

        self.statement = QPlainTextEdit()
        self.statement.setObjectName("practiceBox")
        self.statement.setReadOnly(True)
        self.statement.setFixedHeight(64)
        self.statement.setTabChangesFocus(True)
        layout.addWidget(self.statement)

        self.option_group = QButtonGroup(self)
        self.option_group.setExclusive(True)
        self.option_btns: list[QRadioButton] = []
        for i in range(4):
            radio = QRadioButton("")
            radio.setObjectName("quizOption")
            radio.setFixedHeight(18)
            radio.setCursor(Qt.PointingHandCursor)
            self.option_group.addButton(radio, i)
            layout.addWidget(radio)
            self.option_btns.append(radio)

        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        self.submit_btn = QPushButton("提交答案")
        self.submit_btn.setObjectName("primary")
        self.submit_btn.setCursor(Qt.PointingHandCursor)
        self.submit_btn.clicked.connect(self._submit)
        buttons.addWidget(self.submit_btn)
        self.next_btn = QPushButton("换一题")
        self.next_btn.setObjectName("chip")
        self.next_btn.setCursor(Qt.PointingHandCursor)
        self.next_btn.clicked.connect(self._next)
        buttons.addWidget(self.next_btn)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.result = QTextBrowser()
        self.result.setObjectName("practiceResult")
        self.result.setOpenLinks(False)
        self.result.setOpenExternalLinks(False)
        self.result.setFrameShape(QFrame.NoFrame)
        self.result.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.result.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.result.document().setDefaultStyleSheet("p { margin: 0 0 4px 0; }")
        layout.addWidget(self.result, 1)

    # -- loading ---------------------------------------------------------

    def _stamp(self) -> float | None:
        run = getattr(self.controller, "run", None)
        if not run:
            return None
        try:
            return (Path(str(run.get("work_dir") or "")) / "note.md").stat().st_mtime
        except OSError:
            return None

    def refresh_quiz(self, *, force: bool = False) -> None:
        run = getattr(self.controller, "run", None)
        run_id = str(run.get("run_id") or "") if run else ""
        stamp = self._stamp()
        if not force and run_id == self._run_id and stamp == self._note_stamp:
            return
        self._run_id = run_id
        self._note_stamp = stamp
        self._index = 0
        questions: list[StructuredQuestion] = []
        if run:
            try:
                markdown = (Path(str(run.get("work_dir") or "")) / "note.md").read_text(encoding="utf-8")
                questions = build_note_questions(markdown, limit=6)
            except Exception:
                questions = []
        self._questions = questions
        self.pick.blockSignals(True)
        self.pick.clear()
        for i, question in enumerate(questions):
            self.pick.addItem(f"{i + 1}. {question.label}")
        self.pick.setCurrentIndex(0 if questions else -1)
        self.pick.blockSignals(False)
        self.count.setText(f"{len(questions)} 道小测" if questions else "")
        self._show_current()

    def _current(self) -> StructuredQuestion | None:
        if 0 <= self._index < len(self._questions):
            return self._questions[self._index]
        return None

    def _clear_selection(self) -> None:
        self.option_group.setExclusive(False)
        for radio in self.option_btns:
            radio.setChecked(False)
        self.option_group.setExclusive(True)

    def _show_current(self) -> None:
        question = self._current()
        self.statement.setFixedHeight(64)
        self._clear_selection()
        if not getattr(self.controller, "run", None):
            self.statement.setPlainText("还没有接上课程。先打开网页选一节课，再回来做知识小测。")
            self.result.setPlainText("小页只根据当前课程的笔记出题，不凭空编。")
            for radio in self.option_btns:
                radio.hide()
            self._update_controls()
            return
        if question is None:
            self.statement.setPlainText(
                "这节课的笔记里暂时没有足够明确的知识点可以出选择题。\n"
                "可以先做「做一题」里的代码练习，或切回「问课伴」问小页。"
            )
            self.result.setPlainText("笔记里信息不够时，小页不会硬出题或瞎判。")
            for radio in self.option_btns:
                radio.hide()
            self._update_controls()
            return
        self.statement.setPlainText(question.prompt.replace("`", ""))
        confirmed = question.certainty == "confirmed"
        for i, radio in enumerate(self.option_btns):
            if confirmed and i < len(question.options):
                radio.setText(f"{chr(ord('A') + i)}. {question.options[i]}")
                radio.show()
            else:
                radio.setText("")
                radio.hide()
        if confirmed:
            self.result.setPlainText("选一个选项，再点「提交答案」。答完会给出正确答案、解析和笔记出处。")
        else:
            self.result.setPlainText(question.reason or "这题笔记里信息不足，小页不瞎判。")
        self._update_controls()

    def _update_controls(self) -> None:
        question = self._current()
        has = question is not None
        confirmed = has and question.certainty == "confirmed"
        self.pick.setEnabled(has and len(self._questions) > 1)
        self.submit_btn.setEnabled(confirmed)
        self.next_btn.setEnabled(has and len(self._questions) > 1)

    def _on_pick(self, index: int) -> None:
        if 0 <= index < len(self._questions) and index != self._index:
            self._index = index
            self._show_current()

    def _next(self) -> None:
        if len(self._questions) < 2:
            return
        self._index = (self._index + 1) % len(self._questions)
        self.pick.blockSignals(True)
        self.pick.setCurrentIndex(self._index)
        self.pick.blockSignals(False)
        self._show_current()

    def _submit(self) -> None:
        question = self._current()
        if question is None or question.certainty != "confirmed":
            return
        selected = next(
            (i for i, radio in enumerate(self.option_btns) if radio.isChecked() and not radio.isHidden()),
            None,
        )
        result = grade_structured(question, selected)
        self.result.setHtml(quiz_result_html(question, result))
        # Once answered, give the explanation/source area more room; the stem
        # was already read and stays scrollable.
        self.statement.setFixedHeight(46)
        if result.get("verdict") in {"correct", "incorrect"} and result.get("answer_index") is not None:
            answer_index = int(result["answer_index"])
            for i, radio in enumerate(self.option_btns):
                if radio.isHidden() or i >= len(question.options):
                    continue
                prefix = "✓ " if i == answer_index else ("✗ " if i == selected else "")
                radio.setText(f"{prefix}{chr(ord('A') + i)}. {question.options[i]}")
        self.quizFinished.emit(result)