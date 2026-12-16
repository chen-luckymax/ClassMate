"""Compact ask card for the desktop pet (course context, chat, typing, voice)."""

from __future__ import annotations

import html
import re

from PySide6.QtCore import QPoint, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from .pet_animations import CONTROLLER_ACTION_MAP, get_action
from .pet_controller import QUICK_PROMPTS, PetController
from .pet_render import shared_bank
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

    def __init__(self, controller: PetController) -> None:
        super().__init__()
        self.controller = controller
        self._bank = shared_bank()
        self._status_text = ""
        self.setWindowTitle("课伴")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFixedSize(412, 568)
        self._build()
        self._apply_style()
        controller.contextChanged.connect(self.refresh_context)
        controller.conversationChanged.connect(self.refresh_conversation)
        controller.statusChanged.connect(self.set_status)
        controller.stateChanged.connect(self.set_state)
        controller.voiceChanged.connect(self.apply_voice_state)
        controller.contextChanged.connect(self.refresh_conversation)
        self.refresh_context()
        self.refresh_conversation()
        self.set_status(controller.status)
        self.set_state(controller.pet_state)
        self.apply_voice_state()
        self.apply_busy_state()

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
        layout.setContentsMargins(18, 13, 18, 13)
        layout.setSpacing(9)
        layout.addLayout(self._build_header())
        layout.addWidget(self._build_context())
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
        self.status_label = QLabel("")
        self.status_label.setObjectName("status")
        layout.addWidget(self.status_label)
        layout.addLayout(self._build_input_row())
        hint = QLabel("小页只看你当前这一段字幕 · Esc 收起")
        hint.setObjectName("hint")
        layout.addWidget(hint)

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
        self.send_btn.setFixedHeight(38)
        self.voice_btn.setFixedHeight(38)
        self.input.setFixedHeight(38)

    # -- updates --------------------------------------------------------

    def refresh_context(self) -> None:
        context = self.controller.context_payload()
        self.eyebrow.setText(str(context.get("eyebrow") or ""))
        self.course_label.setText(str(context.get("course") or ""))
        self.course_label.setToolTip(str(context.get("course") or ""))
        self.meta_label.setText(_elide(str(context.get("meta") or ""), 345, self.meta_label))
        self.meta_label.setToolTip(str(context.get("meta") or ""))
        self.time_chip.setText(str(context.get("time") or "00:00"))

    def refresh_conversation(self) -> None:
        self.chat.setHtml(build_chat_html(self.controller))
        QTimer.singleShot(0, self._scroll_bottom)
        self.apply_busy_state()

    def _scroll_bottom(self) -> None:
        bar = self.chat.verticalScrollBar()
        bar.setValue(bar.maximum())

    def set_status(self, text: str) -> None:
        self._status_text = str(text or "")
        self.status_label.setToolTip(self._status_text)
        self.status_label.setText(_elide(self._status_text, 350, self.status_label))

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
        self.set_status(self.controller.status)
        self.set_state(self.controller.pet_state)
        self.apply_voice_state()
        QTimer.singleShot(30, lambda: self.input.setFocus())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.set_status(self._status_text)
        self.refresh_context()