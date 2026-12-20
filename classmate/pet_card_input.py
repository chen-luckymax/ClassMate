"""Auto-fit helpers for the ask-card input row buttons.

Fixed narrow widths clipped Chinese labels ("指哪问", "识别中…", "发送") once
the QSS side padding was added. Buttons size to their own font metrics plus
the declared padding/border instead of a hard-coded pixel width, so the label
stays complete at both the default 432 card width and the narrow 360 floor.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton, QWidget


def elide_text(text: str, width: int, widget: QWidget) -> str:
    metrics = widget.fontMetrics()
    return metrics.elidedText(str(text or ""), Qt.ElideRight, max(40, width))

# Side padding (px) per objectName, matching the QSS in ``pet_card._apply_style``.
_BUTTON_SIDE_PADDING = {"point": 4, "voice": 10, "primary": 12}
_BUTTON_BORDER = {"point": 1, "voice": 1, "primary": 0}
_BUTTON_MIN_WIDTH = {"point": 56, "voice": 56, "primary": 48}
_MAX_WIDTH = 16777215


def expected_width(
    button: QPushButton,
    text: str,
    *,
    side_padding: int | None = None,
    border: int | None = None,
    min_width: int | None = None,
) -> int:
    """Natural pixel width for ``text`` on ``button`` (metrics + padding + border)."""
    fm = button.fontMetrics()
    pad = side_padding if side_padding is not None else _BUTTON_SIDE_PADDING.get(button.objectName(), 8)
    bd = border if border is not None else _BUTTON_BORDER.get(button.objectName(), 1)
    base = min_width if min_width is not None else _BUTTON_MIN_WIDTH.get(button.objectName(), 0)
    return max(base, fm.horizontalAdvance(text) + pad * 2 + bd * 2)


def fit_button_to_text(
    button: QPushButton,
    *,
    side_padding: int | None = None,
    border: int | None = None,
    min_width: int | None = None,
) -> int:
    """Release any fixed width and size ``button`` to its label's natural width.

    Returns the chosen width. Called after the label changes (voice state) so
    a longer label can never be clipped by a stale fixed width.
    """
    width = expected_width(
        button,
        button.text(),
        side_padding=side_padding,
        border=border,
        min_width=min_width,
    )
    button.setMinimumWidth(width)
    button.setMaximumWidth(_MAX_WIDTH)
    button.updateGeometry()
    return width
