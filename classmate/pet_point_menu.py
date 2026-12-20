"""Custom-drawn popup for the "指哪问" entry menu (P6.3 A1 / P0-1).

Replaces the native ``QMenu`` with a warm rounded card that matches the ask-card
style. Every row shows an icon, a bold title and a one-line gray subtitle;
hover / press gives a soft highlight, and Up / Down / Enter / Esc navigate
without touching a real mouse or injecting real keyboard input.

The popup re-emits the three existing card signals:
``autoFocusRequested`` / ``pointRequested`` / ``areaFocusRequested``.

P0-1 notes
----------
- The popup is owned by ``AskCard`` as a single reused instance: repeated
  clicks toggle it instead of stacking a second top-level window.
- The background is an opaque solid fill. The old combination of
  ``WA_TranslucentBackground`` plus a ``QGraphicsDropShadowEffect`` does not
  composite reliably on Windows (corners/edges render semi-transparent), so
  the shadow effect and the translucent attribute are gone; the card and its
  rounded border are painted directly in ``paintEvent``.
- Geometry is clamped to the available screen geometry of the screen holding
  the anchor; near the bottom edge the popup flips above the button.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent, QMouseEvent, QPainter, QPaintEvent, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

# Row descriptors: (icon, title, subtitle, signal key).
POINT_MENU_ITEMS: tuple[tuple[str, str, str, str], ...] = (
    ("⏱️", "识别当前播放位置", "按课堂播放进度定位字幕/笔记，不读桌面", "auto"),
    ("🖼️", "框选屏幕提问", "框出任意区域，把截图原图发给小页看图分析", "point"),
    ("✍️", "划字读取文字", "拖选屏幕上的文字区域，识别成可问的文字", "area"),
)

MENU_BG = "#FFFBF4"
MENU_BORDER = "#E8DAC8"
MENU_RADIUS = 16


class _PointRow(QFrame):
    """One selectable menu row: icon + title + subtitle."""

    clicked = Signal(int)

    def __init__(self, index: int, icon: str, title: str, subtitle: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("pointRow")
        self._index = index
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(9)

        icon_label = QLabel(icon)
        icon_label.setObjectName("pointIcon")
        icon_label.setFocusPolicy(Qt.NoFocus)

        text_col = QVBoxLayout()
        text_col.setSpacing(1)
        title_label = QLabel(title)
        title_label.setObjectName("pointTitle")
        title_label.setFocusPolicy(Qt.NoFocus)
        subtitle_label = QLabel(subtitle)
        subtitle_label.setObjectName("pointSubtitle")
        subtitle_label.setFocusPolicy(Qt.NoFocus)
        text_col.addWidget(title_label)
        text_col.addWidget(subtitle_label)

        layout.addWidget(icon_label)
        layout.addLayout(text_col, 1)

        # Children must not swallow the row's mouse events.
        for child in (icon_label, title_label, subtitle_label):
            child.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    # -- state -----------------------------------------------------------

    def set_active(self, active: bool) -> None:
        self.setProperty("current", active)
        self._refresh_style()

    def enterEvent(self, event: QMouseEvent) -> None:
        self.setProperty("hover", True)
        self._refresh_style()
        super().enterEvent(event)

    def leaveEvent(self, event: QMouseEvent) -> None:
        self.setProperty("hover", False)
        self.setProperty("pressed", False)
        self._refresh_style()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.LeftButton:
            self.setProperty("pressed", True)
            self._refresh_style()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.LeftButton:
            self.setProperty("pressed", False)
            self._refresh_style()
            self.clicked.emit(self._index)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _refresh_style(self) -> None:
        self.style().unpolish(self)
        self.style().polish(self)


class _PointMenuAction:
    """Lightweight action wrapper matching the ``QAction`` API the flow test uses."""

    def __init__(self, title: str, trigger_fn: Any) -> None:
        self._title = title
        self._trigger_fn = trigger_fn

    def text(self) -> str:
        return self._title

    def trigger(self) -> None:
        self._trigger_fn()


class PointMenuPopup(QFrame):
    """Warm card popup with three focus-entry choices and keyboard nav."""

    autoFocusRequested = Signal()
    pointRequested = Signal()
    areaFocusRequested = Signal()
    closed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(Qt.Popup | Qt.FramelessWindowHint | Qt.Tool)
        # Opaque native window: no WA_TranslucentBackground, no drop shadow
        # effect (that combo renders semi-transparent on Windows).
        self.setObjectName("pointMenu")
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAutoFillBackground(True)
        palette = self.palette()
        palette.setColor(QPalette.Window, QColor(MENU_BG))
        palette.setColor(QPalette.WindowText, QColor("#33271F"))
        self.setPalette(palette)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)

        self._current = 0
        self._rows: list[_PointRow] = []
        self._actions: list[_PointMenuAction] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(4)
        for index, (icon, title, subtitle, _key) in enumerate(POINT_MENU_ITEMS):
            row = _PointRow(index, icon, title, subtitle, self)
            row.clicked.connect(self._on_row_clicked)
            layout.addWidget(row)
            self._rows.append(row)
            self._actions.append(_PointMenuAction(title, lambda i=index: self._trigger(i)))

    # -- public API ------------------------------------------------------

    def actions(self) -> list[_PointMenuAction]:
        """Row actions in display order; compatible with the flow test."""
        return list(self._actions)

    def items(self) -> list[dict[str, str]]:
        """Test-friendly descriptors: icon / title / subtitle per row."""
        return [
            {"icon": icon, "title": title, "subtitle": subtitle}
            for icon, title, subtitle, _key in POINT_MENU_ITEMS
        ]

    def current_index(self) -> int:
        return self._current

    def set_current_index(self, index: int) -> None:
        self._highlight(index)

    def show_at(
        self,
        anchor: QPoint,
        *,
        above_anchor: QPoint | None = None,
        area: QRect | None = None,
    ) -> None:
        """Size to content, anchor at ``anchor`` and take keyboard focus.

        The popup is clamped to ``area`` (the available screen geometry).
        When it does not fit below the anchor and ``above_anchor`` is given,
        it flips above the button.
        """
        self.adjustSize()
        width, height = self.width(), self.height()
        if area is None:
            screen = QApplication.screenAt(anchor) or QApplication.primaryScreen()
            area = screen.availableGeometry() if screen is not None else None

        x, y = int(anchor.x()), int(anchor.y())
        if area is not None:
            if x + width > area.right():
                x = area.right() - width
            if x < area.left():
                x = area.left()
            if y + height > area.bottom() and above_anchor is not None:
                y = int(above_anchor.y()) - height - 2
            if y + height > area.bottom():
                y = area.bottom() - height
            if y < area.top():
                y = area.top()

        self.move(x, y)
        self.show()
        self.setFocus()
        self._highlight(0)

    # -- painting --------------------------------------------------------

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(QColor(MENU_BORDER))
        painter.setBrush(QColor(MENU_BG))
        painter.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), MENU_RADIUS, MENU_RADIUS)
        painter.end()

    # -- keyboard --------------------------------------------------------

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key == Qt.Key_Up:
            self._move(-1)
            event.accept()
            return
        if key == Qt.Key_Down:
            self._move(1)
            event.accept()
            return
        if key in (Qt.Key_Return, Qt.Key_Enter):
            self._trigger(self._current)
            event.accept()
            return
        if key == Qt.Key_Escape:
            self.close()
            event.accept()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event: QMouseEvent) -> None:
        self.closed.emit()
        super().closeEvent(event)
        # Hand focus back to the card after the popup closes.
        parent = self.parentWidget()
        if parent is not None:
            parent.activateWindow()

    # -- internals -------------------------------------------------------

    def _move(self, step: int) -> None:
        count = len(self._rows)
        if count == 0:
            return
        self._highlight((self._current + step) % count)

    def _highlight(self, index: int) -> None:
        self._current = index
        for row in self._rows:
            row.set_active(row._index == index)  # noqa: SLF001

    def _on_row_clicked(self, index: int) -> None:
        self._highlight(index)
        self._trigger(index)

    def _trigger(self, index: int) -> None:
        signals = (self.autoFocusRequested, self.pointRequested, self.areaFocusRequested)
        if 0 <= index < len(signals):
            signals[index].emit()
        self.close()
