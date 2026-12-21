"""Compact ask card for the desktop pet (course context, chat, typing, voice)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QRect, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from .pet_animations import CONTROLLER_ACTION_MAP, get_action
from .pet_card_input import elide_text, fit_button_to_text
from .pet_controller import QUICK_PROMPTS, PetController
from .pet_chat_html import build_chat_html
from .pet_focus_edit import FocusPlainEdit
from .pet_focus_panel import FocusSourceBlock
from .pet_point_menu import PointMenuPopup
from .pet_practice_mixin import PracticePageMixin
from .pet_practice_state import PracticeState
from .pet_card_style import CARD_STYLE_SHEET
from .pet_quiz_page import QuizPage
from .pet_render import shared_bank
from .voice_warmup import card_view

_CARD_STATE_POSES = {"idle": "idle", "think": "think", "listen": "listen", "happy": "happy", "sleep": "sleep"}

# Card geometry presets. ``ask`` stays compact; practice/quiz need room for the stem.
CARD_SIZES: dict[str, tuple[int, int]] = {"ask": (432, 620), "practice": (560, 760), "quiz": (560, 760)}
CARD_SCREEN_MARGIN = 8
CARD_WIDE_MAX = 620
CARD_WIDE_MIN = 560
CARD_SNAP_EDGE = 36
_CARD_WIDE_DEFAULT_H = 800


def card_preferred_size(index: int, wide: bool = False, area: QRect | None = None) -> tuple[int, int]:
    """Preferred card size for tab ``index`` (0 ask / 1 practice / 2 quiz).

    Compact returns the preset; wide takes up to 40% of the available screen
    width (bounded by ``CARD_WIDE_MIN``/``CARD_WIDE_MAX``) and the full usable
    screen height. ``area`` is ``None`` on a headless platform: fall back to a
    reasonable default instead of crashing.
    """
    if index == 0:
        base = CARD_SIZES["ask"]
    elif index == 1:
        base = CARD_SIZES["practice"]
    else:
        base = CARD_SIZES["quiz"]
    if not wide:
        return base
    if area is None or area.width() <= 0 or area.height() <= 0:
        return CARD_WIDE_MAX, _CARD_WIDE_DEFAULT_H
    usable_w = area.width() - CARD_SCREEN_MARGIN * 2
    width = min(CARD_WIDE_MAX, max(CARD_WIDE_MIN, int(area.width() * 0.40)))
    width = min(width, usable_w)
    width = max(width, min(CARD_WIDE_MIN, usable_w))
    height = max(480, area.height() - CARD_SCREEN_MARGIN * 2)
    return width, height


def clamp_card_position(anchor: QPoint, width: int, height: int, area: QRect, margin: int = CARD_SCREEN_MARGIN) -> QPoint:
    """Clamp a card top-left inside ``area`` (strict left/top + width/height math)."""
    min_x = area.left() + margin
    min_y = area.top() + margin
    max_x = max(min_x, area.left() + area.width() - width - margin)
    max_y = max(min_y, area.top() + area.height() - height - margin)
    return QPoint(int(min(max(anchor.x(), min_x), max_x)), int(min(max(anchor.y(), min_y), max_y)))


def fit_card_geometry(
    anchor: QPoint,
    preferred: tuple[int, int],
    area: QRect | None,
    margin: int = CARD_SCREEN_MARGIN,
    dock: str | None = None,
) -> tuple[int, int, QPoint]:
    """Size the card for ``area`` and clamp only the displayed position.

    The anchor itself is never clamped here, so a big tab that had to move up
    on a short screen can return to the exact anchor when the ask tab comes back.
    ``dock`` pins the card to the left/right edge; ``None`` keeps the legacy
    free-floating behavior.
    """
    preferred_w, preferred_h = preferred
    if area is None or area.width() <= 0 or area.height() <= 0:
        return preferred_w, preferred_h, QPoint(anchor)
    width = min(preferred_w, max(360, area.width() - margin * 2))
    height = min(preferred_h, max(480, area.height() - margin * 2))
    pos = clamp_card_position(anchor, width, height, area, margin)
    if dock == "left":
        pos = QPoint(area.left() + margin, pos.y())
    elif dock == "right":
        pos = QPoint(area.left() + area.width() - width - margin, pos.y())
    return width, height, pos


def screen_available_area(point: QPoint) -> QRect | None:
    """Available geometry of the screen containing ``point`` (primary fallback)."""
    screen = QGuiApplication.screenAt(point)
    if screen is None:
        screen = QGuiApplication.primaryScreen()
    return screen.availableGeometry() if screen is not None else None


class _PageStack(QStackedWidget):
    """Stack whose minimum size follows only the page that is currently shown.

    Plain QStackedWidget reports the largest minimum hint of *all* pages, so the
    big practice/quiz pages forced the ask card's layout minimum above its
    412x568 geometry. On real Windows fonts the native window then ignored the
    fixed size and grew to ~640 tall, which pushed the card's bottom off-screen
    and made the ask geometry differ from the anchor math. Hidden pages must not
    dictate the visible card's size.
    """

    def minimumSizeHint(self):
        page = self.currentWidget()
        if page is None:
            return super().minimumSizeHint()
        return page.minimumSizeHint()

    def sizeHint(self):
        page = self.currentWidget()
        if page is None:
            return super().sizeHint()
        return page.sizeHint()


_elide = elide_text


class AskCard(PracticePageMixin, QWidget):
    sendRequested = Signal(str)
    quickRequested = Signal(str)
    pointRequested = Signal()
    voiceToggled = Signal()
    openSiteRequested = Signal()
    hideRequested = Signal()
    focusLost = Signal()
    runMenuRequested = Signal(QPoint)
    timestampClicked = Signal(float)
    practiceFinished = Signal(dict)
    quizFinished = Signal(dict)
    feedbackRequested = Signal(str)
    strategyRequested = Signal(str)
    levelActionRequested = Signal(str)
    actionConfirmRequested = Signal()
    actionCancelRequested = Signal()
    videoFocusRequested = Signal()
    focusTextEdited = Signal(str)
    focusRetryRequested = Signal()
    focusCancelRequested = Signal()
    autoFocusRequested = Signal()
    areaFocusRequested = Signal()
    anchorChanged = Signal(QPoint)
    placementChanged = Signal()
    _practiceArrived = Signal(int, dict)
    _practiceStageArrived = Signal(int, str)

    def __init__(self, controller: PetController) -> None:
        super().__init__()
        self.controller = controller
        self._bank = shared_bank()
        self._status_text = ""
        self._status_color = ""
        self._focus_summary_text = ""
        self._voice_partial = ""
        self._tab_index = 0
        # User's intended top-left for the card. Tab switches clamp the displayed
        # position for the current size but never overwrite this anchor.
        self._anchor: QPoint | None = None
        self._anchor_manual = False
        self._wide = False
        self._dock: str | None = None
        self._dragging = False
        self._system_move_pending = False
        self._drag_gen = 0
        self._drag_offset: QPoint | None = None
        self._practice_run_id: str | None = None
        self._practice_note_stamp: float | None = None
        self._practice_exercises: list = []
        self._practice_wrong_keys: set[str] = set()
        self._practice_index = 0
        self._practice_busy = False
        self._practice_token = 0
        self._practice_entries = PracticeState()
        self._practice_result_expanded = True
        # Single reused "指哪问" popup; rebuilt only once per card lifetime.
        self._point_menu: PointMenuPopup | None = None
        self._focus_commit_timer: QTimer | None = None
        self.setWindowTitle("课伴")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self._build()
        self._apply_style()
        self._apply_geometry(0)
        self._practiceArrived.connect(self._on_practice_result)
        self._practiceStageArrived.connect(self._on_practice_stage)
        controller.contextChanged.connect(self.refresh_context)
        controller.conversationChanged.connect(self.refresh_conversation)
        controller.statusChanged.connect(self.set_status)
        controller.stateChanged.connect(self.set_state)
        controller.voiceChanged.connect(self.apply_voice_state)
        controller.voicePartial.connect(self.set_voice_partial)
        controller.focusChanged.connect(self.refresh_focus)
        controller.focusUiChanged.connect(self.refresh_focus_ui)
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
        outer.setContentsMargins(12, 10, 12, 10)
        self.card = QFrame(self)
        self.card.setObjectName("card")
        outer.addWidget(self.card)
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(28)
        shadow.setOffset(0, 7)
        shadow.setColor(QColor(55, 34, 18, 52))
        self.card.setGraphicsEffect(shadow)
        layout = QVBoxLayout(self.card)
        layout.setContentsMargins(14, 8, 14, 8)
        layout.setSpacing(6)
        layout.addWidget(self._build_header())
        layout.addWidget(self._build_context())
        layout.addLayout(self._build_tabs())
        self.stack = _PageStack()
        self.stack.setObjectName("stack")
        self.stack.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.ask_page = self._build_ask_page()
        self.practice_page = self._build_practice_page()
        self.practice_scroll = QScrollArea()
        self.practice_scroll.setObjectName("practiceScroll")
        self.practice_scroll.setWidgetResizable(True)
        self.practice_scroll.setFrameShape(QFrame.NoFrame)
        self.practice_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.practice_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.practice_scroll.setWidget(self.practice_page)
        self.quiz_page = QuizPage(self.controller)
        self.quiz_page.quizFinished.connect(self.quizFinished.emit)
        self.stack.addWidget(self.ask_page)
        self.stack.addWidget(self.practice_scroll)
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
        self.wide_btn = QPushButton("展开对照")
        self.wide_btn.setObjectName("chip")
        self.wide_btn.setCursor(Qt.PointingHandCursor)
        self.wide_btn.setToolTip("展开侧边对照模式")
        self.wide_btn.clicked.connect(self.toggle_wide)
        row.addWidget(self.wide_btn)
        return row

    def _build_ask_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("page")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.quick_frame = QFrame()
        self.quick_frame.setObjectName("quickFrame")
        self.quick_row = self._build_quick_row()
        self.quick_frame.setLayout(self.quick_row)
        layout.addWidget(self.quick_frame)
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

        self.focus_panel = QFrame()
        self.focus_panel.setObjectName("focusPanel")
        focus_col = QVBoxLayout(self.focus_panel)
        focus_col.setContentsMargins(8, 4, 8, 4)
        focus_col.setSpacing(3)
        focus_title = QLabel("你指的是这段（可改）"); focus_title.setObjectName("focusTitle")
        self.focus_title = focus_title
        focus_col.addWidget(focus_title)
        self.focus_source_block = FocusSourceBlock()
        focus_col.addWidget(self.focus_source_block)
        self.focus_editor = FocusPlainEdit()
        self.focus_editor.setObjectName("focusEditor")
        self.focus_editor.fit_to_content()
        self.focus_editor.installEventFilter(self)
        self.focus_editor.textChanged.connect(self._schedule_focus_commit)
        focus_col.addWidget(self.focus_editor)
        self.focus_loading_label = QLabel("")
        self.focus_loading_label.setObjectName("focusLoading")
        self.focus_loading_label.hide()
        focus_col.addWidget(self.focus_loading_label)
        self.focus_error_label = QLabel(""); self.focus_error_label.setObjectName("focusError")
        self.focus_error_label.hide()
        focus_col.addWidget(self.focus_error_label)
        self.strategy_box = QHBoxLayout(); self.strategy_box.setSpacing(4)
        self._strategy_btns: list[QPushButton] = []
        focus_col.addLayout(self.strategy_box)
        self.focus_cancel_btn = QPushButton("取消")
        self.focus_cancel_btn.setObjectName("focusCancel")
        self.focus_cancel_btn.setCursor(Qt.PointingHandCursor)
        self.focus_cancel_btn.setFixedHeight(25)
        self.focus_cancel_btn.clicked.connect(self._cancel_focus)
        focus_actions = QHBoxLayout()
        focus_actions.setSpacing(4)
        focus_actions.addStretch(1)
        focus_actions.addWidget(self.focus_cancel_btn)
        focus_col.addLayout(focus_actions)
        layout.addWidget(self.focus_panel)

        self.level_bar = QFrame()
        self.level_bar.setObjectName("levelBar")
        level_row = QHBoxLayout(self.level_bar)
        level_row.setContentsMargins(8, 4, 8, 4)
        level_row.setSpacing(4)
        self.level_label = QLabel("")
        self.level_label.setObjectName("levelLabel")
        level_row.addWidget(self.level_label)
        self.level_box = QHBoxLayout()
        self.level_box.setSpacing(4)
        self._level_btns: list[QPushButton] = []
        level_row.addLayout(self.level_box)
        level_row.addStretch(1)
        layout.addWidget(self.level_bar)

        self.action_bar = QFrame()
        self.action_bar.setObjectName("actionBar")
        action_row = QHBoxLayout(self.action_bar)
        action_row.setContentsMargins(8, 4, 8, 4)
        action_row.setSpacing(4)
        self.action_label = QLabel("")
        self.action_label.setObjectName("actionLabel")
        action_row.addWidget(self.action_label, 1)
        self.action_confirm = QPushButton("确认执行")
        self.action_confirm.setObjectName("levelBtn")
        self.action_confirm.setFixedHeight(26)
        self.action_cancel = QPushButton("取消")
        self.action_cancel.setObjectName("levelBtn")
        self.action_cancel.setFixedHeight(26)
        self.action_confirm.clicked.connect(self.actionConfirmRequested.emit)
        self.action_cancel.clicked.connect(self.actionCancelRequested.emit)
        action_row.addWidget(self.action_confirm)
        action_row.addWidget(self.action_cancel)
        layout.addWidget(self.action_bar)

        self.feedback_bar = self._build_feedback_row()
        layout.addWidget(self.feedback_bar)
        layout.addLayout(self._build_input_row())
        hint = QLabel("小页只看你当前这一段 · 指哪问可圈屏幕 · Esc 收起")
        hint.setObjectName("hint")
        layout.addWidget(hint)
        return page

    def _build_feedback_row(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("feedbackBar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.feedback_label = QLabel("这次讲得：")
        self.feedback_label.setObjectName("feedbackLabel")
        row.addWidget(self.feedback_label)
        self.feedback_yes = QPushButton("👍 懂了")
        self.feedback_no = QPushButton("🤔 还没懂")
        for button in (self.feedback_yes, self.feedback_no):
            button.setObjectName("feedbackBtn")
            button.setCursor(Qt.PointingHandCursor)
            row.addWidget(button)
        self.feedback_yes.clicked.connect(lambda _checked=False: self.feedbackRequested.emit("just_right"))
        self.feedback_no.clicked.connect(lambda _checked=False: self.feedbackRequested.emit("not_understood"))
        row.addStretch(1)
        bar.hide()
        return bar

    def _sync_feedback_bar(self) -> None:
        state = self.controller.feedback_state()
        flow_active = bool(self.controller.focus_ui_state().get("flow"))
        if flow_active or not state.get("visible"):
            self.feedback_bar.hide()
            return
        recorded = str(state.get("recorded") or "")
        self.feedback_bar.show()
        self.feedback_label.setToolTip(str(state.get("concept") or ""))
        if recorded:
            self.feedback_label.setText("已记下：" + ("懂了" if recorded == "just_right" else "还没懂"))
        else:
            self.feedback_label.setText("这次讲得：")
        self.feedback_yes.setEnabled(not recorded)
        self.feedback_no.setEnabled(not recorded)

    def _build_practice_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("page")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)

        top = QHBoxLayout()
        top.setSpacing(6)
        self.practice_count = QLabel("")
        self.practice_count.setObjectName("practiceMeta")
        top.addWidget(self.practice_count)
        self.practice_title = QLabel("")
        self.practice_title.setObjectName("practiceTitle")
        top.addWidget(self.practice_title, 1)
        self.practice_prev_btn = QPushButton("上一题")
        self.practice_prev_btn.setObjectName("chip")
        self.practice_prev_btn.setCursor(Qt.PointingHandCursor)
        self.practice_prev_btn.setFixedHeight(27)
        self.practice_prev_btn.clicked.connect(self._prev_practice)
        top.addWidget(self.practice_prev_btn)
        self.practice_next_btn = QPushButton("下一题")
        self.practice_next_btn.setObjectName("chip")
        self.practice_next_btn.setCursor(Qt.PointingHandCursor)
        self.practice_next_btn.setFixedHeight(27)
        self.practice_next_btn.clicked.connect(self._next_practice)
        top.addWidget(self.practice_next_btn)
        layout.addLayout(top)

        self.practice_statement = QPlainTextEdit()
        self.practice_statement.setObjectName("practiceBox")
        self.practice_statement.setReadOnly(True)
        self.practice_statement.setTabChangesFocus(True)
        self.practice_statement.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.practice_statement.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        layout.addWidget(self.practice_statement)

        self.practice_code_label = QLabel("你的代码（可直接修改）")
        self.practice_code_label.setObjectName("practiceLabel")
        layout.addWidget(self.practice_code_label)
        self.practice_code = QPlainTextEdit()
        self.practice_code.setObjectName("practiceCode")
        self.practice_code.setLineWrapMode(QPlainTextEdit.NoWrap)
        code_font = QFont("Consolas")
        code_font.setStyleHint(QFont.Monospace)
        code_font.setPointSize(9)
        self.practice_code.setFont(code_font)
        self.practice_code.setTabStopDistance(28)
        self.practice_code.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.practice_code.setMinimumHeight(120)
        layout.addWidget(self.practice_code, 1)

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
        self.practice_zoom_btn = QPushButton("放大写代码")
        self.practice_zoom_btn.setObjectName("chip")
        self.practice_zoom_btn.setCursor(Qt.PointingHandCursor)
        self.practice_zoom_btn.clicked.connect(self._open_code_zoom)
        buttons.addWidget(self.practice_zoom_btn)
        self.practice_result_toggle = QPushButton("收起结果")
        self.practice_result_toggle.setObjectName("chip")
        self.practice_result_toggle.setCursor(Qt.PointingHandCursor)
        self.practice_result_toggle.hide()
        self.practice_result_toggle.clicked.connect(self._toggle_practice_result)
        buttons.addWidget(self.practice_result_toggle)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.practice_result = QTextBrowser()
        self.practice_result.setObjectName("practiceResult")
        self.practice_result.setOpenLinks(False)
        self.practice_result.setOpenExternalLinks(False)
        self.practice_result.setFrameShape(QFrame.NoFrame)
        self.practice_result.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.practice_result.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.practice_result.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        layout.addWidget(self.practice_result)
        return page

    def _build_header(self) -> QWidget:
        header = QWidget(self.card)
        header.setObjectName("header")
        header.setCursor(Qt.OpenHandCursor)
        header.setFocusPolicy(Qt.NoFocus)
        header.setToolTip("按住这里拖动小页卡片")
        header.installEventFilter(self)
        self.header = header
        row = QHBoxLayout(header)
        row.setContentsMargins(0, 0, 0, 0)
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
        # Only the header itself should receive drag presses; labels must let
        # the event fall through to it, buttons must keep their own clicks.
        for label in (self.avatar, title, subtitle):
            label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            label.setFocusPolicy(Qt.NoFocus)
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
        self.close_btn = QPushButton("×")
        self.close_btn.setObjectName("ghost")
        self.close_btn.setFixedWidth(28)
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.setToolTip("关闭")
        self.close_btn.setAccessibleName("关闭问答卡")
        self.close_btn.clicked.connect(self.hideRequested.emit)
        row.addWidget(self.close_btn)
        return header

    def _build_context(self) -> QFrame:
        frame = QFrame()
        frame.setObjectName("context")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(3)
        top = QHBoxLayout()
        self.eyebrow = QLabel("先陪你上")
        self.eyebrow.setObjectName("eyebrow")
        top.addWidget(self.eyebrow)
        self.focus_chip = QLabel("")
        self.focus_chip.setObjectName("focuschip")
        self.focus_chip.hide()
        top.addWidget(self.focus_chip)
        self.auto_focus_chip = QLabel("")
        self.auto_focus_chip.setObjectName("autoFocusChip")
        self.auto_focus_chip.setFocusPolicy(Qt.NoFocus)
        self.auto_focus_chip.hide()
        top.addWidget(self.auto_focus_chip)
        top.addStretch(1)
        self.time_chip = QLabel("00:00")
        self.time_chip.setObjectName("timechip")
        top.addWidget(self.time_chip)
        layout.addLayout(top)
        self.course_label = QLabel("还没有接上课程")
        self.course_label.setObjectName("course")
        self.course_label.setWordWrap(False)
        layout.addWidget(self.course_label)
        self.meta_label = QLabel("")
        self.meta_label.setObjectName("meta")
        layout.addWidget(self.meta_label)
        return frame

    def _build_quick_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(6)
        self.quick_btns: list[QPushButton] = []
        for label in QUICK_PROMPTS:
            btn = QPushButton(label)
            btn.setObjectName("chip")
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFixedHeight(27)
            btn.clicked.connect(lambda _checked=False, value=label: self._quick(value))
            row.addWidget(btn, 1)
            self.quick_btns.append(btn)
        return row

    def _build_input_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(7)
        self.input = QLineEdit()
        self.input.setObjectName("input")
        self.input.setPlaceholderText("指或说，哪里不懂？")
        self.input.returnPressed.connect(self._submit)
        row.addWidget(self.input, 1)
        self.point_btn = QPushButton("指哪问")
        self.point_btn.setObjectName("point")
        self.point_btn.setCursor(Qt.PointingHandCursor)
        self.point_btn.setToolTip(
            "指哪问：自动识别当前内容，或截图/框选屏幕，或划字读取文字"
        )
        self.point_btn.clicked.connect(self._show_point_menu)
        fit_button_to_text(self.point_btn)
        row.addWidget(self.point_btn)
        self.voice_btn = QPushButton("语音")
        self.voice_btn.setObjectName("voice")
        self.voice_btn.setCursor(Qt.PointingHandCursor)
        self.voice_btn.clicked.connect(self.voiceToggled.emit)
        fit_button_to_text(self.voice_btn)
        row.addWidget(self.voice_btn)
        self.send_btn = QPushButton("发送")
        self.send_btn.setObjectName("primary")
        self.send_btn.setCursor(Qt.PointingHandCursor)
        self.send_btn.clicked.connect(self._submit)
        fit_button_to_text(self.send_btn)
        row.addWidget(self.send_btn)
        return row

    def _apply_style(self) -> None:
        self.setStyleSheet(CARD_STYLE_SHEET)
        # Refit against the QSS font metrics after the sheet is applied.
        for btn in (self.point_btn, self.voice_btn, self.send_btn):
            fit_button_to_text(btn)
        # Stacked pages share the fixed card height; give compact controls a fixed
        # height so switching tabs never pushes the status line off the card.
        self.send_btn.setFixedHeight(38)
        self.point_btn.setFixedHeight(38)
        self.voice_btn.setFixedHeight(38)
        self.input.setFixedHeight(38)
        self.practice_submit_btn.setFixedHeight(31)
        self.practice_reset_btn.setFixedHeight(30)
        self.practice_prev_btn.setFixedHeight(27)
        self.practice_next_btn.setFixedHeight(27)
        self.quiz_page.submit_btn.setFixedHeight(30)
        self.quiz_page.next_btn.setFixedHeight(30)
        self.feedback_yes.setFixedHeight(26)
        self.feedback_no.setFixedHeight(26)

    # -- updates --------------------------------------------------------

    def refresh_context(self) -> None:
        context = self.controller.context_payload()
        self.eyebrow.setText(str(context.get("eyebrow") or ""))
        self.course_label.setText(_elide(str(context.get("course") or ""), 300, self.course_label))
        self.course_label.setToolTip(str(context.get("course") or ""))
        self.meta_label.setText(_elide(str(context.get("meta") or ""), 300, self.meta_label))
        self.meta_label.setToolTip(str(context.get("meta") or ""))
        self.time_chip.setText(str(context.get("time") or "00:00"))
        self._sync_auto_focus_chip()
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

    def _sync_auto_focus_chip(self) -> None:
        """Lightweight marker for backend-driven auto focus; never grabs focus."""
        active = bool(getattr(self.controller, "auto_focus_active", False))
        if active and not self.auto_focus_chip.text():
            self.auto_focus_chip.setText("🍃 自动专注中")
        self.auto_focus_chip.setVisible(active)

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

    _LEVEL_SHORT = {"L1": "一句话直答", "L2": "换个说法", "L3": "给例子", "L4": "完整讲一遍"}

    def _clear_box(self, box: QHBoxLayout) -> None:
        while box.count():
            item = box.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def refresh_focus_ui(self) -> None:
        state = self.controller.focus_ui_state()
        pending = state.get("pending")
        flow = state.get("flow")
        action = state.get("action")
        busy = bool(self.controller.busy)

        self._clear_box(self.strategy_box)
        self._strategy_btns = []
        if pending:
            status = str(pending.get("status") or "ready")
            loading = status == "loading"
            error = status == "error"
            image_only = bool(pending.get("image_only")) and not loading and not error
            content = str(pending.get("content") or "")
            source_kind = str(pending.get("source_kind") or "")
            text_pick = source_kind in {"text", "area_text"}
            if image_only:
                title = "你指的是这张截图"
            elif text_pick:
                title = "正在识别划字…" if loading else (
                    "划字没认出来，重圈一次" if error else "划字识别到的文字（可改）"
                )
            else:
                title = "你指的是这段（可改）"
            self.focus_title.setText(title)
            if loading:
                loading_text = str(pending.get("loading_text") or "").strip() or "正在识别… 请稍等"
                self.focus_loading_label.setText(loading_text)
                self.focus_loading_label.show()
                self.focus_error_label.hide()
                self.focus_editor.clear()
                self.focus_editor.setEnabled(False)
                self.focus_editor.hide()
            elif error:
                self.focus_loading_label.hide()
                self.focus_error_label.setText(
                    str(pending.get("focus_error") or "").strip() or "没认出来，重圈一次试试"
                )
                self.focus_error_label.show()
                self.focus_editor.clear()
                self.focus_editor.setEnabled(False)
                self.focus_editor.show()
                self.focus_editor.fit_to_content()
            elif image_only:
                # Screenshot focus is sent as an image; there is no OCR text to edit.
                self.focus_loading_label.hide()
                self.focus_error_label.hide()
                self.focus_editor.clear()
                self.focus_editor.setEnabled(False)
                self.focus_editor.hide()
            else:
                self.focus_loading_label.hide()
                self.focus_error_label.hide()
                self.focus_editor.setEnabled(True)
                self.focus_editor.show()
                if not self.focus_editor.hasFocus() and self.focus_editor.toPlainText() != content:
                    self.focus_editor.setPlainText(content)
                self.focus_editor.fit_to_content()
            options = [] if (loading or error) else (pending.get("options") or [])
            for option in options:
                self._strategy_btns.append(
                    self._add_focus_btn(
                        str(option.get("label") or ""),
                        "strategyBtn",
                        self.strategyRequested,
                        str(option.get("key") or ""),
                    )
                )
            self._add_focus_btn("重圈", "ghost", self.focusRetryRequested, "")
        else:
            self.focus_title.setText("你指的是这段（可改）")
            self.focus_loading_label.hide()
            self.focus_error_label.hide()
        self.focus_source_block.apply_pending(pending)
        self.focus_panel.setVisible(bool(pending))

        self._clear_box(self.level_box)
        self._level_btns = []
        if flow:
            level = str(flow.get("level") or "")
            self.level_label.setText(f"{level} · {self._LEVEL_SHORT.get(level, '')}")
            for action_item in flow.get("actions") or []:
                btn = QPushButton(str(action_item.get("label") or ""))
                btn.setObjectName("levelBtn")
                btn.setCursor(Qt.PointingHandCursor)
                btn.setFixedHeight(25)
                btn.setEnabled(not busy)
                btn.clicked.connect(
                    lambda _checked=False, key=str(action_item.get("key") or ""): self.levelActionRequested.emit(key)
                )
                self.level_box.addWidget(btn)
                self._level_btns.append(btn)
        self.level_bar.setVisible(bool(flow))

        if action:
            self.action_label.setText(str(action.get("confirm") or action.get("label") or ""))
            self.action_confirm.setText(str(action.get("confirm_label") or "确认执行"))
            self.action_cancel.setText(str(action.get("cancel_label") or "取消"))
            self.action_bar.show()
        else:
            self.action_bar.hide()
        self.action_confirm.setEnabled(not busy)
        self.action_cancel.setEnabled(True)
        self._sync_feedback_bar()
        self._sync_quick_row()
        self._sync_auto_focus_chip()

    def _sync_quick_row(self) -> None:
        """Collapse the shortcut row while a focus ladder/level bar owns the space."""
        state = self.controller.focus_ui_state() or {}
        flow_active = bool(state.get("flow")) or self.level_bar.isVisible()
        self.quick_frame.setVisible(not flow_active)

    def _commit_focus_text(self) -> None:
        text = self.focus_editor.toPlainText().strip()
        if text:
            self.focusTextEdited.emit(text)

    def _schedule_focus_commit(self) -> None:
        """Debounce keystrokes; the focus-out handler commits the final text."""
        if self._focus_commit_timer is None:
            self._focus_commit_timer = QTimer(self)
            self._focus_commit_timer.setSingleShot(True)
            self._focus_commit_timer.timeout.connect(self._commit_focus_text)
        self._focus_commit_timer.start(300)

    def _cancel_focus(self) -> None:
        # Clear the local snippet so a retry does not keep old recognized text.
        self.focus_editor.clear()
        self.focusCancelRequested.emit()

    def _add_focus_btn(self, label, object_name, signal, key):
        btn = QPushButton(label)
        btn.setObjectName(object_name)
        btn.setFixedHeight(25)
        btn.setEnabled(not self.controller.busy)
        btn.clicked.connect(lambda _checked=False: signal.emit() if not key else signal.emit(key))
        self.strategy_box.addWidget(btn)
        return btn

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
        self._sync_feedback_bar()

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
        self._close_point_menu()
        index = {"ask": 0, "practice": 1, "quiz": 2}.get(name, 0)
        self._tab_index = index
        # Switch the page first, then resize/reposition in one go from the
        # anchor; doing geometry first made Windows briefly clamp the old size
        # against the new bounds and drift the window.
        self.stack.setCurrentIndex(index)
        self._apply_geometry(index)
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

    # -- placement anchor ----------------------------------------------

    def current_anchor(self) -> QPoint:
        """The user's intended top-left (falls back to the current position)."""
        return QPoint(self._anchor) if self._anchor is not None else QPoint(self.pos())

    def anchor_is_manual(self) -> bool:
        return self._anchor_manual

    def set_anchor(self, pos: QPoint, *, manual: bool = False) -> None:
        """Record the anchor and place the card for the current tab/size."""
        self._anchor = QPoint(int(pos.x()), int(pos.y()))
        if manual:
            self._anchor_manual = True
        self._apply_geometry(self._tab_index)

    def is_wide(self) -> bool:
        return self._wide

    def set_wide(self, wide: bool, *, emit: bool = True) -> None:
        """Toggle the side-by-side (wide) mode; geometry follows the current tab."""
        wide = bool(wide)
        if wide == self._wide:
            return
        self._wide = wide
        self._sync_wide_btn()
        self._apply_geometry(self._tab_index)
        if emit:
            self.placementChanged.emit()

    def toggle_wide(self) -> None:
        self.set_wide(not self._wide)

    def dock_side(self) -> str | None:
        return self._dock

    def set_dock(self, side: str | None, *, emit: bool = False) -> None:
        """Pin the card to the ``left``/``right`` edge, or release to free mode."""
        if side not in (None, "left", "right"):
            raise ValueError(f"unsupported dock side: {side!r}")
        if side == self._dock:
            return
        self._dock = side
        self._apply_geometry(self._tab_index)
        if emit:
            self.placementChanged.emit()

    def _sync_wide_btn(self) -> None:
        self.wide_btn.setText("收起对照" if self._wide else "展开对照")
        self.wide_btn.setToolTip(
            "收起对照模式，回到紧凑尺寸" if self._wide else "展开侧边对照模式"
        )

    def _apply_geometry(self, index: int) -> None:
        anchor = self.current_anchor()
        area = screen_available_area(anchor)
        preferred = card_preferred_size(index, wide=self._wide, area=area)
        width, height, pos = fit_card_geometry(anchor, preferred, area, dock=self._dock)
        if self.width() != width or self.height() != height:
            self.setFixedSize(width, height)
        if self.pos() != pos:
            self.move(pos)

    # -- header drag ----------------------------------------------------

    def eventFilter(self, obj, event) -> bool:
        if hasattr(self, "focus_editor") and obj is self.focus_editor and event.type() == QEvent.Type.FocusOut:
            self._commit_focus_text()
        if obj is self.header:
            etype = event.type()
            if etype == QEvent.Type.MouseButtonPress and event.button() == Qt.LeftButton:
                self._begin_header_drag(event.globalPosition().toPoint(), allow_system=event.spontaneous())
                return True
            if etype == QEvent.Type.MouseMove and self._drag_offset is not None:
                if not self._system_move_pending:
                    self._drag_header_to(event.globalPosition().toPoint())
                return True
            if etype == QEvent.Type.MouseButtonRelease and self._drag_offset is not None:
                if not self._system_move_pending:
                    self._drag_header_to(event.globalPosition().toPoint())
                self._finish_header_drag()
                return True
        return super().eventFilter(obj, event)

    def _begin_header_drag(self, global_pos: QPoint, *, allow_system: bool = False) -> None:
        self._drag_gen += 1
        self._drag_offset = global_pos - self.pos()
        self._dragging = True
        self._system_move_pending = False
        self.header.setCursor(Qt.ClosedHandCursor)
        if allow_system:
            handle = self.windowHandle()
            moved = False
            if handle is not None:
                try:
                    moved = bool(handle.startSystemMove())
                except Exception:
                    moved = False
            if moved:
                # On Windows startSystemMove() returns immediately: the native
                # move loop runs in the platform layer afterwards and posts
                # Move events until the button is released. Keep the drag
                # state active until that release arrives (so the card is not
                # hidden by a WindowDeactivate mid-drag, and the anchor is read
                # from the final position on release). The timer is only a
                # safety net in case the release event is ever lost.
                self._system_move_pending = True
                gen = self._drag_gen
                QTimer.singleShot(12000, lambda: self._finish_system_move(gen))

    def _finish_system_move(self, gen: int | None = None) -> None:
        if not self._system_move_pending:
            return
        if gen is not None and gen != self._drag_gen:
            return
        self._system_move_pending = False
        self._finish_header_drag()

    def _drag_header_to(self, global_pos: QPoint) -> None:
        if self._drag_offset is None:
            return
        target = global_pos - self._drag_offset
        area = screen_available_area(global_pos)
        if area is not None:
            target = clamp_card_position(target, self.width(), self.height(), area)
        if target != self.pos():
            self.move(target)

    def _finish_header_drag(self) -> None:
        pos = self.pos()
        area = screen_available_area(pos + QPoint(self.width() // 2, self.height() // 2)) or screen_available_area(pos)
        old_dock = self._dock
        new_dock: str | None = old_dock
        if area is not None:
            clamped = clamp_card_position(pos, self.width(), self.height(), area)
            if clamped != pos:
                self.move(clamped)
                pos = clamped
            left_edge = area.left() + CARD_SNAP_EDGE
            right_edge = area.left() + area.width() - CARD_SNAP_EDGE
            if pos.x() <= left_edge:
                new_dock = "left"
                pos = QPoint(area.left() + CARD_SCREEN_MARGIN, pos.y())
            elif pos.x() + self.width() >= right_edge:
                new_dock = "right"
                pos = QPoint(area.left() + area.width() - self.width() - CARD_SCREEN_MARGIN, pos.y())
            else:
                new_dock = None
            if new_dock != old_dock:
                self._dock = new_dock
                self.move(pos)
        else:
            new_dock = None
            self._dock = None
        self._anchor = QPoint(pos)
        self._anchor_manual = True
        self._drag_offset = None
        self._dragging = False
        self._system_move_pending = False
        self.header.setCursor(Qt.OpenHandCursor)
        self.anchorChanged.emit(QPoint(self._anchor))
        if new_dock != old_dock:
            self.placementChanged.emit()

    def _note_stamp(self, run: dict | None) -> float | None:
        if not run:
            return None
        try:
            return (Path(str(run.get("work_dir") or "")) / "note.md").stat().st_mtime
        except OSError:
            return None

    def set_bank(self, bank) -> None:
        self._bank = bank
        self.update()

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
        self.point_btn.setEnabled(not busy)
        for btn in self.quick_btns:
            btn.setEnabled(not busy)
        self.input.setEnabled(not busy)
        self.refresh_focus_ui()
        self.apply_voice_state()

    def set_voice_partial(self, text: str) -> None:
        """Recorded preview text from the controller; plain text only."""
        self._voice_partial = str(text or "")
        if not self.controller.recording:
            self._voice_partial = ""
            return
        if self._voice_partial:
            self.status_label.setText(_elide(self._voice_partial, 350, self.status_label))

    def apply_voice_state(self) -> None:
        busy = bool(self.controller.busy)
        recording = bool(self.controller.recording)
        voice_busy = bool(self.controller.voice_busy)
        warmup_attr = getattr(self.controller, "voice_warmup", None)
        warmup = warmup_attr() if callable(warmup_attr) else (warmup_attr or {})
        view = card_view(recording=recording, voice_busy=voice_busy, busy=busy,
                         state=getattr(self.controller, "pet_state", ""), warmup=warmup)
        self.voice_btn.setText(view["text"])
        self.voice_btn.setToolTip(view["tip"])
        fit_button_to_text(self.voice_btn)
        self.voice_btn.setEnabled(not busy and not voice_busy)
        self.voice_btn.setProperty("recording", recording)
        self.voice_btn.style().unpolish(self.voice_btn)
        self.voice_btn.style().polish(self.voice_btn)
        if recording:
            text = self._voice_partial or "正在听你说… 停顿 1 秒自动发送。"
            self.status_label.setText(_elide(text, 350, self.status_label))
            return
        self._voice_partial = ""
        if view["status"] and view["idle"]:
            self.status_label.setText(_elide(view["status"], 350, self.status_label))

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
        if label == "这段没懂":
            self.videoFocusRequested.emit()
            return
        self.quickRequested.emit(QUICK_PROMPTS.get(label, label))

    def _show_run_menu(self) -> None:
        point = self.switch_btn.mapToGlobal(QPoint(0, self.switch_btn.height() + 2))
        self.runMenuRequested.emit(point)

    def _build_point_menu(self) -> PointMenuPopup:
        """Custom-drawn popup: auto recognize, screen crop, or word drag.

        Built once and reused; signals are connected exactly once. The card
        keeps the only reference so repeated clicks toggle the same popup
        instead of stacking a second top-level window.
        """
        if self._point_menu is None:
            menu = PointMenuPopup(self)
            menu.autoFocusRequested.connect(self.autoFocusRequested.emit)
            menu.pointRequested.connect(self.pointRequested.emit)
            menu.areaFocusRequested.connect(self.areaFocusRequested.emit)
            menu.closed.connect(self._on_point_menu_closed)
            self._point_menu = menu
        return self._point_menu

    def _show_point_menu(self) -> None:
        menu = self._build_point_menu()
        if menu.isVisible():
            menu.close()
            return
        anchor = self.point_btn.mapToGlobal(QPoint(0, self.point_btn.height() + 2))
        above_anchor = self.point_btn.mapToGlobal(QPoint(0, 0))
        menu.show_at(anchor, above_anchor=above_anchor)

    def _close_point_menu(self) -> None:
        """Close the reused popup if it is currently visible."""
        if self._point_menu is not None and self._point_menu.isVisible():
            self._point_menu.close()

    def _on_point_menu_closed(self) -> None:
        # The reference is kept so the popup can be reopened later; nothing
        # else needs cleanup on close.
        return None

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
            if not self.focus_panel.isHidden():
                self._cancel_focus()
                event.accept()
                return
            self.hideRequested.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.WindowDeactivate and not self._dragging:
            # Opening our own popup deactivates the card; keep it open in
            # that case. Any other deactivation (another app/window) closes
            # the menu with the card. ``activePopupWidget`` may not be set
            # yet at deactivate time, so also check the active window.
            active_popup = QApplication.activePopupWidget()
            active_window = QApplication.activeWindow()
            if active_popup is not self._point_menu and active_window is not self._point_menu:
                self._close_point_menu()
            QTimer.singleShot(0, self.focusLost.emit)
        return super().event(event)

    def hideEvent(self, event) -> None:
        self._close_point_menu()
        super().hideEvent(event)

    def moveEvent(self, event) -> None:
        # A dragged / repositioned card must not leave the popup stranded at
        # the old anchor.
        self._close_point_menu()
        super().moveEvent(event)

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.WindowStateChange and self.isMinimized():
            self._close_point_menu()
        super().changeEvent(event)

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
        self._close_point_menu()
        super().resizeEvent(event)
        if not hasattr(self, "status_label") or not hasattr(self, "eyebrow"):
            return
        self.set_status(self._status_text, self._status_color)
        self.refresh_context()
        if self._tab_index == 1:
            self._fit_practice_statement()
            self._fit_practice_result()