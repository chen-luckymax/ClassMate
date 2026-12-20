from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from classmate.pet_animations import ACTIONS, compute_pose
from classmate.pet_effects import draw_effects
from classmate.pet_render import SpriteBank, draw_character
from classmate.pet_stage import stage_rect, window_size_for_sprite


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication(["pytest-pet-stage"])
    yield app


def _edge_alpha_max(key: str, t: float, *, hover: bool = False) -> dict[str, int]:
    from dataclasses import replace

    spec = ACTIONS[key]
    frame = compute_pose(key, t, loop=True)
    if hover:
        frame = replace(
            frame,
            scale_x=frame.scale_x * 1.035,
            scale_y=frame.scale_y * 1.035,
            rotation=frame.rotation + 2.5,
            dy=frame.dy - 0.012,
            yaw=frame.yaw + 8.5,
            pitch=frame.pitch - 5.5,
            glow=min(1.0, frame.glow + 0.16),
        )
    window_px = window_size_for_sprite(136)
    left, top, side, _ = stage_rect(window_px, window_px)
    img = QImage(window_px, window_px, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    p.translate(left, top)
    bank = SpriteBank()
    draw_character(p, side, side, frame, bank)
    draw_effects(p, side, side, key, t, spec.duration)
    p.end()

    def row_max(y: int) -> int:
        return max(img.pixelColor(x, y).alpha() for x in range(window_px))

    def col_max(x: int) -> int:
        return max(img.pixelColor(x, y).alpha() for y in range(window_px))

    return {
        "top": max(row_max(0), row_max(1)),
        "bottom": max(row_max(window_px - 1), row_max(window_px - 2)),
        "left": max(col_max(0), col_max(1)),
        "right": max(col_max(window_px - 1), col_max(window_px - 2)),
    }


def test_stage_geometry_leaves_headroom_and_keeps_sprite_size():
    for size in (96, 112, 136, 168):
        window_px = window_size_for_sprite(size)
        left, top, side, height = stage_rect(window_px, window_px)
        assert window_px > size
        assert abs(side - size) <= 1.0
        assert abs(height - side) <= 1e-6
        assert left >= 0 and top >= 0
        assert left + side <= window_px + 1e-6
        assert top + height <= window_px + 1e-6


def test_every_action_and_hover_stays_inside_window_edges(qapp):
    """No art/effect pixels may touch the window border (that was the faint box)."""
    worst: dict[str, tuple[str, int]] = {edge: ("", 0) for edge in ("top", "bottom", "left", "right")}
    for key, spec in ACTIONS.items():
        if key in {"idle", "drag"}:
            continue
        for frac in (0.0, 0.1, 0.12, 0.2, 0.25, 0.33, 0.35, 0.5, 0.67, 0.7, 0.9, 0.999):
            edge = _edge_alpha_max(key, spec.duration * frac)
            for name, value in edge.items():
                if value > worst[name][1]:
                    worst[name] = (f"{key}@{frac:.2f}", value)
        if key in {"jump", "bounce", "spin"}:
            edge = _edge_alpha_max(key, spec.duration * 0.5, hover=True)
            for name, value in edge.items():
                if value > worst[name][1]:
                    worst[name] = (f"{key}@hover", value)
    # Small antialias samples (<8/255) are invisible; a clipped hard edge is opaque.
    for edge, (label, value) in worst.items():
        assert value < 8, f"{edge} edge clipped by {label}: alpha={value}"


def test_pose_crossfade_keeps_headroom_above_stage(qapp):
    """Jump/bounce cross-fades must not clip at the stage top edge.

    Regression: the scratch QImage used for cross-fading was only stage-sized,
    so raised poses were cut along a horizontal line above the head while the
    fade was active (which looked like a flickering top border).
    """
    from classmate.pet_animations import PoseFrame

    window_px = window_size_for_sprite(136)
    left, top, side, _ = stage_rect(window_px, window_px)
    bank = SpriteBank()
    # Apex of a click-bounce / jump: lifted and stretched with the raised-arms
    # pose cross-fading from idle.
    frame = PoseFrame(
        pose="jump_alt",
        prev_pose="idle",
        blend=0.5,
        dy=-0.15,
        scale_x=1.03,
        scale_y=1.05,
        glow=0.6,
    )
    img = QImage(window_px, window_px, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.translate(left, top)
    draw_character(p, side, side, frame, bank)
    p.end()

    def alpha_at(x: int, y: int) -> int:
        return img.pixelColor(x, y).alpha()

    # Cross-fade pixels must spill into the transparent headroom above stage.
    above_rows = range(max(0, int(top) - 10), max(0, int(top) - 1))
    assert max(alpha_at(x, y) for y in above_rows for x in range(window_px)) > 80

    # And the artwork still must not touch the window border (hard cut on DWM).
    border = max(
        max(alpha_at(x, 0) for x in range(window_px)),
        max(alpha_at(x, window_px - 1) for x in range(window_px)),
        max(alpha_at(0, y) for y in range(window_px)),
        max(alpha_at(window_px - 1, y) for y in range(window_px)),
    )
    assert border < 8
def test_horizontal_extremes_never_touch_left_or_right_window_edges(qapp):
    """Left/right margins hold even under max dx/yaw/rotation and crossfade."""
    from dataclasses import replace
    from classmate.pet_animations import PoseFrame

    window_px = window_size_for_sprite(136)
    left, top, side, _ = stage_rect(window_px, window_px)
    bank = SpriteBank()
    base = PoseFrame(pose="jump_alt", prev_pose="idle", blend=0.5)
    cases = []
    for dx in (-0.06, 0.06):
        for rot in (-12.0, 12.0):
            for yaw in (-32.0, 32.0):
                cases.append(replace(base, dx=dx, dy=-0.16, rotation=rot, yaw=yaw, scale_x=1.06, scale_y=1.06))
                cases.append(replace(base, dx=dx, dy=-0.16, rotation=rot, yaw=yaw, scale_x=1.06, scale_y=1.06, prev_pose="", blend=1.0))
    for frame in cases:
        img = QImage(window_px, window_px, QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.translate(left, top)
        draw_character(p, side, side, frame, bank)
        p.end()
        left_edge = max(max(img.pixelColor(x, y).alpha() for y in range(window_px)) for x in (0, 1))
        right_edge = max(max(img.pixelColor(x, y).alpha() for y in range(window_px)) for x in (window_px - 2, window_px - 1))
        assert left_edge < 8 and right_edge < 8, (frame.dx, frame.rotation, frame.prev_pose, left_edge, right_edge)
