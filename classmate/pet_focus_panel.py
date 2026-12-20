"""Focus confirmation panel extras (P6.3 A2 / A3).

Renders the source chip ("来自：…") on top of the pending-focus panel and,
when the backend hands over a ``preview_path`` screenshot, a rounded thumbnail
with a caption. The snippet editor, loading label and cancel button stay in
the card; this widget only owns the source / preview / bottom-note block.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

# Thumbnail width: the spec asks for about 120–160 px.
PREVIEW_MAX_WIDTH = 150
PREVIEW_MAX_HEIGHT = 84
PREVIEW_CAPTION = "来自截图 · 识别到的文字"
IMAGE_PREVIEW_CAPTION = "来自截图 · 原图直接发给小页（不做文字识别）"
BOTTOM_NOTE = "确认后放进对话框，再输入哪里不懂"
TEXT_BOTTOM_NOTE = "只识别文字、不发截图；可直接改字再点下面按钮问"
IMAGE_BOTTOM_NOTE = "已截图发给小页看图"


class FocusSourceBlock(QWidget):
    """Source chip + optional screenshot thumbnail + ready-state bottom note."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("focusSourceBlock")
        self.setFocusPolicy(Qt.NoFocus)

        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(5)

        self.source_chip = QLabel("")
        self.source_chip.setObjectName("sourceChip")
        self.source_chip.setFocusPolicy(Qt.NoFocus)
        self.source_chip.setWordWrap(True)
        self.source_chip.hide()
        col.addWidget(self.source_chip)

        self.preview_row_widget = QWidget()
        preview_row = QHBoxLayout(self.preview_row_widget)
        preview_row.setContentsMargins(0, 0, 0, 0)
        preview_row.setSpacing(8)

        self.preview_image = QLabel("")
        self.preview_image.setObjectName("focusPreview")
        self.preview_image.setFocusPolicy(Qt.NoFocus)
        self.preview_image.setFixedWidth(PREVIEW_MAX_WIDTH)
        self.preview_image.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.preview_image.hide()

        caption_col = QVBoxLayout()
        caption_col.setSpacing(2)
        self.preview_caption = QLabel(PREVIEW_CAPTION)
        self.preview_caption.setObjectName("focusPreviewCaption")
        self.preview_caption.setFocusPolicy(Qt.NoFocus)
        self.preview_caption.setWordWrap(True)
        caption_col.addWidget(self.preview_caption)
        caption_col.addStretch(1)

        preview_row.addWidget(self.preview_image)
        preview_row.addLayout(caption_col, 1)
        self.preview_row_widget.hide()
        self._preview_row_h = 0
        col.addWidget(self.preview_row_widget)

        self.bottom_note = QLabel(BOTTOM_NOTE)
        self.bottom_note.setObjectName("focusBottomNote")
        self.bottom_note.setFocusPolicy(Qt.NoFocus)
        self.bottom_note.hide()
        col.addWidget(self.bottom_note)

    # -- pending state ---------------------------------------------------

    def apply_pending(self, pending: dict | None) -> None:
        """Refresh the block from the controller's pending-focus payload."""
        pending = pending or {}
        image_only = bool(pending.get("image_only"))
        source_kind = str(pending.get("source_kind") or "")
        text_pick = source_kind in {"text", "area_text"}
        self._apply_source_label(pending)
        preview_path = "" if text_pick else str(pending.get("preview_path") or "")
        self._apply_preview(preview_path, image_only=image_only)
        status = str(pending.get("status") or "ready")
        if image_only:
            note = IMAGE_BOTTOM_NOTE
        elif text_pick:
            note = TEXT_BOTTOM_NOTE
        else:
            note = BOTTOM_NOTE
        self.bottom_note.setText(note)
        self.bottom_note.setVisible(bool(pending) and status == "ready")
        self._relayout()

    # -- layout ----------------------------------------------------------

    def _relayout(self) -> None:
        """Reserve an explicit height for the visible children.

        The panel layout cached its size hint while the preview row was still
        hidden; a fixed height keeps the thumbnail from being clipped after
        the screenshot arrives.
        """
        heights: list[int] = []
        if not self.source_chip.isHidden():
            heights.append(self.source_chip.sizeHint().height())
        if not self.preview_row_widget.isHidden():
            heights.append(self._preview_row_h)
        if not self.bottom_note.isHidden():
            heights.append(self.bottom_note.sizeHint().height())
        spacing = self.layout().spacing()
        total = sum(heights) + spacing * max(0, len(heights) - 1)
        self.setFixedHeight(total)
        self.layout().invalidate()
        self.updateGeometry()

    # -- internals --------------------------------------------------------

    def _apply_source_label(self, pending: dict) -> None:
        source_label = str(pending.get("source_label") or "").strip()
        if not source_label:
            # Backend may omit the composed label but still carry section /
            # timecode in the focus context; compose a fallback chip.
            section = str(pending.get("section") or "").strip()
            timecode = str(pending.get("timecode") or "").strip()
            if section or timecode:
                parts = [part for part in (section, timecode) if part]
                source_label = "来自：" + " · ".join(parts)
        if source_label:
            self.source_chip.setText(source_label)
            self.source_chip.show()
        else:
            self.source_chip.hide()

    def _apply_preview(self, preview_path: str, *, image_only: bool = False) -> None:
        pixmap = QPixmap()
        if preview_path:
            try:
                if Path(preview_path).is_file():
                    pixmap = QPixmap(preview_path)
            except OSError:
                pixmap = QPixmap()
        if pixmap.isNull():
            self.preview_image.setPixmap(QPixmap())
            self.preview_image.hide()
            self.preview_row_widget.setFixedHeight(0)
            self.preview_row_widget.hide()
            self._preview_row_h = 0
            return
        scaled = pixmap.scaledToWidth(PREVIEW_MAX_WIDTH, Qt.SmoothTransformation)
        if scaled.height() > PREVIEW_MAX_HEIGHT:
            scaled = pixmap.scaledToHeight(PREVIEW_MAX_HEIGHT, Qt.SmoothTransformation)
        self._preview_row_h = scaled.height()
        self.preview_image.setPixmap(scaled)
        self.preview_image.setFixedHeight(scaled.height())
        self.preview_row_widget.setFixedHeight(scaled.height())
        self.preview_image.updateGeometry()
        self.preview_row_widget.updateGeometry()
        self.preview_image.show()
        self.preview_caption.setText(IMAGE_PREVIEW_CAPTION if image_only else PREVIEW_CAPTION)
        self.preview_caption.show()
        self.preview_row_widget.show()
