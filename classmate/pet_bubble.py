"""Click-through speech bubble shown above the desktop pet."""

from __future__ import annotations

import math
import re

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

_MAX_TEXT_WIDTH = 204.0
_PAD_X = 13.0
_PAD_Y = 8.0
_TAIL = 8.0
_NO_LINE_START = set("，。！？；：、…～）】》」』”’!?,.;:)")
_NO_LINE_END = set("（【《「『“‘(")
_TRAILING_WORD = re.compile(r"[A-Za-z0-9_+.#/-]+$")


def wrap_bubble_text(text: str, metrics: QFontMetricsF, max_width: float) -> list[str]:
    """Wrap short Chinese/English bubble copy without stranding punctuation."""
    lines: list[str] = []
    current = ""
    for ch in text.replace("\r\n", "\n").replace("\r", "\n"):
        if ch == "\n":
            lines.append(current)
            current = ""
            continue
        if not current:
            current = ch
            continue
        candidate = current + ch
        if metrics.horizontalAdvance(candidate) <= max_width:
            current = candidate
            continue
        if ch in _NO_LINE_START and metrics.horizontalAdvance(candidate) <= max_width * 1.08:
            current = candidate
            continue
        if ch in _NO_LINE_START and len(current) > 1:
            lines.append(current[:-1])
            current = current[-1] + ch
        elif current[-1] in _NO_LINE_END and len(current) > 1:
            lines.append(current[:-1])
            current = current[-1] + ch
        elif ch.isascii() and (ch.isalnum() or ch in "_+.#/-"):
            match = _TRAILING_WORD.search(current)
            head = current[: match.start()] if match else ""
            if match and head:
                lines.append(head)
                current = match.group(0) + ch
            else:
                lines.append(current)
                current = ch
        else:
            lines.append(current)
            current = ch
    if current or not lines:
        lines.append(current)
    return lines


class SpeechBubble(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("课伴气泡")
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowTransparentForInput
            | Qt.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._text = ""
        self._lines: list[str] = []
        self._tail_up = False
        self._last_anchor = QRect()
        self._font = QFont("Microsoft YaHei")
        self._font.setPointSizeF(10.0)
        self._font.setWeight(QFont.DemiBold)
        self.setFont(self._font)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide_bubble)
        self.hide()

    def text(self) -> str:
        return self._text

    def show_for(self, text: str, anchor: QRect, duration_ms: int = 2200) -> None:
        clean = str(text or "").strip()
        if not clean:
            return
        self._text = clean
        self._last_anchor = QRect(anchor)
        self._resize_for_text(clean)
        self._place(anchor)
        self._tail_up = self._computed_tail_up
        self.show()
        self.raise_()
        self._timer.start(max(300, int(duration_ms)))
        self.update()

    def reposition(self, anchor: QRect) -> None:
        if not self._text:
            return
        self._last_anchor = QRect(anchor)
        self._place(anchor)
        self._tail_up = self._computed_tail_up
        self.update()

    def hide_bubble(self) -> None:
        self._timer.stop()
        self.hide()

    def layout_lines(self) -> list[str]:
        return list(self._lines)

    def _resize_for_text(self, text: str) -> None:
        metrics = QFontMetricsF(self._font)
        self._lines = wrap_bubble_text(text, metrics, _MAX_TEXT_WIDTH)
        line_h = max(metrics.lineSpacing(), metrics.height() + 1.0)
        max_line_w = max((metrics.horizontalAdvance(line) for line in self._lines), default=0.0)
        body_w = max(64.0, math.ceil(max(58.0, max_line_w + _PAD_X * 2 + 4.0)))
        body_h = max(34.0, math.ceil(len(self._lines) * line_h + _PAD_Y * 2 + 2.0))
        self.setFixedSize(int(body_w), int(body_h + _TAIL))

    def _place(self, anchor: QRect) -> None:
        screen = QGuiApplication.screenAt(anchor.center()) or QGuiApplication.primaryScreen()
        if screen is None:
            self.move(anchor.center().x() - self.width() // 2, anchor.top() - self.height() - 2)
            self._computed_tail_up = False
            return
        area = screen.availableGeometry()
        x = anchor.center().x() - self.width() // 2
        x = min(max(x, area.left() + 4), max(area.left() + 4, area.right() - self.width() - 4))
        above_y = anchor.top() - self.height() - 2
        tail_up = above_y < area.top() + 4
        y = anchor.bottom() + 3 if tail_up else above_y
        y = min(max(y, area.top() + 4), max(area.top() + 4, area.bottom() - self.height() - 4))
        self._computed_tail_up = tail_up
        self.move(QPoint(int(x), int(y)))

    def paintEvent(self, _event) -> None:
        if not self._text:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        if self._tail_up:
            body = QRectF(1.5, _TAIL + 0.5, w - 3.0, h - _TAIL - 2.0)
            tail = QPainterPath()
            tail.moveTo(w * 0.5 - 6.0, body.top() + 1.0)
            tail.lineTo(w * 0.5, 1.0)
            tail.lineTo(w * 0.5 + 6.0, body.top() + 1.0)
            tail.closeSubpath()
        else:
            body = QRectF(1.5, 1.2, w - 3.0, h - _TAIL - 2.2)
            tail = QPainterPath()
            tail.moveTo(w * 0.5 - 6.0, body.bottom() - 1.0)
            tail.lineTo(w * 0.5, h - 1.0)
            tail.lineTo(w * 0.5 + 6.0, body.bottom() - 1.0)
            tail.closeSubpath()
        body_path = QPainterPath()
        body_path.addRoundedRect(body, 14.0, 14.0)
        shape = body_path.united(tail)
        painter.save()
        painter.translate(0.0, 2.0)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(60, 40, 22, 30))
        painter.drawPath(shape)
        painter.restore()
        painter.setBrush(QColor("#FFFBF4"))
        painter.setPen(QPen(QColor("#E5B79D"), 1.4))
        painter.drawPath(shape)
        painter.setPen(QColor("#4A382D"))
        painter.setFont(self._font)
        metrics = QFontMetricsF(self._font)
        line_h = max(metrics.lineSpacing(), metrics.height() + 1.0)
        lines = self._lines or wrap_bubble_text(self._text, metrics, _MAX_TEXT_WIDTH)
        block_h = len(lines) * line_h
        top = body.center().y() - block_h / 2.0
        for index, line in enumerate(lines):
            row = QRectF(body.left() + _PAD_X, top + index * line_h, body.width() - _PAD_X * 2, line_h)
            painter.drawText(row, int(Qt.AlignCenter), line)