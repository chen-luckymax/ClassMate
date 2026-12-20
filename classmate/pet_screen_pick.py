"""Full-screen region picker for "指哪问": drag a box around anything on screen."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget


class ScreenPickOverlay(QWidget):
    """Translucent top-most overlay; emits the cropped pixmap for OCR.

    ``mode`` is ``region`` (drag a box around a snippet) or ``text`` (drag
    across a text area to read its words). Cross-app real text selection is
    not reliably reachable, so ``text`` degrades to an OCR of the dragged
    region; the overlay copy says so.
    """

    picked = Signal(object)  # QPixmap crop, device-pixel-ratio already normalized
    cancelled = Signal()

    _HINTS = {
        "region": "截图提问｜拖框圈住画面，松手直接发图给小页看图\n不识别文字、不留在待问区 · Esc 取消",
        "text": "划字读取｜拖过一行文字，松手只识别文字\n识别后可改字再问，不发送截图 · Esc 取消",
    }
    _TINTS = {
        "region": QColor(12, 14, 20, 120),
        "text": QColor(16, 42, 78, 104),
    }
    _BORDERS = {
        "region": "#F2A65A",
        "text": "#5AA9F2",
    }

    def __init__(self, mode: str = "region") -> None:
        super().__init__(None)
        self._mode = str(mode or "region")
        if self._mode not in self._HINTS:
            self._mode = "region"
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setCursor(Qt.IBeamCursor if self._mode == "text" else Qt.CrossCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self._backing = None
        self._origin = QPoint()
        self._current = QPoint()
        self._dragging = False

    def start(self) -> bool:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return False
        self.setGeometry(screen.geometry())
        self._backing = screen.grabWindow(0)
        self._origin = QPoint()
        self._current = QPoint()
        self._dragging = False
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.OtherFocusReason)
        return True

    def _selection(self) -> QRect:
        return QRect(self._origin, self._current).normalized()

    def _crop(self, rect: QRect):
        if self._backing is None or rect.width() < 12 or rect.height() < 12:
            return None
        dpr = float(self._backing.devicePixelRatio() or 1.0)
        source = QRect(
            int(round(rect.x() * dpr)),
            int(round(rect.y() * dpr)),
            int(round(rect.width() * dpr)),
            int(round(rect.height() * dpr)),
        ).intersected(self._backing.rect())
        if source.width() < 8 or source.height() < 8:
            return None
        crop = self._backing.copy(source)
        crop.setDevicePixelRatio(1.0)
        return crop

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt API)
        painter = QPainter(self)
        painter.fillRect(self.rect(), self._TINTS.get(self._mode, self._TINTS["region"]))
        rect = self._selection()
        if self._dragging and rect.width() > 2 and rect.height() > 2:
            painter.setCompositionMode(QPainter.CompositionMode_Clear)
            painter.fillRect(rect, Qt.transparent)
            painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
            painter.setPen(QPen(QColor(self._BORDERS.get(self._mode, self._BORDERS["region"])), 2))
            painter.drawRect(rect)
        if not self._dragging:
            painter.setPen(QColor(255, 248, 236, 235))
            font = painter.font()
            font.setPointSize(14)
            font.setBold(True)
            painter.setFont(font)
            painter.drawText(
                self.rect(),
                Qt.AlignHCenter | Qt.AlignTop,
                self._HINTS.get(self._mode, self._HINTS["region"]),
            )

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_Escape:
            self.close()
            self.cancelled.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._origin = event.position().toPoint()
            self._current = self._origin
            self._dragging = True
            self.update()
            event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._dragging:
            self._current = event.position().toPoint()
            self.update()
            event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.LeftButton or not self._dragging:
            return
        self._current = event.position().toPoint()
        self._dragging = False
        rect = self._selection()
        crop = self._crop(rect)
        self.close()
        if crop is not None and not crop.isNull():
            self.picked.emit(crop)
        else:
            self.cancelled.emit()
        event.accept()