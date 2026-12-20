"""Large zoom editor for the practice code box.

The small card code row only shows a few lines; this dialog opens a big
monospace editing surface. Whatever is typed here flows back to the card's
``practice_code`` and the per-question draft on close, so closing the zoom view
never drops an in-progress edit.
"""

from __future__ import annotations

from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

ZOOM_MIN_SIZE = (720, 520)
ZOOM_SIZE = (900, 650)


class CodeZoomDialog(QDialog):
    """Full-height code editor opened from the practice card's zoom button."""

    def __init__(
        self,
        code: str,
        parent: QWidget | None = None,
        *,
        title: str = "放大写代码",
        wrap: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setObjectName("codeZoomDialog")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        self.editor = QPlainTextEdit()
        self.editor.setObjectName("practiceCodeZoom")
        font = QFont("Consolas")
        font.setStyleHint(QFont.Monospace)
        font.setPointSize(11)
        self.editor.setFont(font)
        self.editor.setTabStopDistance(32)
        self.editor.setLineWrapMode(
            QPlainTextEdit.WidgetWidth if wrap else QPlainTextEdit.NoWrap
        )
        self.editor.setPlainText(str(code or ""))
        layout.addWidget(self.editor, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("完成")
        buttons.button(QDialogButtonBox.Cancel).setText("关闭")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.resize(*ZOOM_SIZE)
        self.setMinimumSize(*ZOOM_MIN_SIZE)

    def code(self) -> str:
        return self.editor.toPlainText()
