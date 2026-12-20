"""Window/stage geometry for the floating pet.

The window is deliberately larger than the artwork stage: jump, hover, spin,
rim glow and shadow all extend outside the flat sprite box. Keeping a little
transparent headroom prevents the top of the hair from being clipped by the
window edge (which read as a faint rectangular boundary on screen).
"""

from __future__ import annotations

STAGE_RATIO = 0.74
BOTTOM_GAP_RATIO = 0.03


def window_size_for_sprite(sprite_size: int) -> int:
    """Physical transparent window side length for a requested sprite size."""
    px = max(1, int(sprite_size))
    return max(1, int(round(px / STAGE_RATIO)))


def stage_rect(window_w: float, window_h: float) -> tuple[float, float, float, float]:
    """Return ``(left, top, width, height)`` of the sprite stage inside the window."""
    w = max(1.0, float(window_w))
    h = max(1.0, float(window_h))
    side = min(w, h) * STAGE_RATIO
    left = (w - side) * 0.5
    bottom_gap = h * BOTTOM_GAP_RATIO
    top = h - side - bottom_gap
    return (left, top, side, side)