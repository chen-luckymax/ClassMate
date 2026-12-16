"""Click-through speech bubble shown above the desktop pet."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

_MAX_TEXT_WIDTH = 196
_TAIL = 8


class SpeechBubble(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("课伴气泡")
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowTransparentForInput
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._text = ""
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

    def _resize_for_text(self, text: str) -> None:
        metrics = QFontMetricsF(self._font)
        bounds = metrics.boundingRect(
            QRectF(0.0, 0.0, _MAX_TEXT_WIDTH, 400.0),
            int(Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignVCenter),
            text,
        )
        body_w = max(58, min(226, int(bounds.width()) + 26))
        body_h = max(34, int(bounds.height()) + 18)
        self.setFixedSize(body_w, body_h + _TAIL)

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
        text_rect = body.adjusted(12.0, 6.0, -12.0, -6.0)
        painter.drawText(
            text_rect,
            int(Qt.TextWordWrap | Qt.AlignCenter),
            self._text,
        )