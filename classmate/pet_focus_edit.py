"""Multi-line editor for the pending-focus snippet.

The card used to hold the pointed-at text in a single-line ``QLineEdit``, so a
long recognition result was clipped to one line. This widget wraps the snippet
and keeps the old ``text()`` / ``setText()`` call shape that the existing
tests and controller wiring rely on.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import QPlainTextEdit, QSizePolicy, QWidget

# Visible height range for the snippet editor inside the focus panel.
FOCUS_EDIT_MIN_HEIGHT = 64
FOCUS_EDIT_MAX_HEIGHT = 130


class FocusPlainEdit(QPlainTextEdit):
    """Wrapped plain editor with a ``QLineEdit``-compatible small API."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setTabChangesFocus(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.MinimumExpanding)

    # -- QLineEdit-compatible shims -------------------------------------

    def text(self) -> str:
        return self.toPlainText()

    def setText(self, text: str) -> None:
        self.setPlainText(str(text or ""))

    # -- geometry ---------------------------------------------------------

    def natural_height(self) -> int:
        """Document height plus a little frame/viewport slack."""
        document = self.document()
        viewport = self.viewport().width() or self.width()
        if viewport > 0:
            document.setTextWidth(viewport)
        return int(document.size().height()) + 12

    def fit_to_content(self) -> None:
        """Resize to the wrapped text, clamped between the min/max budget."""
        natural = self.natural_height()
        height = max(FOCUS_EDIT_MIN_HEIGHT, min(FOCUS_EDIT_MAX_HEIGHT, natural))
        self.setFixedHeight(height)
