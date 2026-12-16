"""Compact ask card for the desktop pet (course context, chat, typing, voice)."""

from __future__ import annotations

import html
import re
import threading
from pathlib import Path

from PySide6.QtCore import QPoint, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from .desktop_practice import describe_result, load_run_exercises, result_body, submit_exercise
from .exercises import question_for_display
from .pet_animations import CONTROLLER_ACTION_MAP, get_action
from .pet_controller import QUICK_PROMPTS, PetController
from .pet_quiz_page import QuizPage
from .pet_render import shared_bank
from .pet_review import (
    concept_for_exercise,
    load_review_queue,
    prioritize_exercises,
    record_review_pass,
)
from .utils import format_timestamp, parse_timestamp

_CARD_STATE_POSES = {"idle": "idle", "think": "think", "listen": "listen", "happy": "happy", "sleep": "sleep"}


def _elide(text: str, width: int, widget: QWidget) -> str:
    metrics = widget.fontMetrics()
    return metrics.elidedText(str(text or ""), Qt.ElideRight, max(40, width))


def _render_answer_html(text: str) -> str:
    raw = html.escape((text or "").strip()).replace("\r\n", "\n")
    raw = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", raw)
    raw = re.sub(r"`([^`]+)`", r'<span style="background-color:#F0E5D7;">\1</span>', raw)

    def link_ts(match: re.Match[str]) -> str:
        stamp = match.group(1)
        try:
            seconds = float(parse_timestamp(stamp))
        except Exception:
            seconds = 0.0
        return (
            f'<a href="classmate-ts:{seconds:.1f}" '
            f'style="color:#C1542F; text-decoration:none;">[{stamp}]</a>'
        )

    raw = re.sub(r"\[(?:跳到\s*)?(\d{1,2}:\d{2}(?::\d{2})?)\]", link_ts, raw)
    return raw.replace("\n", "<br>")


def build_chat_html(controller: PetController) -> str:
    context = controller.context_payload()
    messages = controller.current_chat()
    parts = [
        '<html><body style="font-family:\'Microsoft YaHei\'; font-size:13px; '
        'color:#3B2E26; margin:4px 2px;">'
    ]
    if not context.get("has_run"):
        parts.append(
            '<p style="color:#7E6D5E; line-height:1.65; margin:12px 4px;">'
            "还没有接上课程。点右上角「打开网页」导入或生成一节课，小页就能陪着你问。</p>"
        )
    elif not messages:
        course = html.escape(str(context.get("course") or "这节课"))
        parts.append(
            '<p style="color:#7E6D5E; line-height:1.65; margin:10px 4px;">'
            f"已接上《{course}》。<br>哪里没懂，直接打字或点「语音」问小页；"
            "小页只看你当前这一段字幕，不翻整节课。</p>"
        )
    for message in messages[-24:]:
        role = str(message.get("role") or "")
        content = str(message.get("content") or "")
        if role == "user":
            stamp = message.get("t")
            label = "你" + (f" · {format_timestamp(float(stamp))}" if stamp is not None else "")
            parts.append(
                f'<p style="margin:10px 0 3px 0; color:#B06C52; font-size:11px;">{label}</p>'
            )
            parts.append(
                '<table width="100%" cellpadding="8" cellspacing="0"><tr>'
                f'<td bgcolor="#FCE7DC"><p style="margin:0; line-height:1.55;">'
                f"{html.escape(content).replace(chr(10), '<br>')}</p></td></tr></table>"
            )
        else:
            error = bool(message.get("error"))
            label = "提示" if error else "小页"
            color = "#B05A45" if error else "#2E8B84"
            bg = "#FBEAE4" if error else "#F7F0E7"
            parts.append(
                f'<p style="margin:10px 0 3px 0; color:{color}; font-size:11px;">{label}</p>'
            )
            parts.append(
                '<table width="100%" cellpadding="8" cellspacing="0"><tr>'
                f'<td bgcolor="{bg}"><p style="margin:0; line-height:1.6;">'
                f"{_render_answer_html(content)}</p></td></tr></table>"
            )
    if controller.busy:
        parts.append(
            '<p style="margin:12px 4px; color:#8D7D6E;">小页正在看字幕和笔记…</p>'
        )
    parts.append("</body></html>")
    return "".join(parts)


class AskCard(QWidget):
    sendRequested = Signal(str)
    quickRequested = Signal(str)
    voiceToggled = Signal()
    openSiteRequested = Signal()
    hideRequested = Signal()
    runMenuRequested = Signal(QPoint)
    timestampClicked = Signal(float)
    practiceFinished = Signal(dict)
    quizFinished = Signal(dict)
    _practiceArrived = Signal(int, dict)

    def __init__(self, controller: PetController) -> None:
        super().__init__()
        self.controller = controller
        self._bank = shared_bank()
        self._status_text = ""
        self._status_color = ""
        self._focus_summary_text = ""
        self._tab_index = 0
        self._practice_run_id: str | None = None
        self._practice_note_stamp: float | None = None
        self._practice_exercises: list = []
        self._practice_wrong_keys: set[str] = set()
        self._practice_index = 0
        self._practice_busy = False
        self._practice_token = 0
        self.setWindowTitle("课伴")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFixedSize(412, 568)
        self._build()
        self._apply_style()
        self._practiceArrived.connect(self._on_practice_result)
        controller.contextChanged.connect(self.refresh_context)
        controller.conversationChanged.connect(self.refresh_conversation)
        controller.statusChanged.connect(self.set_status)
        controller.stateChanged.connect(self.set_state)
        controller.voiceChanged.connect(self.apply_voice_state)
        controller.focusChanged.connect(self.refresh_focus)
        controller.contextChanged.connect(self.refresh_conversation)
        self.refresh_context()
        self.refresh_conversation()
        self.set_status(controller.status)
        self.set_state(controller.pet_state)
        self.refresh_focus()
        self.apply_voice_state()
        self.apply_busy_state()
        self.switch_tab("ask", focus=False)

    # -- layout ---------------------------------------------------------

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 18, 18, 18)
        self.card = QFrame(self)
        self.card.setObjectName("card")
        outer.addWidget(self.card)
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(28)
        shadow.setOffset(0, 7)
        shadow.setColor(QColor(55, 34, 18, 52))
        self.card.setGraphicsEffect(shadow)
        layout = QVBoxLayout(self.card)
        layout.setContentsMargins(18, 10, 18, 10)
        layout.setSpacing(8)
        layout.addLayout(self._build_header())
        layout.addWidget(self._build_context())
        layout.addLayout(self._build_tabs())
        self.stack = QStackedWidget()
        self.stack.setObjectName("stack")
        self.ask_page = self._build_ask_page()
        self.practice_page = self._build_practice_page()
        self.quiz_page = QuizPage(self.controller)
        self.quiz_page.quizFinished.connect(self.quizFinished.emit)
        self.stack.addWidget(self.ask_page)
        self.stack.addWidget(self.practice_page)
        self.stack.addWidget(self.quiz_page)
        layout.addWidget(self.stack, 1)
        self.status_label = QLabel("")
        self.status_label.setObjectName("status")
        layout.addWidget(self.status_label)

    def _build_tabs(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(4)
        self.ask_tab_btn = QPushButton("💬 问课伴")
        self.practice_tab_btn = QPushButton("📝 做一题")
        self.quiz_tab_btn = QPushButton("🧠 小测")
        self.tab_btns = [self.ask_tab_btn, self.practice_tab_btn, self.quiz_tab_btn]
        tab_names = ("ask", "practice", "quiz")
        for index, btn in enumerate(self.tab_btns):
            btn.setObjectName("tab")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, i=index: self.switch_tab(tab_names[i]))
            row.addWidget(btn)
        row.addStretch(1)
        return row

    def _build_ask_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("page")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addLayout(self._build_quick_row())
        self.chat = QTextBrowser()
        self.chat.setObjectName("chat")
        self.chat.setOpenLinks(False)
        self.chat.setOpenExternalLinks(False)
        self.chat.setFrameShape(QFrame.NoFrame)
        self.chat.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.chat.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.chat.anchorClicked.connect(self._on_anchor)
        self.chat.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        layout.addWidget(self.chat, 1)
        layout.addLayout(self._build_input_row())
        hint = QLabel("小页只看你当前这一段字幕 · Esc 收起")
        hint.setObjectName("hint")
        layout.addWidget(hint)
        return page

    def _build_practice_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("page")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)

        top = QHBoxLayout()
        top.setSpacing(6)
        self.practice_pick = QComboBox()
        self.practice_pick.setObjectName("practicePick")
        self.practice_pick.setCursor(Qt.PointingHandCursor)
        self.practice_pick.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.practice_pick.currentIndexChanged.connect(self._on_practice_pick)
        top.addWidget(self.practice_pick, 1)
        self.practice_count = QLabel("")
        self.practice_count.setObjectName("practiceMeta")
        top.addWidget(self.practice_count)
        layout.addLayout(top)

        self.practice_statement = QPlainTextEdit()
        self.practice_statement.setObjectName("practiceBox")
        self.practice_statement.setReadOnly(True)
        self.practice_statement.setFixedHeight(62)
        self.practice_statement.setTabChangesFocus(True)
        layout.addWidget(self.practice_statement)

        code_label = QLabel("你的代码（可直接修改）")
        code_label.setObjectName("practiceLabel")
        layout.addWidget(code_label)
        self.practice_code = QPlainTextEdit()
        self.practice_code.setObjectName("practiceCode")
        self.practice_code.setFixedHeight(92)
        self.practice_code.setLineWrapMode(QPlainTextEdit.NoWrap)
        code_font = QFont("Consolas")
        code_font.setStyleHint(QFont.Monospace)
        code_font.setPointSize(9)
        self.practice_code.setFont(code_font)
        self.practice_code.setTabStopDistance(28)
        layout.addWidget(self.practice_code)

        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        self.practice_submit_btn = QPushButton("提交批改")
        self.practice_submit_btn.setObjectName("primary")
        self.practice_submit_btn.setCursor(Qt.PointingHandCursor)
        self.practice_submit_btn.clicked.connect(self._submit_practice)
        buttons.addWidget(self.practice_submit_btn)
        self.practice_reset_btn = QPushButton("重置代码")
        self.practice_reset_btn.setObjectName("chip")
        self.practice_reset_btn.setCursor(Qt.PointingHandCursor)
        self.practice_reset_btn.clicked.connect(self._reset_practice_code)
        buttons.addWidget(self.practice_reset_btn)
        self.practice_next_btn = QPushButton("换一题")
        self.practice_next_btn.setObjectName("chip")
        self.practice_next_btn.setCursor(Qt.PointingHandCursor)
        self.practice_next_btn.clicked.connect(self._next_practice)
        buttons.addWidget(self.practice_next_btn)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.practice_result = QTextBrowser()
        self.practice_result.setObjectName("practiceResult")
        self.practice_result.setOpenLinks(False)
        self.practice_result.setOpenExternalLinks(False)
        self.practice_result.setFrameShape(QFrame.NoFrame)
        self.practice_result.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.practice_result.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        layout.addWidget(self.practice_result, 1)
        return page

    def _build_header(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        self.avatar = QLabel()
        self.avatar.setFixedSize(36, 36)
        self.avatar.setAlignment(Qt.AlignCenter)
        row.addWidget(self.avatar)
        text_col = QVBoxLayout()
        text_col.setSpacing(0)
        title = QLabel("课伴 · 小页")
        title.setObjectName("title")
        subtitle = QLabel("陪你上课，不懂就问")
        subtitle.setObjectName("subtitle")
        text_col.addWidget(title)
        text_col.addWidget(subtitle)
        row.addLayout(text_col)
        row.addStretch(1)
        self.switch_btn = QPushButton("换课 ▾")
        self.switch_btn.setObjectName("ghost")
        self.switch_btn.setCursor(Qt.PointingHandCursor)
        self.switch_btn.setToolTip("手动选择课程，或恢复自动跟随当前视频")
        self.switch_btn.clicked.connect(self._show_run_menu)
        row.addWidget(self.switch_btn)
        self.open_btn = QPushButton("打开网页")
        self.open_btn.setObjectName("ghost")
        self.open_btn.setCursor(Qt.PointingHandCursor)
        self.open_btn.clicked.connect(self.openSiteRequested.emit)
        row.addWidget(self.open_btn)
        self.close_btn = QPushButton("—")
        self.close_btn.setObjectName("ghost")
        self.close_btn.setFixedWidth(28)
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.clicked.connect(self.hideRequested.emit)
        row.addWidget(self.close_btn)
        return row

    def _build_context(self) -> QFrame:
        frame = QFrame()
        frame.setObjectName("context")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(3)
        top = QHBoxLayout()
        self.eyebrow = QLabel("先陪你上")
        self.eyebrow.setObjectName("eyebrow")
        top.addWidget(self.eyebrow)
        self.focus_chip = QLabel("")
        self.focus_chip.setObjectName("focuschip")
        self.focus_chip.hide()
        top.addWidget(self.focus_chip)
        top.addStretch(1)
        self.time_chip = QLabel("00:00")
        self.time_chip.setObjectName("timechip")
        top.addWidget(self.time_chip)
        layout.addLayout(top)
        self.course_label = QLabel("还没有接上课程")
        self.course_label.setObjectName("course")
        self.course_label.setWordWrap(True)
        layout.addWidget(self.course_label)
        self.meta_label = QLabel("")
        self.meta_label.setObjectName("meta")
        layout.addWidget(self.meta_label)
        return frame

    def _build_quick_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(7)
        self.quick_btns: list[QPushButton] = []
        for label in QUICK_PROMPTS:
            btn = QPushButton(label)
            btn.setObjectName("chip")
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, value=label: self._quick(value))
            row.addWidget(btn, 1)
            self.quick_btns.append(btn)
        return row

    def _build_input_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(7)
        self.input = QLineEdit()
        self.input.setObjectName("input")
        self.input.setPlaceholderText("哪一段没懂？直接问小页…")
        self.input.returnPressed.connect(self._submit)
        row.addWidget(self.input, 1)
        self.send_btn = QPushButton("发送")
        self.send_btn.setObjectName("primary")
        self.send_btn.setFixedWidth(52)
        self.send_btn.setCursor(Qt.PointingHandCursor)
        self.send_btn.clicked.connect(self._submit)
        row.addWidget(self.send_btn)
        self.voice_btn = QPushButton("语音")
        self.voice_btn.setObjectName("voice")
        self.voice_btn.setFixedWidth(68)
        self.voice_btn.setCursor(Qt.PointingHandCursor)
        self.voice_btn.clicked.connect(self.voiceToggled.emit)
        row.addWidget(self.voice_btn)
        return row

    def _apply_style(self) -> None:
        self.setStyleSheet(
            """
            QFrame#card { background-color:#FFFBF4; border:1px solid #E8DAC8; border-radius:24px; }
            QLabel#title { color:#33271F; font-family:'Microsoft YaHei'; font-size:16px; font-weight:700; }
            QLabel#subtitle { color:#9B8A78; font-family:'Microsoft YaHei'; font-size:11px; }
            QPushButton#ghost { background:transparent; border:1px solid transparent; border-radius:9px;
                color:#7D6B5C; font-family:'Microsoft YaHei'; font-size:12px; padding:5px 6px; }
            QPushButton#ghost:hover { background:#F5EBDF; color:#3A2D24; }
            QFrame#context { background:#FFF5E9; border:1px solid #F1E0CC; border-radius:16px; }
            QLabel#eyebrow { color:#C45B35; font-family:'Microsoft YaHei'; font-size:11px; font-weight:700; }
            QLabel#timechip { background:#FBE2D3; color:#B44C29; border-radius:9px; padding:2px 8px;
                font-family:'Microsoft YaHei'; font-size:11px; font-weight:600; }
            QLabel#focuschip { background:#E8F3EE; color:#256E68; border-radius:9px; padding:2px 8px;
                font-family:'Microsoft YaHei'; font-size:11px; font-weight:700; }
            QPushButton#tab { background:transparent; border:none; border-bottom:2px solid transparent;
                color:#8A7968; font-family:'Microsoft YaHei'; font-size:12px; padding:4px 8px; }
            QPushButton#tab:hover { color:#B84B29; }
            QPushButton#tab[active="true"] { color:#B84B29; font-weight:700; border-bottom:2px solid #CE5B35; }
            QWidget#page { background:transparent; }
            QComboBox#practicePick { background:#FFFDF9; border:1px solid #E5D5C2; border-radius:9px;
                padding:4px 8px; color:#3B2E26; font-family:'Microsoft YaHei'; font-size:12px; }
            QComboBox#practicePick:disabled { color:#B7A999; background:#FAF4EC; }
            QComboBox#practicePick QAbstractItemView { background:#FFFBF4; color:#3B2E26;
                selection-background-color:#FBE7D8; font-family:'Microsoft YaHei'; font-size:12px; }
            QLabel#practiceMeta { color:#9B8A78; font-family:'Microsoft YaHei'; font-size:11px; }
            QLabel#practiceLabel { color:#9B8A78; font-family:'Microsoft YaHei'; font-size:11px; }
            QRadioButton#quizOption { color:#3B2E26; font-family:'Microsoft YaHei'; font-size:12px; spacing:6px; padding:1px 2px; }
            QRadioButton#quizOption::indicator { width:12px; height:12px; }
            QPlainTextEdit#practiceBox { background:#FFFDF9; border:1px solid #EFE2D1; border-radius:10px;
                padding:5px 7px; color:#3B2E26; font-family:'Microsoft YaHei'; font-size:12px; }
            QPlainTextEdit#practiceCode { background:#FFFDF9; border:1px solid #E5D5C2; border-radius:10px;
                padding:5px 7px; color:#2E241D; selection-background-color:#F6D6C3; }
            QTextBrowser#practiceResult { background:#FFFDF9; border:1px solid #EFE2D1; border-radius:10px;
                padding:5px 7px; color:#3B2E26; font-family:'Microsoft YaHei'; font-size:12px;
                selection-background-color:#F6D6C3; }
            QTextBrowser#practiceResult QScrollBar:vertical { background:transparent; width:7px; margin:4px 1px; }
            QTextBrowser#practiceResult QScrollBar::handle:vertical { background:#DCCAB7; border-radius:3px; min-height:22px; }
            QTextBrowser#practiceResult QScrollBar::add-line:vertical, QTextBrowser#practiceResult QScrollBar::sub-line:vertical { height:0; }
            QLabel#course { color:#2F241D; font-family:'Microsoft YaHei'; font-size:15px; font-weight:700; }
            QLabel#meta { color:#8A7968; font-family:'Microsoft YaHei'; font-size:11px; }
            QPushButton#chip { background:#FFF7EE; border:1px solid #EEDFCB; border-radius:13px;
                color:#6B5443; font-family:'Microsoft YaHei'; font-size:12px; padding:6px 4px; }
            QPushButton#chip:hover { background:#FBEBDB; border-color:#E4C7A9; color:#A74727; }
            QPushButton#chip:disabled { color:#C5B8AA; background:#FAF4EC; border-color:#F0E7DC; }
            QTextBrowser#chat { background:#FFFDF9; border:1px solid #EFE2D1; border-radius:14px;
                padding:6px; color:#3B2E26; selection-background-color:#F6D6C3; }
            QTextBrowser#chat QScrollBar:vertical { background:transparent; width:7px; margin:4px 1px; }
            QTextBrowser#chat QScrollBar::handle:vertical { background:#DCCAB7; border-radius:3px; min-height:26px; }
            QTextBrowser#chat QScrollBar::add-line:vertical, QTextBrowser#chat QScrollBar::sub-line:vertical { height:0; }
            QTextBrowser#chat QScrollBar::add-page:vertical, QTextBrowser#chat QScrollBar::sub-page:vertical { background:transparent; }
            QLabel#status { color:#8D7D6E; font-family:'Microsoft YaHei'; font-size:11px; }
            QLabel#hint { color:#B0A192; font-family:'Microsoft YaHei'; font-size:10px; }
            QLineEdit#input { background:#FFFDF9; border:1px solid #E5D5C2; border-radius:13px;
                padding:8px 11px; color:#35291F; font-family:'Microsoft YaHei'; font-size:13px; }
            QLineEdit#input:focus { border:1px solid #D96A43; background:#FFFFFF; }
            QPushButton#primary { background:#CE5B35; color:white; border:none; border-radius:13px;
                font-family:'Microsoft YaHei'; font-size:13px; font-weight:700; padding:8px 12px; }
            QPushButton#primary:hover { background:#B84B29; }
            QPushButton#primary:disabled { background:#D9C4B7; }
            QPushButton#voice { background:#FFF7EE; color:#465E58; border:1px solid #CFDCD6; border-radius:13px;
                font-family:'Microsoft YaHei'; font-size:13px; padding:8px 10px; }
            QPushButton#voice:hover { background:#EAF4F0; }
            QPushButton#voice:disabled { color:#B7C4BF; background:#FAF6F0; border-color:#E5E0D8; }
            QPushButton#voice[recording="true"] { background:#2E8B84; color:white; border:none; }
            """
        )
        # Stacked pages share the fixed card height; give compact controls a fixed
        # height so switching tabs never pushes the status line off the card.
        self.send_btn.setFixedHeight(38)
        self.voice_btn.setFixedHeight(38)
        self.input.setFixedHeight(38)
        self.practice_submit_btn.setFixedHeight(30)
        self.practice_reset_btn.setFixedHeight(30)
        self.practice_next_btn.setFixedHeight(30)
        self.quiz_page.submit_btn.setFixedHeight(30)
        self.quiz_page.next_btn.setFixedHeight(30)

    # -- updates --------------------------------------------------------

    def refresh_context(self) -> None:
        context = self.controller.context_payload()
        self.eyebrow.setText(str(context.get("eyebrow") or ""))
        self.course_label.setText(str(context.get("course") or ""))
        self.course_label.setToolTip(str(context.get("course") or ""))
        self.meta_label.setText(_elide(str(context.get("meta") or ""), 345, self.meta_label))
        self.meta_label.setToolTip(str(context.get("meta") or ""))
        self.time_chip.setText(str(context.get("time") or "00:00"))
        current_run_id = str((self.controller.run or {}).get("run_id") or "")
        if current_run_id != self._practice_run_id:
            self._practice_token += 1
            self._practice_busy = False
            if self._tab_index == 1:
                self.refresh_practice()
            elif self._tab_index == 2:
                self.quiz_page.refresh_quiz(force=True)
        elif self._tab_index == 1 and not self._practice_exercises:
            self.refresh_practice()

    def refresh_focus(self) -> None:
        text = self.controller.focus.status_text()
        if text:
            self.focus_chip.setText(text)
            self.focus_chip.setToolTip("小页在陪你计时；右键「专注陪伴」可结束")
            self.focus_chip.show()
            return
        if self._focus_summary_text:
            self.focus_chip.setText(self._focus_summary_text)
            self.focus_chip.setToolTip("今日专注记录；开始新一轮专注后更新")
            self.focus_chip.show()
            return
        self.focus_chip.hide()

    def show_focus_summary(self, text: str) -> None:
        self._focus_summary_text = str(text or "").strip()
        self.refresh_focus()

    def clear_focus_summary(self) -> None:
        self._focus_summary_text = ""
        self.refresh_focus()

    def refresh_conversation(self) -> None:
        self.chat.setHtml(build_chat_html(self.controller))
        QTimer.singleShot(0, self._scroll_bottom)
        self.apply_busy_state()

    def _scroll_bottom(self) -> None:
        bar = self.chat.verticalScrollBar()
        bar.setValue(bar.maximum())

    def set_status(self, text: str, color: str = "") -> None:
        self._status_text = str(text or "")
        self._status_color = str(color or "")
        self.status_label.setToolTip(self._status_text)
        self.status_label.setText(_elide(self._status_text, 350, self.status_label))
        self.status_label.setStyleSheet(f"color:{self._status_color};" if self._status_color else "")

    # -- tabs / practice ------------------------------------------------

    def switch_tab(self, name: str = "ask", *, focus: bool = True) -> None:
        index = {"ask": 0, "practice": 1, "quiz": 2}.get(name, 0)
        self._tab_index = index
        self.stack.setCurrentIndex(index)
        for i, btn in enumerate(self.tab_btns):
            btn.setChecked(i == index)
            btn.setProperty("active", i == index)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if index == 1:
            self.refresh_practice()
            if focus and self.practice_code.isEnabled():
                self.practice_code.setFocus()
        elif index == 2:
            self.quiz_page.refresh_quiz()
        else:
            self.set_status(self.controller.status)
            if focus:
                self.input.setFocus()

    def _note_stamp(self, run: dict | None) -> float | None:
        if not run:
            return None
        try:
            return (Path(str(run.get("work_dir") or "")) / "note.md").stat().st_mtime
        except OSError:
            return None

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
        self.practice_pick.blockSignals(True)
        self.practice_pick.clear()
        for i, exercise in enumerate(exercises):
            prefix = "🔁 错题 · " if getattr(exercise, "key", "") in wrong_keys else ""
            self.practice_pick.addItem(f"{i + 1}. {prefix}{exercise.label}")
        self.practice_pick.setCurrentIndex(0 if exercises else -1)
        self.practice_pick.blockSignals(False)
        self.practice_count.setText(f"{len(exercises)} 道题" if exercises else "")
        self._show_practice_exercise()

    def _show_practice_exercise(self) -> None:
        exercise = self._current_practice()
        if not self.controller.run:
            self.practice_statement.setPlainText("还没有接上课程。先点右上角「打开网页」导入或生成一节课，再回来做练习。")
            self.practice_code.setPlainText("")
            self.practice_result.setPlainText("小页只批改当前课程笔记里真实的 Go 练习题。")
            self.set_status("还没有接上课程，先打开网页选一节课。")
            self._update_practice_controls()
            return
        if exercise is None:
            self.practice_statement.setPlainText(
                "这节课的笔记里还没有可运行的 Go 练习题。\n"
                "可以先去网页里听完/重新生成练习，或者切回「问课伴」让小页讲讲这一段。"
            )
            self.practice_code.setPlainText("")
            self.practice_result.setPlainText("有题时这里会显示真实运行输出、报错的大白话解释和下一步怎么改。")
            self.set_status("这节课还没有可提交的练习题。")
            self._update_practice_controls()
            return
        statement = question_for_display(exercise.question) or exercise.label
        self.practice_statement.setPlainText(statement.replace("`", ""))
        self.practice_code.setPlainText(exercise.code)
        is_wrong = getattr(exercise, "key", "") in self._practice_wrong_keys
        if is_wrong:
            self.practice_result.setPlainText("🔁 这是错题复习：上次没通过。再做对一次，就能从错题本里划掉并记进已掌握概念。")
            self.set_status(f"🔁 错题复习：{exercise.label}。改完点「提交批改」。")
        else:
            self.practice_result.setPlainText("改完代码点「提交批改」：本机沙箱真实运行并对照题面批改，不靠猜。")
            self.set_status(f"已加载：{exercise.label}。改完代码点「提交批改」。")
        self._update_practice_controls()

    def _current_practice(self):
        if 0 <= self._practice_index < len(self._practice_exercises):
            return self._practice_exercises[self._practice_index]
        return None

    def _update_practice_controls(self) -> None:
        has = self._current_practice() is not None
        busy = self._practice_busy
        self.practice_code.setEnabled(has and not busy)
        self.practice_pick.setEnabled(has and not busy and len(self._practice_exercises) > 1)
        self.practice_reset_btn.setEnabled(has and not busy)
        self.practice_next_btn.setEnabled(has and not busy and len(self._practice_exercises) > 1)
        self.practice_submit_btn.setEnabled(has and not busy)
        self.practice_submit_btn.setText("运行并批改…" if busy else "提交批改")

    def _on_practice_pick(self, index: int) -> None:
        if 0 <= index < len(self._practice_exercises) and index != self._practice_index:
            self._practice_index = index
            self._show_practice_exercise()

    def _reset_practice_code(self) -> None:
        exercise = self._current_practice()
        if exercise is None or self._practice_busy:
            return
        self.practice_code.setPlainText(exercise.code)
        self.set_status("已恢复为初始代码。")

    def _next_practice(self) -> None:
        if len(self._practice_exercises) < 2 or self._practice_busy:
            return
        self._practice_index = (self._practice_index + 1) % len(self._practice_exercises)
        self.practice_pick.blockSignals(True)
        self.practice_pick.setCurrentIndex(self._practice_index)
        self.practice_pick.blockSignals(False)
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
        if not code.strip():
            self.set_status("代码是空的，先写点东西再提交。")
            return
        token = self._practice_token + 1
        self._practice_token = token
        self._practice_busy = True
        self._update_practice_controls()
        self.set_status("正在本机沙箱真实运行，并对照题面批改…")
        self.practice_result.setPlainText("正在运行和批改，稍等几秒…")
        settings = self.controller.settings
        run_id = str(run.get("run_id") or "")

        def worker() -> None:
            try:
                result = submit_exercise(settings, run_id=run_id, exercise=exercise, code=code)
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
                idx = self.practice_pick.currentIndex()
                if idx >= 0:
                    self.practice_pick.setItemText(idx, f"{idx + 1}. {exercise.label}")
                headline = f"{headline} · 已从错题本移除，记进已掌握概念"
        elif key and verdict == "incorrect":
            if key not in self._practice_wrong_keys:
                self._practice_wrong_keys.add(key)
                idx = self.practice_pick.currentIndex()
                if idx >= 0:
                    self.practice_pick.setItemText(idx, f"{idx + 1}. 🔁 错题 · {exercise.label}")
        self.set_status(headline, color)
        try:
            self.practice_result.setPlainText(result_body(result))
        except Exception as exc:
            self.practice_result.setPlainText(f"{headline}\n（整理结果时出错：{type(exc).__name__}: {exc}）")
        self.practiceFinished.emit(result)

    def set_state(self, state: str) -> None:
        pose = _CARD_STATE_POSES.get(str(state or ""), "idle")
        if pose == "idle" and str(state or "") in CONTROLLER_ACTION_MAP:
            pose = get_action(CONTROLLER_ACTION_MAP[state]).pose
        pix = self._bank.pixmap(pose)
        dpr = float(self.devicePixelRatioF() or 1.0)
        side = int(round(36 * dpr))
        scaled = pix.scaled(side, side, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        scaled.setDevicePixelRatio(dpr)
        self.avatar.setPixmap(scaled)
        self.avatar.setToolTip(
            {"think": "小页正在认真想", "listen": "小页在听你说", "happy": "小页很开心", "sleep": "小页在小憩"}.get(
                str(state or ""), "小页陪你上课"
            )
        )

    def apply_busy_state(self) -> None:
        busy = bool(self.controller.busy)
        self.send_btn.setEnabled(not busy)
        for btn in self.quick_btns:
            btn.setEnabled(not busy)
        self.input.setEnabled(not busy)
        self.apply_voice_state()

    def apply_voice_state(self) -> None:
        busy = bool(self.controller.busy)
        recording = bool(self.controller.recording)
        voice_busy = bool(self.controller.voice_busy)
        if recording:
            text = "停止"
            tip = "再点一次：停止并发送给课伴"
        elif voice_busy:
            text = "识别中…"
            tip = "小页正在转文字"
        else:
            text = "语音"
            tip = "点一下开始说话，再点一下发送"
        self.voice_btn.setText(text)
        self.voice_btn.setToolTip(tip)
        self.voice_btn.setEnabled(not busy and not voice_busy)
        self.voice_btn.setProperty("recording", recording)
        self.voice_btn.style().unpolish(self.voice_btn)
        self.voice_btn.style().polish(self.voice_btn)
        if recording:
            self.status_label.setText("正在听你说… 说完再点「停止」发送。")

    # -- actions --------------------------------------------------------

    def _submit(self) -> None:
        if self.controller.busy:
            return
        text = self.input.text().strip()
        if not text:
            self.set_status("先写一句想问什么，或者点「这段没懂」。")
            self.input.setFocus()
            return
        if not self.controller.run:
            self.controller.ask(text)
            return
        self.input.clear()
        self.sendRequested.emit(text)

    def _quick(self, label: str) -> None:
        if self.controller.busy:
            return
        self.quickRequested.emit(QUICK_PROMPTS.get(label, label))

    def _show_run_menu(self) -> None:
        point = self.switch_btn.mapToGlobal(QPoint(0, self.switch_btn.height() + 2))
        self.runMenuRequested.emit(point)

    def _on_anchor(self, url: QUrl) -> None:
        if url.scheme() == "classmate-ts":
            try:
                seconds = float(url.path() or 0.0)
            except ValueError:
                seconds = 0.0
            self.timestampClicked.emit(seconds)
            return
        self.openSiteRequested.emit()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            self.hideRequested.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.refresh_context()
        self.refresh_conversation()
        self.refresh_focus()
        if self._tab_index == 1:
            self.refresh_practice()
        else:
            self.set_status(self.controller.status)
        self.set_state(self.controller.pet_state)
        self.apply_voice_state()
        QTimer.singleShot(30, self._focus_current)

    def _focus_current(self) -> None:
        if self._tab_index == 1:
            if self.practice_code.isEnabled():
                self.practice_code.setFocus()
        else:
            self.input.setFocus()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if not hasattr(self, "status_label") or not hasattr(self, "eyebrow"):
            return
        self.set_status(self._status_text, self._status_color)
        self.refresh_context()