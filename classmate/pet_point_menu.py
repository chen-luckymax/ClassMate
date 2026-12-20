"""Custom-drawn popup for the "指哪问" entry menu (P6.3 A1).

Replaces the native ``QMenu`` with a warm rounded card that matches the ask-card
style. Every row shows an icon, a bold title and a one-line gray subtitle;
hover / press gives a soft highlight, and Up / Down / Enter / Esc navigate
without touching a real mouse or injecting real keyboard input.

The popup re-emits the three existing card signals:
``autoFocusRequested`` / ``pointRequested`` / ``areaFocusRequested``.
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

# Row descriptors: (icon, title, subtitle, signal key).
POINT_MENU_ITEMS: tuple[tuple[str, str, str, str], ...] = (
    ("🔍", "自动识别当前内容", "读字幕和当前笔记，不用框选", "auto"),
    ("🖼️", "截图/框选屏幕", "圈出屏幕上想看的区域", "point"),
    ("✍️", "划字读取文字", "在文字上划一下读取内容", "area"),
)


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
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setObjectName("pointMenu")
        self.setFocusPolicy(Qt.StrongFocus)

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(22)
        shadow.setOffset(0, 6)
        shadow.setColor(QColor(55, 34, 18, 52))
        self.setGraphicsEffect(shadow)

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

    def show_at(self, global_pos: QPoint) -> None:
        """Size to content, anchor at ``global_pos`` and take keyboard focus."""
        self.adjustSize()
        self.move(global_pos)
        self.show()
        self.setFocus()
        self._highlight(0)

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
