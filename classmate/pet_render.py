"""Sprite cache and character painter for the Qt desktop pet."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap, QRadialGradient

from .pet_animations import ACTIONS, POSE_ACTION_MAP, SPRITE_FILES, PoseFrame, resolve_state_action

ASSET_DIR = Path(__file__).resolve().parents[1] / "assets" / "pet"


class SpriteBank:
    """Lazily loads and caches the transparent 512px pose artworks."""

    def __init__(self, asset_dir: Path | str = ASSET_DIR) -> None:
        self.asset_dir = Path(asset_dir)
        self._cache: dict[str, QPixmap] = {}

    def pixmap(self, pose: str) -> QPixmap:
        key = pose if pose in SPRITE_FILES else "idle"
        pix = self._cache.get(key)
        if pix is None:
            path = self.asset_dir / SPRITE_FILES[key]
            pix = QPixmap(str(path))
            if pix.isNull() and key != "idle":
                return self.pixmap("idle")
            self._cache[key] = pix
        return pix

    def preload(self) -> None:
        for pose in SPRITE_FILES:
            self.pixmap(pose)


_SHARED: SpriteBank | None = None


def shared_bank() -> SpriteBank:
    global _SHARED
    if _SHARED is None:
        _SHARED = SpriteBank()
    return _SHARED


def reset_shared_bank() -> None:
    """Testing helper so asset swaps never serve a stale cache."""
    global _SHARED
    _SHARED = None


def load_sprite(state: str) -> QPixmap:
    """Return the pose artwork for a pose name or controller state."""
    text = str(state or "idle")
    if text in SPRITE_FILES:
        return shared_bank().pixmap(text)
    action = resolve_state_action(text)
    spec = ACTIONS.get(action)
    pose = spec.pose if spec is not None else "idle"
    if pose not in SPRITE_FILES:
        pose = POSE_ACTION_MAP.get(text, "idle")
    return shared_bank().pixmap(pose)


def draw_shadow(painter: QPainter, w: float, h: float, strength: float) -> None:
    painter.save()
    painter.setPen(Qt.NoPen)
    painter.translate(w * 0.5, h * 0.915)
    painter.scale(1.0, 0.30)
    grad = QRadialGradient(0.0, 0.0, max(1.0, w * 0.24))
    alpha = max(0, min(255, int(44 * max(0.0, min(1.0, strength)))))
    grad.setColorAt(0.0, QColor(74, 52, 35, alpha))
    grad.setColorAt(0.65, QColor(74, 52, 35, int(alpha * 0.35)))
    grad.setColorAt(1.0, QColor(74, 52, 35, 0))
    painter.setBrush(grad)
    painter.drawEllipse(QPointF(0.0, 0.0), w * 0.24, w * 0.24)
    painter.restore()


def draw_character(
    painter: QPainter,
    w: float,
    h: float,
    frame: PoseFrame,
    bank: SpriteBank,
) -> None:
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
    draw_shadow(painter, w, h, frame.shadow)
    pix = bank.pixmap(frame.pose)
    if pix.isNull():
        return
    painter.save()
    painter.translate(w * 0.5 + frame.dx * w, h * 0.5 + frame.dy * h)
    painter.rotate(frame.rotation)
    sx = frame.scale_x * (-1.0 if frame.mirror else 1.0)
    painter.scale(sx, frame.scale_y)
    target = QRectF(-w * 0.5, -h * 0.5, w, h)
    painter.drawPixmap(target, pix, QRectF(pix.rect()))
    painter.restore()