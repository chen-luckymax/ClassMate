"""2.5D sprite cache and character painter for the Qt desktop pet.

The artwork stays hand-drawn 2D, but each pose gets a cached lighting pass
(warm key light, cool bounce and highlight band) plus a 1-2px silhouette rim.
Rendering adds a perspective yaw/pitch homography so hover, spin and drag feel
like a small physical figurine instead of a flat sticker.
"""

from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QImage,
    QLinearGradient,
    QPainter,
    QPixmap,
    QRadialGradient,
    QTransform,
)

from .pet_animations import (
    ACTIONS,
    FOOT_ANCHOR_Y,
    IMAGE_FILES,
    POSE_ACTION_MAP,
    SPRITE_FILES,
    PoseFrame,
    resolve_state_action,
)
from .pet_rig import RigAssets, RigVisual, draw_rig_character, resolve_rig_visual

ASSET_DIR = Path(__file__).resolve().parents[1] / "assets" / "pet"


class SpriteBank:
    """Lazily loads and caches the transparent 512px pose artworks."""

    def __init__(
        self,
        asset_dir: Path | str = ASSET_DIR,
        image_files: dict[str, str] | None = None,
        rig: RigAssets | None = None,
    ) -> None:
        self.asset_dir = Path(asset_dir)
        self.images = dict(IMAGE_FILES if image_files is None else image_files)
        self.rig = rig
        self._cache: dict[str, QPixmap] = {}
        self._lit: dict[str, QPixmap] = {}
        self._rim: dict[str, QPixmap] = {}
        self._sheen: dict[str, QPixmap] = {}

    def _key(self, pose: str) -> str:
        if pose in self.images or self.rig is not None:
            return pose
        return "idle"

    def pixmap(self, pose: str) -> QPixmap:
        key = self._key(pose)
        if self.rig is not None and key not in self.images:
            return self.rig.preview_pixmap(key)
        pix = self._cache.get(key)
        if pix is None:
            path = self.asset_dir / self.images[key]
            pix = QPixmap(str(path))
            if pix.isNull() and key != "idle":
                return self.pixmap("idle")
            self._cache[key] = pix
        return pix

    def lit(self, pose: str) -> QPixmap:
        """Sprite with a subtle baked warm/cool volumetric light pass."""
        key = self._key(pose)
        cached = self._lit.get(key)
        if cached is not None:
            return cached
        base = self.pixmap(key)
        if base.isNull():
            return base
        out = QPixmap(base.size())
        out.fill(Qt.transparent)
        p = QPainter(out)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.drawPixmap(0, 0, base)
        p.setCompositionMode(QPainter.CompositionMode_SourceAtop)
        w, h = float(base.width()), float(base.height())
        warm = QLinearGradient(0.0, 0.0, w * 0.92, h * 0.88)
        warm.setColorAt(0.0, QColor(255, 247, 222, 62))
        warm.setColorAt(0.36, QColor(255, 247, 222, 20))
        warm.setColorAt(0.68, QColor(255, 247, 222, 0))
        warm.setColorAt(1.0, QColor(255, 247, 222, 0))
        p.fillRect(out.rect(), warm)
        cool = QLinearGradient(w * 0.16, h * 0.12, w, h)
        cool.setColorAt(0.0, QColor(54, 42, 72, 0))
        cool.setColorAt(0.55, QColor(54, 42, 72, 0))
        cool.setColorAt(1.0, QColor(54, 42, 72, 48))
        p.fillRect(out.rect(), cool)
        bounce = QLinearGradient(0.0, h, w * 0.45, h * 0.58)
        bounce.setColorAt(0.0, QColor(255, 202, 148, 26))
        bounce.setColorAt(1.0, QColor(255, 202, 148, 0))
        p.fillRect(out.rect(), bounce)
        p.end()
        self._lit[key] = out
        return out

    def rim(self, pose: str) -> QPixmap:
        """Warm silhouette used as a thin backlight rim behind the sprite."""
        key = self._key(pose)
        cached = self._rim.get(key)
        if cached is not None:
            return cached
        base = self.pixmap(key)
        if base.isNull():
            return base
        out = QPixmap(base.size())
        out.fill(Qt.transparent)
        p = QPainter(out)
        p.drawPixmap(0, 0, base)
        p.setCompositionMode(QPainter.CompositionMode_SourceIn)
        p.fillRect(out.rect(), QColor(255, 243, 207, 255))
        p.end()
        self._rim[key] = out
        return out

    def sheen(self, pose: str) -> QPixmap:
        """Soft diagonal specular band clipped to the sprite alpha."""
        key = self._key(pose)
        cached = self._sheen.get(key)
        if cached is not None:
            return cached
        base = self.pixmap(key)
        if base.isNull():
            return base
        out = QPixmap(base.size())
        out.fill(Qt.transparent)
        w, h = float(base.width()), float(base.height())
        p = QPainter(out)
        band = QLinearGradient(0.0, 0.0, w, h * 0.95)
        band.setColorAt(0.0, QColor(255, 255, 255, 0))
        band.setColorAt(0.42, QColor(255, 252, 240, 0))
        band.setColorAt(0.50, QColor(255, 252, 240, 118))
        band.setColorAt(0.58, QColor(255, 252, 240, 0))
        band.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillRect(out.rect(), band)
        p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        p.drawPixmap(0, 0, base)
        p.end()
        self._sheen[key] = out
        return out

    def preload(self) -> None:
        for pose in self.images:
            self.pixmap(pose)


_SHARED: SpriteBank | None = None


def shared_bank() -> SpriteBank:
    global _SHARED
    if _SHARED is None:
        _SHARED = SpriteBank()
    return _SHARED


def configure_shared_bank(asset_dir: Path | str = ASSET_DIR, skin_id: str | None = None):
    """Activate the preferred skin pack (or safe baseline fallback) globally."""
    from .pet_skins import resolve_skin

    info, fell_back, reason = resolve_skin(asset_dir, skin_id)
    rig: RigAssets | None = None
    if info.kind == "rig":
        try:
            rig = RigAssets.load(info.root, info.rig_manifest)
        except Exception as exc:
            from .pet_skins import baseline_skin

            info, fell_back, reason = baseline_skin(asset_dir), True, f"rig 加载失败：{exc}"
            rig = None
    global _SHARED
    _SHARED = SpriteBank(info.root, image_files=info.images, rig=rig)
    return info, fell_back, reason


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


def draw_ground_glow(painter: QPainter, w: float, h: float, glow: float, phase: float) -> None:
    """Warm ambient bounce pooled under the figurine; breathes with ``glow``."""
    level = max(0.0, min(1.0, float(glow)))
    if level < 0.05:
        return
    pulse = 0.88 + 0.12 * math.sin(phase * 2.2)
    painter.save()
    painter.setPen(Qt.NoPen)
    painter.translate(w * 0.5, h * 0.895)
    painter.scale(1.0, 0.32)
    radius = max(1.0, w * 0.36)
    grad = QRadialGradient(0.0, 0.0, radius)
    grad.setColorAt(0.0, QColor(255, 214, 150, int(58 * level * pulse)))
    grad.setColorAt(0.55, QColor(255, 192, 128, int(26 * level * pulse)))
    grad.setColorAt(1.0, QColor(255, 192, 128, 0))
    painter.setBrush(grad)
    painter.drawEllipse(QPointF(0.0, 0.0), radius, radius)
    painter.restore()


def draw_shadow(painter: QPainter, w: float, h: float, strength: float, lift: float = 0.0) -> None:
    painter.save()
    painter.setPen(Qt.NoPen)
    lifted = max(0.0, min(1.0, lift))
    painter.translate(w * 0.5, h * 0.915 + lifted * h * 0.012)
    painter.scale(1.0 - 0.16 * lifted, 0.30 - 0.05 * lifted)
    grad = QRadialGradient(0.0, 0.0, max(1.0, w * 0.24))
    alpha = max(0, min(255, int(46 * max(0.0, min(1.0, strength)))))
    grad.setColorAt(0.0, QColor(74, 52, 35, alpha))
    grad.setColorAt(0.65, QColor(74, 52, 35, int(alpha * 0.35)))
    grad.setColorAt(1.0, QColor(74, 52, 35, 0))
    painter.setBrush(grad)
    painter.drawEllipse(QPointF(0.0, 0.0), w * 0.24, w * 0.24)
    painter.restore()


def perspective_transform(yaw_deg: float, pitch_deg: float, w: float) -> QTransform:
    """Projective homography for a tiny 3D turn around Y/X axes (degrees)."""
    yaw = math.radians(max(-32.0, min(32.0, yaw_deg)))
    pitch = math.radians(max(-20.0, min(20.0, pitch_deg)))
    cy, sy = math.cos(yaw), math.sin(yaw)
    cp, sp = math.cos(pitch), math.sin(pitch)
    cam = max(1.0, w * 2.6)
    # x' = cos(yaw)*x / w ; y' = (sin(yaw)*sin(pitch)*x + cos(pitch)*y) / w
    # w  = 1 + (sin(yaw)*cos(pitch)/cam)*x - (sin(pitch)/cam)*y
    return QTransform(
        cy, sy * sp, sy * cp / cam,
        0.0, cp, -sp / cam,
        0.0, 0.0, 1.0,
    )


SWAY_SLICES = 8
# Leave the central face band completely rigid: slicing through eyes/mouth was
# visible as paper-cut seams when the wind sway activated. Outer hair, sleeves
# and ribbons keep the band weights so the idle silhouette still breathes.
SWAY_BANDS: tuple[tuple[float, float], ...] = (
    (0.0, 0.14),
    (0.14, 0.27),
    (0.27, 0.32),
    (0.32, 0.68),
    (0.68, 0.73),
    (0.73, 0.86),
    (0.86, 1.0),
)
_FACE_HALF_WIDTH = 0.18


def _paint_sliced_body(painter: QPainter, w: float, h: float, pix: QPixmap, wind: float) -> None:
    """Draw side bands with lag while keeping the face band rigid."""
    src_w = float(pix.width())
    src_h = float(pix.height())
    amp = wind * w * 0.035
    for x0, x1 in SWAY_BANDS:
        mid = (x0 + x1) * 0.5
        dist = abs(mid - 0.5)
        # Normalised sway weight outside the face band (0 inside the face).
        t = max(0.0, dist - _FACE_HALF_WIDTH) / (0.5 - _FACE_HALF_WIDTH)
        weight = t * t
        phase = 0.0 if dist < 1e-6 else (mid - 0.5) / (0.5 - _FACE_HALF_WIDTH)
        offset = amp * weight * math.cos(max(-1.0, min(1.0, phase)) * 1.25)
        sx0 = src_w * x0
        band_src_w = src_w * (x1 - x0)
        overlap_src = min(src_w - (sx0 + band_src_w), src_w * 0.005)
        dest_x = -w * 0.5 + w * x0 + offset - 0.35
        dest_w = w * (x1 - x0) + 0.7 + max(0.0, overlap_src) / src_w * w
        painter.drawPixmap(
            QRectF(dest_x, -h * 0.5, dest_w, h),
            pix,
            QRectF(sx0, 0.0, band_src_w + max(0.0, overlap_src), src_h),
        )


def _paint_pose(
    painter: QPainter,
    w: float,
    h: float,
    frame: PoseFrame,
    bank: SpriteBank,
    pose: str,
) -> None:
    """Paint one pose at full opacity; callers handle cross-fading."""
    pix = bank.lit(pose)
    if pix.isNull():
        return
    rim = bank.rim(pose)
    sheen = bank.sheen(pose)
    glow = max(0.0, min(1.0, frame.glow))
    target = QRectF(-w * 0.5, -h * 0.5, w, h)
    painter.save()
    if glow > 0.02:
        painter.save()
        painter.setOpacity(min(0.78, 0.22 + 0.46 * glow))
        # Rim follows the 2.5D turn: it thickens on the far/backlit edge so
        # the sprite reads as a lit volume instead of a fixed halo.
        rim_dx = -w * 0.012 - (frame.yaw / 34.0) * w * 0.010
        rim_dy = -h * 0.014 + (frame.pitch / 20.0) * h * 0.008
        painter.drawPixmap(
            QRectF(-w * 0.5 + rim_dx, -h * 0.5 + rim_dy, w, h),
            rim,
            QRectF(rim.rect()),
        )
        painter.restore()
    if abs(frame.wind) > 0.012:
        _paint_sliced_body(painter, w, h, pix, frame.wind)
    else:
        painter.drawPixmap(target, pix, QRectF(pix.rect()))
    if glow > 0.02:
        painter.save()
        # Specular sweep drifts with local time and 2.5D yaw, making the
        # figurine catch light as she turns instead of wearing a static band.
        sweep = math.sin(frame.phase * 1.6 + frame.dx * 18.0)
        painter.setOpacity(min(0.58, 0.12 + 0.34 * glow + 0.05 * sweep))
        shift = (frame.yaw / 45.0) * w * 0.08 + sweep * w * 0.035
        painter.drawPixmap(target.translated(shift, 0.0), sheen, QRectF(sheen.rect()))
        painter.restore()
    painter.restore()


def _apply_character_transform(painter: QPainter, w: float, h: float, frame: PoseFrame) -> None:
    painter.translate(w * 0.5 + frame.dx * w, h * 0.5 + frame.dy * h)
    # Keep the feet planted while rotating / squashing / stretching.
    foot_y = h * (FOOT_ANCHOR_Y - 0.5)
    painter.translate(0.0, foot_y)
    painter.rotate(frame.rotation)
    sx = frame.scale_x * (-1.0 if frame.mirror else 1.0)
    painter.scale(sx, frame.scale_y)
    painter.translate(0.0, -foot_y)
    if abs(frame.yaw) > 0.05 or abs(frame.pitch) > 0.05:
        painter.setTransform(perspective_transform(frame.yaw, frame.pitch, w), True)


# Cross-fade layers must cover the transparent headroom around the stage.
# Previously the scratch QImage was only w x h, so a jumping/clicking pose
# (dy < 0) was hard-clipped at the stage top edge for the length of the fade;
# that read as a flickering horizontal boundary above the pet's head.
CROSSFADE_PAD_X = 0.22
CROSSFADE_PAD_TOP = 0.36
CROSSFADE_PAD_BOTTOM = 0.10


def _render_pose_layer(
    w: float,
    h: float,
    frame: PoseFrame,
    bank: SpriteBank,
    pose: str,
    dpr: float,
) -> QImage:
    """Render one full pose into a padded transparent logical-size image."""
    pad_x = w * CROSSFADE_PAD_X
    pad_top = h * CROSSFADE_PAD_TOP
    pad_bottom = h * CROSSFADE_PAD_BOTTOM
    image = QImage(
        max(1, int(round((w + pad_x * 2.0) * dpr))),
        max(1, int(round((h + pad_top + pad_bottom) * dpr))),
        QImage.Format_ARGB32_Premultiplied,
    )
    image.setDevicePixelRatio(dpr)
    image.fill(Qt.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    p.translate(pad_x, pad_top)
    _apply_character_transform(p, w, h, frame)
    _paint_pose(p, w, h, frame, bank, pose)
    p.end()
    return image


def _weighted_layer(image: QImage, weight: float) -> QImage:
    """Scale premultiplied colour + alpha by ``weight`` without dimming."""
    out = image.copy()
    p = QPainter(out)
    p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
    p.fillRect(out.rect(), QColor(255, 255, 255, int(round(255 * max(0.0, min(1.0, weight))))))
    p.end()
    return out


def draw_character(
    painter: QPainter,
    w: float,
    h: float,
    frame: PoseFrame,
    bank: SpriteBank,
) -> None:
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
    if bank.rig is not None:
        rig_visual = resolve_rig_visual(
            frame,
            bank.rig.poses if bank.rig.poses else None,
            bank.rig.clips if bank.rig.clips else None,
        )
        draw_ground_glow(painter, w, h, frame.glow, frame.phase)
        draw_shadow(painter, w, h, frame.shadow, lift=max(0.0, -rig_visual.dy / 26.0))
        draw_rig_character(painter, w, h, frame, bank.rig, rig_visual)
        return
    lift = max(0.0, -frame.dy * 2.8)
    draw_ground_glow(painter, w, h, frame.glow, frame.phase)
    draw_shadow(painter, w, h, frame.shadow, lift=lift)
    base = bank.pixmap(frame.pose)
    if base.isNull():
        return
    blend = max(0.0, min(1.0, float(frame.blend)))
    prev = frame.prev_pose
    if prev and prev != frame.pose and blend < 0.999:
        # True cross-fade: render both poses at full opacity and blend their
        # premultiplied pixels. Drawing two half-transparent copies directly
        # (the old approach) made the whole body dip to ~75% alpha mid-fade,
        # which read as a full-sprite flicker during every blink.
        dpr = float(painter.device().devicePixelRatioF()) if painter.device() is not None else 1.0
        dpr = max(1.0, dpr)
        prev_layer = _render_pose_layer(w, h, frame, bank, prev, dpr)
        cur_layer = _render_pose_layer(w, h, frame, bank, frame.pose, dpr)
        composite = QImage(prev_layer.size(), QImage.Format_ARGB32_Premultiplied)
        composite.setDevicePixelRatio(dpr)
        composite.fill(Qt.transparent)
        cp = QPainter(composite)
        cp.setCompositionMode(QPainter.CompositionMode_Plus)
        cp.drawImage(0.0, 0.0, _weighted_layer(prev_layer, 1.0 - blend))
        cp.drawImage(0.0, 0.0, _weighted_layer(cur_layer, blend))
        cp.end()
        painter.drawImage(
            QPointF(-w * CROSSFADE_PAD_X, -h * CROSSFADE_PAD_TOP),
            composite,
        )
        return
    painter.save()
    _apply_character_transform(painter, w, h, frame)
    _paint_pose(painter, w, h, frame, bank, frame.pose)
    painter.restore()