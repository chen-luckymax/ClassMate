"""Compact grounded quiz page for the desktop ask card.

Presents non-code multiple-choice questions extracted from the current note.
No Qt-free logic lives here; extraction and grading are in ``structured_quiz``.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRect, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QButtonGroup,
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

from .pet_quiz_state import QuizAnswer, QuizState
from .structured_quiz import (
    StructuredQuestion,
    build_note_questions,
    grade_structured,
    quiz_result_html,
)

_INDICATOR_WIDTH = 28
_OPTION_PADDING_V = 8
_STATEMENT_MIN = 44
_STATEMENT_COLLAPSED_MAX = 160
_STATEMENT_EXPANDED_MAX = 300
_RESULT_MIN = 30
_RESULT_MAX = 120


class _QuizProgress(QWidget):
    """Segmented progress strip: correct green, wrong red, current outlined, unanswered pale.

    Clicking any segment emits ``questionActivated(index)`` so learners can jump
    straight back to a wrong question. The hit target spans the full 18px height
    (the visible bar is 10px), which keeps the control comfortable to click.
    """

    questionActivated = Signal(int)

    CORRECT = "#2E7D5B"
    WRONG = "#C0392B"
    CURRENT = "#CE5B35"
    UNANSWERED = "#E4D4C1"
    _BAR_TOP = 4.0
    _BAR_HEIGHT = 10.0
    _GAP = 6.0

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._count = 0
        self._index = -1
        self._answered: set[int] = set()
        self._verdicts: dict[int, str] = {}
        self.setFixedHeight(18)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)
        self.setMouseTracking(True)
        self.setToolTip("绿色=答对 · 红色=答错 · 橙色=当前题 · 浅色=未答。点击色块可跳到对应题。")

    def set_state(
        self,
        count: int,
        index: int,
        answered: set[int],
        verdicts: dict[int, str] | None = None,
    ) -> None:
        self._count = max(0, int(count))
        self._index = int(index)
        self._answered = set(answered)
        self._verdicts = dict(verdicts or {})
        self.setVisible(self._count > 1)
        self.update()

    def segment_rects(self) -> list[QRectF]:
        if self._count <= 0:
            return []
        width = float(max(1, self.width()))
        seg_w = max(6.0, (width - self._GAP * (self._count - 1)) / self._count)
        return [
            QRectF(i * (seg_w + self._GAP), self._BAR_TOP, seg_w, self._BAR_HEIGHT)
            for i in range(self._count)
        ]

    def segment_index_at(self, point: QPointF | float) -> int:
        """Return the segment under ``point`` (x or QPointF), or -1."""
        x = float(point.x()) if isinstance(point, QPointF) else float(point)
        for i, rect in enumerate(self.segment_rects()):
            if rect.left() - self._GAP / 2 <= x <= rect.right() + self._GAP / 2:
                return i
        return -1

    def _color_for(self, index: int) -> QColor:
        verdict = self._verdicts.get(index, "")
        if verdict == "incorrect":
            return QColor(self.WRONG)
        if verdict == "correct":
            return QColor(self.CORRECT)
        if index in self._answered:
            return QColor("#256E68")
        if index == self._index:
            return QColor(self.CURRENT)
        return QColor(self.UNANSWERED)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if self._count <= 0:
            painter.end()
            return
        for i, seg in enumerate(self.segment_rects()):
            painter.setPen(Qt.NoPen)
            painter.setBrush(self._color_for(i))
            painter.drawRoundedRect(seg, 4, 4)
            if i == self._index:
                ring = seg.adjusted(-1.5, -1.5, 1.5, 1.5)
                pen = painter.pen()
                pen.setColor(QColor("#3B2E26"))
                pen.setWidthF(1.6)
                painter.setPen(pen)
                painter.setBrush(Qt.NoBrush)
                painter.drawRoundedRect(ring, 5, 5)
        painter.end()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            index = self.segment_index_at(event.position())
            if index >= 0:
                self.questionActivated.emit(index)
                event.accept()
                return
        super().mousePressEvent(event)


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
        self._state = QuizState()
        self._drafts: dict[int, int | None] = {}
        self._statement_expanded = False
        self._auto_timer = QTimer(self)
        self._auto_timer.setSingleShot(True)
        self._auto_timer.timeout.connect(self._auto_advance_next)
        self._auto_from: int | None = None
        self._build()

    # -- layout ---------------------------------------------------------

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.count = QLabel("")
        self.count.setObjectName("practiceMeta")
        top.addWidget(self.count)
        self.progress = _QuizProgress()
        self.progress.questionActivated.connect(self._jump_to)
        top.addWidget(self.progress, 1)
        self.prev_btn = QPushButton("上一题")
        self.prev_btn.setObjectName("chip")
        self.prev_btn.setCursor(Qt.PointingHandCursor)
        self.prev_btn.setFixedHeight(30)
        self.prev_btn.clicked.connect(self._prev)
        top.addWidget(self.prev_btn)
        self.next_btn = QPushButton("下一题")
        self.next_btn.setObjectName("chip")
        self.next_btn.setCursor(Qt.PointingHandCursor)
        self.next_btn.setFixedHeight(30)
        self.next_btn.clicked.connect(self._next)
        top.addWidget(self.next_btn)
        layout.addLayout(top)

        self.subtitle = QLabel("")
        self.subtitle.setObjectName("practiceTitle")
        # Fallback until pet_card ships a dedicated practiceTitle style.
        self.subtitle.setStyleSheet("color:#8A7A6A; font-size:12px;")
        self.subtitle.setWordWrap(False)
        self.subtitle.setFixedHeight(18)
        self.subtitle.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._subtitle_full = ""
        layout.addWidget(self.subtitle)

        self.expand_btn = QPushButton("展开题干")
        self.expand_btn.setObjectName("chip")
        self.expand_btn.setCursor(Qt.PointingHandCursor)
        self.expand_btn.setFixedHeight(26)
        self.expand_btn.clicked.connect(self._toggle_statement)
        expand_row = QHBoxLayout()
        expand_row.setSpacing(6)
        expand_row.addStretch(1)
        expand_row.addWidget(self.expand_btn)
        layout.addLayout(expand_row)

        self.statement = QPlainTextEdit()
        self.statement.setObjectName("practiceBox")
        self.statement.setReadOnly(True)
        self.statement.setTabChangesFocus(True)
        self.statement.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.statement.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.statement.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        layout.addWidget(self.statement)

        self.option_group = QButtonGroup(self)
        self.option_group.setExclusive(True)
        self.option_btns: list[QRadioButton] = []
        for i in range(4):
            radio = QRadioButton("")
            radio.setObjectName("quizOption")
            radio.setCursor(Qt.PointingHandCursor)
            radio.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            self.option_group.addButton(radio, i)
            layout.addWidget(radio)
            self.option_btns.append(radio)

        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        self.submit_btn = QPushButton("提交答案")
        self.submit_btn.setObjectName("primary")
        self.submit_btn.setCursor(Qt.PointingHandCursor)
        self.submit_btn.setFixedHeight(30)
        self.submit_btn.clicked.connect(self._submit)
        buttons.addWidget(self.submit_btn)
        self.redo_btn = QPushButton("重做")
        self.redo_btn.setObjectName("chip")
        self.redo_btn.setCursor(Qt.PointingHandCursor)
        self.redo_btn.setFixedHeight(30)
        self.redo_btn.hide()
        self.redo_btn.clicked.connect(self._redo_current)
        buttons.addWidget(self.redo_btn)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.result = QTextBrowser()
        self.result.setObjectName("practiceResult")
        self.result.setOpenLinks(False)
        self.result.setOpenExternalLinks(False)
        self.result.setFrameShape(QFrame.NoFrame)
        self.result.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.result.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.result.document().setDefaultStyleSheet("p { margin: 0 0 4px 0; }")
        layout.addWidget(self.result)
        # Keep the question compact at the top; leftover height stays below the
        # result box instead of being absorbed by the subtitle label.
        layout.addStretch(1)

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
        self._cancel_auto_advance()
        self._index = 0
        self._state.clear()
        self._drafts.clear()
        questions: list[StructuredQuestion] = []
        if run:
            try:
                markdown = (Path(str(run.get("work_dir") or "")) / "note.md").read_text(encoding="utf-8")
                questions = build_note_questions(markdown, limit=6)
            except Exception:
                questions = []
        self._questions = questions
        self._show_current()

    def _current(self) -> StructuredQuestion | None:
        if 0 <= self._index < len(self._questions):
            return self._questions[self._index]
        return None

    def _clear_selection(self) -> None:
        # The checked radio cannot be forced off while its exclusive button
        # group still enforces mutual exclusion: detach the group and each
        # radio's own autoExclusive flag, uncheck every option, then restore
        # the original flags. Leaving a stale checked radio on an unanswered
        # question made the next question appear pre-selected.
        self.option_group.setExclusive(False)
        for radio in self.option_btns:
            was_exclusive = radio.autoExclusive()
            radio.setAutoExclusive(False)
            radio.setChecked(False)
            radio.setAutoExclusive(was_exclusive)
        self.option_group.setExclusive(True)

    # -- height helpers --------------------------------------------------

    def _available_width(self) -> int:
        return max(260, self.width() - 24)

    def _statement_natural_height(self, text: str) -> int:
        width = self._available_width() - 28
        metrics = self.statement.fontMetrics()
        rect = metrics.boundingRect(QRect(0, 0, width, 4000), Qt.TextWordWrap, text)
        # Slack for the editor frame/viewport insets and real Windows line spacing
        # (a 2-line stem needs ~42px in the viewport, not just 2*lineSpacing).
        return rect.height() + 36

    def _fit_statement_height(self, text: str) -> None:
        if not text:
            self.statement.setFixedHeight(_STATEMENT_MIN)
            self.expand_btn.hide()
            return
        natural = self._statement_natural_height(text)
        if natural <= _STATEMENT_COLLAPSED_MAX:
            self.statement.setFixedHeight(max(_STATEMENT_MIN, natural))
            self.expand_btn.hide()
            self.statement.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            return
        # Long stem: collapsed keeps the soft cap, but an explicit toggle opens
        # the full text (internal scroll as a fallback for very long stems).
        self.expand_btn.show()
        self.expand_btn.setText("收起题干" if self._statement_expanded else "展开题干")
        if self._statement_expanded:
            height = min(natural, _STATEMENT_EXPANDED_MAX)
            self.statement.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        else:
            height = _STATEMENT_COLLAPSED_MAX
            self.statement.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.statement.setFixedHeight(max(_STATEMENT_MIN, int(height)))

    def _toggle_statement(self) -> None:
        self._statement_expanded = not self._statement_expanded
        self._fit_statement_height(self.statement.toPlainText())
        self._fit_result_height()
        self._relayout()
        layout = self.layout()
        if layout is not None:
            layout.activate()

    @staticmethod
    def _tokenize(raw: str) -> list[str]:
        tokens: list[str] = []
        buffer = ""
        for ch in raw:
            if ch.isspace():
                if buffer:
                    tokens.append(buffer)
                    buffer = ""
                tokens.append(ch)
            elif ord(ch) < 128 and ch.isalnum():
                buffer += ch
            else:
                if buffer:
                    tokens.append(buffer)
                    buffer = ""
                tokens.append(ch)
        if buffer:
            tokens.append(buffer)
        return tokens

    @classmethod
    def _wrap_text(cls, text: str, avail_width: int, metrics: QFontMetrics) -> list[str]:
        if not text:
            return [""]
        lines: list[str] = []
        for raw in str(text).splitlines() or [""]:
            current = ""
            for token in cls._tokenize(raw):
                candidate = current + token if current else token
                if metrics.horizontalAdvance(candidate) <= avail_width or not current:
                    current = candidate
                else:
                    lines.append(current)
                    current = token.strip() or token
            if current:
                lines.append(current)
        return lines or [""]

    def _set_option(self, index: int, text: str) -> None:
        radio = self.option_btns[index]
        avail = max(180, self._available_width() - _INDICATOR_WIDTH - 6)
        lines = self._wrap_text(text, avail, radio.fontMetrics())
        radio.setText("\n".join(lines))
        line_spacing = radio.fontMetrics().lineSpacing()
        height = len(lines) * line_spacing + _OPTION_PADDING_V
        radio.setFixedHeight(max(30, int(height)))

    def _fit_result_height(self) -> None:
        doc = self.result.document()
        doc.setTextWidth(self._available_width() - 12)
        # Include the text browser's internal document margin so a one-line hint
        # does not show a scrollbar before the learner answers.
        height = doc.size().height() + 20
        self.result.setFixedHeight(max(_RESULT_MIN, min(_RESULT_MAX, int(height))))

    def _sync_subtitle(self) -> None:
        full = str(self._subtitle_full or "")
        if not full:
            self.subtitle.setText("")
            self.subtitle.setToolTip("")
            return
        width = max(120, self._available_width())
        self.subtitle.setText(self.subtitle.fontMetrics().elidedText(full, Qt.ElideRight, width))
        self.subtitle.setToolTip(full)

    def _set_statement(self, text: str, *, expanded: bool = False) -> None:
        self._statement_expanded = expanded
        self.statement.setPlainText(text)
        self._fit_statement_height(text)

    # -- state display ----------------------------------------------------

    def _show_current(self) -> None:
        question = self._current()
        answer = self._state.get(self._index)
        if not getattr(self.controller, "run", None):
            self._state.discard(self._index)
            self._set_statement("还没有接上课程。先打开网页选一节课，再回来做知识小测。")
            self.result.setPlainText("小页只根据当前课程的笔记出题，不凭空编。")
            self._subtitle_full = ""
            self._sync_subtitle()
            self._fit_result_height()
            for radio in self.option_btns:
                radio.hide()
            self._update_controls()
            return
        if question is None:
            self._state.discard(self._index)
            self._set_statement(
                "这节课的笔记里暂时没有足够明确的知识点可以出选择题。\n"
                "可以先做「做一题」里的代码练习，或切回「问课伴」问小页。"
            )
            self.result.setPlainText("笔记里信息不够时，小页不会硬出题或瞎判。")
            self._subtitle_full = ""
            self._sync_subtitle()
            self._fit_result_height()
            for radio in self.option_btns:
                radio.hide()
            self._update_controls()
            return
        self._subtitle_full = question.label
        self._sync_subtitle()
        self._set_statement(
            question.prompt.replace("`", ""),
            expanded=bool(answer and answer.statement_expanded),
        )
        confirmed = question.certainty == "confirmed"
        self._clear_selection()
        draft_index = self._drafts.get(self._index)
        for i, radio in enumerate(self.option_btns):
            if confirmed and i < len(question.options):
                if answer and answer.option_texts:
                    text = answer.option_texts[i]
                else:
                    text = f"{chr(ord('A') + i)}. {question.options[i]}"
                self._set_option(i, text)
                if answer and answer.answered:
                    radio.setChecked(answer.selected_index == i)
                else:
                    radio.setChecked(draft_index == i)
                radio.setEnabled(not (answer and answer.answered))
                radio.show()
            else:
                self._set_option(i, "")
                radio.hide()
        if answer and answer.answered and answer.result_html:
            self.result.setHtml(answer.result_html)
        elif confirmed:
            self.result.setPlainText("选一个选项，再点「提交答案」。答完会给出正确答案、解析和笔记出处。")
        else:
            self.result.setPlainText(question.reason or "这题笔记里信息不足，小页不瞎判。")
        self._fit_result_height()
        self._update_controls()

    def _update_controls(self) -> None:
        question = self._current()
        has = question is not None
        confirmed = has and question.certainty == "confirmed"
        count = len(self._questions)
        answer = self._state.get(self._index)
        self.submit_btn.setEnabled(confirmed and not (answer and answer.answered))
        self.redo_btn.setVisible(bool(answer and answer.answered))
        self.prev_btn.setEnabled(has and self._index > 0)
        self.next_btn.setEnabled(has and self._index < count - 1)
        if count:
            self.count.setText(f"第 {self._index + 1} 题 / 共 {count} 题")
        else:
            self.count.setText("")
        self.count.setToolTip("上方色块：绿=答对，红=答错，橙=当前，浅色=未答；点击色块可跳题。")
        self.progress.set_state(
            count,
            self._index,
            self._state.answered_indexes(),
            self._state.verdicts(),
        )

    def _persist_draft(self) -> None:
        """Remember the current (unsubmitted) pick for this question."""
        selected = next(
            (i for i, radio in enumerate(self.option_btns) if radio.isChecked() and not radio.isHidden()),
            None,
        )
        self._drafts[self._index] = selected

    def _cancel_auto_advance(self) -> None:
        self._auto_from = None
        if hasattr(self, "_auto_timer") and self._auto_timer.isActive():
            self._auto_timer.stop()

    def _jump_to(self, index: int) -> None:
        if not (0 <= index < len(self._questions)) or index == self._index:
            return
        self._cancel_auto_advance()
        self._persist_draft()
        self._index = index
        self._show_current()

    def _auto_advance_next(self) -> None:
        from_index = self._auto_from
        self._auto_from = None
        if from_index is None or from_index != self._index:
            return
        if self._index >= len(self._questions) - 1:
            return
        self._persist_draft()
        self._index += 1
        self._show_current()

    def _prev(self) -> None:
        if len(self._questions) < 2 or self._index <= 0:
            return
        self._cancel_auto_advance()
        self._persist_draft()
        self._index -= 1
        self._show_current()

    def _next(self) -> None:
        if len(self._questions) < 2 or self._index >= len(self._questions) - 1:
            return
        self._cancel_auto_advance()
        self._persist_draft()
        self._index += 1
        self._show_current()

    def _submit(self) -> None:
        question = self._current()
        if question is None or question.certainty != "confirmed":
            return
        existing = self._state.get(self._index)
        if existing and existing.answered:
            # Already graded: repeat submission is blocked; the explicit
            # 重做 button clears this answer instead of silently resetting.
            return
        selected = next(
            (i for i, radio in enumerate(self.option_btns) if radio.isChecked() and not radio.isHidden()),
            None,
        )
        result = grade_structured(question, selected)
        # Carry the grounded question metadata for the learner-signal回流;
        # existing result keys stay intact so the quizFinished contract holds.
        result["quiz"] = {
            "key": question.key,
            "title": question.title,
            "prompt": question.prompt.replace("`", ""),
            "answer_text": question.answer_text,
            "explanation": question.explanation,
            "source_anchor": question.source_anchor,
        }
        html = quiz_result_html(question, result)
        self.result.setHtml(html)
        answer = QuizAnswer(
            selected_index=selected,
            answered=True,
            result=result,
            result_html=html,
            statement_expanded=self._statement_expanded,
        )
        if result.get("verdict") in {"correct", "incorrect"} and result.get("answer_index") is not None:
            answer_index = int(result["answer_index"])
            for i, radio in enumerate(self.option_btns):
                if radio.isHidden() or i >= len(question.options):
                    continue
                prefix = "✓ " if i == answer_index else ("✗ " if i == selected else "")
                self._set_option(i, f"{prefix}{chr(ord('A') + i)}. {question.options[i]}")
        answer.option_texts = [radio.text() for radio in self.option_btns]
        self._state.save(self._index, answer)
        self._drafts.pop(self._index, None)
        self._fit_result_height()
        self._update_controls()
        self.quizFinished.emit(result)
        if result.get("verdict") == "correct" and self._index < len(self._questions) - 1:
            self._auto_from = self._index
            self._auto_timer.start(650)

    def _redo_current(self) -> None:
        """Explicit re-answer entry: drop the saved snapshot and reopen fresh."""
        self._cancel_auto_advance()
        self._state.discard(self._index)
        self._show_current()

    # -- resize -----------------------------------------------------------

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._relayout()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._relayout()

    def _relayout(self) -> None:
        self._sync_subtitle()
        self._fit_statement_height(self.statement.toPlainText())
        for i, radio in enumerate(self.option_btns):
            if radio.isHidden() or not radio.text():
                continue
            self._set_option(i, radio.text())
        self._fit_result_height()
