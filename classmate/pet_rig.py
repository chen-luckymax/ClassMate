"""Painted layered 2D puppet ("rig") renderer for the desktop pet skin pack.

The bundled ``xiaoye-rig`` pack is built directly from the approved trial
artwork: a painted body layer plus pixel-aligned painted expression heads
(neutral, happy, surprised, wink, sleep, think, eat, shy, pout, listen, yawn).
Expressions crossfade seamlessly, idle blinks reuse the closed-eye head, and
motion adds head tilt/bob, body squash-and-stretch, gaze follow, ribbons moving
with their parent layers plus small hand-drawn action symbols.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)

from .pet_animations import FOOT_ANCHOR_Y, PoseFrame

CANVAS = 512.0
_LAYER_COLOR = QColor(255, 243, 207, 255)
_EXPR_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,19}$")


def _clamp(value: float, low: float = -1.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _pair(raw, name: str) -> tuple[float, float]:
    if not isinstance(raw, (list, tuple)) or len(raw) != 2:
        raise ValueError(f"rig.json: {name} 必须是 [x, y]")
    return float(raw[0]), float(raw[1])


def _safe_rel(root: Path, raw, name: str) -> Path:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"rig.json: 缺少 {name}")
    rel = Path(raw.strip())
    if rel.is_absolute() or rel.suffix.lower() != ".png" or any(p in {"", ".", ".."} for p in rel.parts):
        raise ValueError(f"rig.json: {name} 路径不合法")
    path = (root / rel).resolve()
    try:
        path.relative_to(root.resolve())
    except ValueError as exc:
        raise ValueError(f"rig.json: {name} 越出皮肤目录") from exc
    return path


@dataclass(frozen=True)
class RigFaceGeometry:
    left_eye: tuple[float, float]
    right_eye: tuple[float, float]
    eye_rx: float
    eye_ry: float
    brow_y: float
    mouth: tuple[float, float]
    blush_left: tuple[float, float]
    blush_right: tuple[float, float]

    @classmethod
    def from_manifest(cls, raw) -> "RigFaceGeometry":
        if not isinstance(raw, dict):
            raise ValueError("rig.json: 缺少 face")
        return cls(
            left_eye=_pair(raw.get("left_eye"), "face.left_eye"),
            right_eye=_pair(raw.get("right_eye"), "face.right_eye"),
            eye_rx=float(raw.get("eye_rx", 25.0)),
            eye_ry=float(raw.get("eye_ry", 23.0)),
            brow_y=float(raw.get("brow_y", 164.0)),
            mouth=_pair(raw.get("mouth"), "face.mouth"),
            blush_left=_pair(raw.get("blush_left"), "face.blush_left"),
            blush_right=_pair(raw.get("blush_right"), "face.blush_right"),
        )


class RigAssets:
    """Loaded painted rig layers, cached lighting passes and static previews."""

    def __init__(
        self,
        heads: dict[str, QPixmap],
        body: QPixmap,
        face: RigFaceGeometry,
        head_pivot: tuple[float, float],
        body_pivot: tuple[float, float],
    ) -> None:
        if "neutral" not in heads:
            raise ValueError("rig.json: 缺少 neutral 表情头")
        self.heads = dict(heads)
        self.head = heads["neutral"]
        self.body = body
        self.face = face
        self.head_pivot = head_pivot
        self.body_pivot = body_pivot
        self._rim: dict[str, QPixmap] = {}
        self._sheen: dict[str, QPixmap] = {}
        self._preview: dict[tuple[str, int], QPixmap] = {}

    @classmethod
    def load(cls, root: Path | str, manifest_rel: str = "rig.json") -> "RigAssets":
        folder = Path(root)
        manifest_path = folder / manifest_rel
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("schema_version") != 1:
            raise ValueError("rig.json: schema_version 必须为 1")
        layers = data.get("layers")
        pivots = data.get("pivots")
        if not isinstance(layers, dict) or not isinstance(pivots, dict):
            raise ValueError("rig.json: 缺少 layers/pivots")
        body = QPixmap(str(_safe_rel(folder, layers.get("body"), "layers.body")))
        head = QPixmap(str(_safe_rel(folder, layers.get("head"), "layers.head")))
        if body.isNull() or head.isNull():
            raise ValueError("rig.json: 图层图片无法读取")
        if body.width() != body.height() or head.width() != head.height() or body.size() != head.size():
            raise ValueError("rig.json: 图层必须是同尺寸正方形画布")
        heads: dict[str, QPixmap] = {}
        raw_exprs = layers.get("expressions")
        if isinstance(raw_exprs, dict):
            for name, rel in raw_exprs.items():
                if not isinstance(name, str) or not _EXPR_NAME_RE.fullmatch(name):
                    raise ValueError(f"rig.json: 表情名不合法：{name!r}")
                pix = QPixmap(str(_safe_rel(folder, rel, f"layers.expressions.{name}")))
                if pix.isNull() or pix.size() != head.size():
                    raise ValueError(f"rig.json: 表情图层 {name} 无法读取或尺寸不一致")
                heads[name] = pix
        heads.setdefault("neutral", head)
        return cls(
            heads=heads,
            body=body,
            face=RigFaceGeometry.from_manifest(data.get("face")),
            head_pivot=_pair(pivots.get("head"), "pivots.head"),
            body_pivot=_pair(pivots.get("body"), "pivots.body"),
        )

    def layer_pixmap(self, key: str) -> QPixmap:
        if key == "body":
            return self.body
        name = key.split(":", 1)[1] if key.startswith("head:") else key
        return self.heads.get(name, self.head)

    def rim(self, key: str) -> QPixmap:
        cached = self._rim.get(key)
        if cached is not None:
            return cached
        base = self.layer_pixmap(key)
        out = QPixmap(base.size())
        out.fill(Qt.transparent)
        p = QPainter(out)
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.fillRect(out.rect(), _LAYER_COLOR)
        p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        p.drawPixmap(0, 0, base)
        p.end()
        self._rim[key] = out
        return out

    def sheen(self, key: str) -> QPixmap:
        cached = self._sheen.get(key)
        if cached is not None:
            return cached
        base = self.layer_pixmap(key)
        w, h = float(base.width()), float(base.height())
        out = QPixmap(base.size())
        out.fill(Qt.transparent)
        p = QPainter(out)
        band = QLinearGradient(0.0, 0.0, w, h * 0.95)
        band.setColorAt(0.0, QColor(255, 255, 255, 0))
        band.setColorAt(0.42, QColor(255, 252, 240, 0))
        band.setColorAt(0.50, QColor(255, 252, 240, 96))
        band.setColorAt(0.58, QColor(255, 252, 240, 0))
        band.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillRect(out.rect(), band)
        p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        p.drawPixmap(0, 0, base)
        p.end()
        self._sheen[key] = out
        return out

    def preview_pixmap(self, pose: str = "idle", size: int = 512) -> QPixmap:
        key = (pose, size)
        cached = self._preview.get(key)
        if cached is None:
            cached = QPixmap.fromImage(render_rig_preview(self, size=size, pose=pose))
            self._preview[key] = cached
        return cached


# pose -> painted expression head
_EXPR_BY_POSE: dict[str, str] = {
    "idle": "neutral",
    "wave": "wink",
    "happy": "happy",
    "think": "think",
    "listen": "listen",
    "sleep": "sleep",
    "yawn": "yawn",
    "stretch": "sleep",
    "eat": "eat",
    "icecream": "eat",
    "read": "shy",
    "dance": "happy",
    "kick": "listen",
    "ball": "listen",
    "shy": "shy",
    "pout": "pout",
    "surprised": "surprised",
}
_POSE_ALIAS: dict[str, str] = {
    "idle_blink": "idle",
    "wave_alt": "wave",
    "eat_alt": "eat",
    "sleep_alt": "sleep",
    "jump_alt": "happy",
}
_BLINKABLE = {"neutral", "listen", "think", "shy", "pout"}
_FX_BY_POSE: dict[str, str] = {
    "wave": "sparkle",
    "happy": "sparkle",
    "dance": "note",
    "kick": "sparkle",
    "ball": "sparkle",
    "eat": "hearts",
    "icecream": "hearts",
    "shy": "hearts",
    "sleep": "zzz",
    "surprised": "exclaim",
    "pout": "steam",
    "think": "dots",
    "listen": "sparkle",
    "yawn": "tear",
    "stretch": "sparkle",
}


@dataclass(frozen=True)
class RigVisual:
    expression: str
    blink: float
    blink_expression: str
    gaze_x: float
    gaze_y: float
    head_tilt: float
    head_dx: float
    head_dy: float
    head_scale: float
    body_tilt: float
    body_dx: float
    body_scale_x: float
    body_scale_y: float
    fx: str


def _pulse(t: float, center: float, width: float) -> float:
    u = abs((t - center) / (width * 0.5))
    if u >= 1.0:
        return 0.0
    return 0.5 * (1.0 + math.cos(math.pi * u))


def _blink_for(pose: str, t: float, expression: str) -> float:
    if expression not in _BLINKABLE:
        return 0.0
    if pose == "idle":
        return max(_pulse(t, 1.78, 0.16), _pulse(t, 3.44, 0.14))
    seed = sum(ord(ch) for ch in pose) % 7
    return _pulse(t, 0.85 + seed * 0.11, 0.14)


def _pose_motion(pose: str, t: float) -> tuple[float, float, float, float, float, float, float]:
    """Return (head_tilt, head_dx, head_dy, body_tilt, body_dx, body_sx, body_sy)."""
    breath = math.sin(t * 1.75)
    base = (
        1.4 * math.sin(t * 1.45) + 0.5 * math.sin(t * 2.6),
        1.1 * math.sin(t * 1.05 + 0.4),
        -0.7 * breath,
        0.7 * math.sin(t * 1.1),
        0.5 * math.sin(t * 0.9),
        1.0 - 0.008 * breath,
        1.0 + 0.012 * breath,
    )
    if pose == "wave":
        s, sw = math.sin(t * 5.7), math.sin(t * 2.85)
        return 3.7 * s, 2.2 * sw, -2.6 * abs(sw), 1.7 * s, 1.3 * sw, 1.0 - 0.01 * abs(sw), 1.0 + 0.018 * abs(sw)
    if pose in {"happy", "jump"}:
        hop = abs(math.sin(t * math.pi))
        return 2.2 * math.sin(t * math.pi), 0.0, -3.2 * hop, 1.1 * math.sin(t * math.pi), 0.0, 1.0 - 0.015 * hop, 1.0 + 0.035 * hop
    if pose == "dance":
        s = math.sin(t * 7.85)
        return 4.6 * s, 3.0 * s, -2.6 * abs(s), 2.4 * s, 1.8 * s, 1.0 - 0.012 * abs(s), 1.0 + 0.03 * abs(s)
    if pose == "wiggle":
        s = math.sin(t * 17.95)
        return 3.2 * s, 2.2 * s, -1.8 * abs(s), 1.5 * s, 1.1 * s, 1.0, 1.0 + 0.02 * abs(s)
    if pose in {"kick", "ball"}:
        freq = 6.98 if pose == "kick" else 5.71
        s = math.sin(t * freq)
        return 2.4 * s, 1.4 * s, -2.2 * abs(s), 1.1 * s, 0.8 * s, 1.0, 1.0 + 0.02 * abs(s)
    if pose == "think":
        return -3.4 + 1.6 * math.sin(t * 3.49), -1.4 + 1.1 * math.sin(t * 1.7), 0.8 * math.sin(t * 2.2), -0.8 + 0.5 * math.sin(t * 3.0), -0.5, 1.0, 1.0 + 0.008 * breath
    if pose == "listen":
        return 2.2 + 1.5 * math.sin(t * 2.1), 1.2 * math.sin(t * 1.4), 1.4 * math.sin(t * 4.19) - 0.6, 0.6 + 0.5 * math.sin(t * 2.1), 0.8, 1.0, 1.0 + 0.01 * breath
    if pose == "read":
        return 2.4 + 0.6 * math.sin(t * 1.6), 1.0, 2.0 + 0.8 * math.sin(t * 2.24), 0.5, 0.4, 1.0, 1.0
    if pose in {"sleep", "sleep_alt"}:
        s = math.sin(t * 1.3)
        return 2.6 + 0.8 * s, 0.0, 1.0 + 1.2 * s, 0.5 * s, 0.0, 1.0 - 0.012 * s, 1.0 + 0.02 * s
    if pose == "yawn":
        s = math.sin(t * 2.62)
        return -2.6 + 1.6 * s, 0.0, -1.6 * s, -0.8 * s, 0.0, 1.0, 1.0 + 0.025 * max(0.0, s)
    if pose == "stretch":
        s = math.sin(t * 2.62)
        lift = max(0.0, s)
        return -2.2 + 1.4 * s, 0.0, -2.4 * s, -0.8 * s, 0.0, 1.0 - 0.02 * lift, 1.0 + 0.05 * lift
    if pose in {"eat", "eat_alt", "icecream"}:
        s = math.sin(t * (7.8 if pose == "icecream" else 8.8))
        return 1.6 * s, 0.0, 1.2 + 1.1 * s, 0.7 * s, 0.0, 1.0 - 0.01 * abs(s), 1.0 + 0.022 * abs(s)
    if pose == "shy":
        s = math.sin(t * 3.6)
        return 3.6 + 1.4 * s, 2.2 + 0.8 * s, 0.8 * math.sin(t * 2.8), 1.2 * s, 1.0 + 0.5 * s, 1.0, 1.0 + 0.008 * breath
    if pose == "pout":
        s = math.sin(t * 8.6)
        return 3.2 * s, 2.4 * s, -0.8 * abs(s), 1.2 * s, 1.2 * s, 1.0, 1.0 + 0.012 * abs(s)
    if pose == "surprised":
        s = math.sin(t * 14.0)
        return 1.6 * s, 0.0, -2.8 - 0.8 * abs(s), 0.6 * s, 0.0, 1.0, 1.02 + 0.015 * abs(s)
    return base


def resolve_rig_visual(frame: PoseFrame) -> RigVisual:
    pose = _POSE_ALIAS.get(frame.pose, frame.pose)
    if pose not in _EXPR_BY_POSE:
        pose = "idle"
    expression = _EXPR_BY_POSE[pose]
    t = float(frame.phase)
    ht, hx, hy, bt, bx, bsx, bsy = _pose_motion(pose, t)
    lx, ly = _clamp(frame.look_x), _clamp(frame.look_y)
    wind = _clamp(frame.wind)
    yaw = _clamp(frame.yaw / 34.0)
    pitch = _clamp(frame.pitch / 20.0)
    breath = math.sin(t * 1.75)
    head_tilt = _clamp(ht + lx * 3.6 + wind * -4.0 + yaw * 1.6, -10.0, 10.0)
    head_dx = _clamp(hx + lx * 2.6 + wind * -2.6 + yaw * 3.2, -7.0, 7.0)
    head_dy = _clamp(hy + ly * 1.6 + pitch * 1.8, -6.0, 6.0)
    body_tilt = _clamp(bt + lx * 1.4 + wind * 1.8 + yaw * 0.8, -4.0, 4.0)
    body_dx = _clamp(bx + lx * 1.3 + wind * -1.0 + yaw * 2.0, -3.0, 3.0)
    return RigVisual(
        expression=expression,
        blink=_clamp(_blink_for(pose, t, expression), 0.0, 1.0),
        blink_expression="sleep",
        gaze_x=lx,
        gaze_y=ly,
        head_tilt=head_tilt,
        head_dx=head_dx,
        head_dy=head_dy,
        head_scale=_clamp(1.0 + 0.006 * breath + 0.012 * max(0.0, bsy - 1.0), 0.98, 1.05),
        body_tilt=body_tilt,
        body_dx=body_dx,
        body_scale_x=_clamp(bsx, 0.94, 1.05),
        body_scale_y=_clamp(bsy, 0.95, 1.08),
        fx=_FX_BY_POSE.get(pose, ""),
    )


# --------------------------------------------------------------------------- FX


def _sparkle_path(cx: float, cy: float, radius: float) -> QPainterPath:
    r = radius
    path = QPainterPath()
    path.moveTo(cx, cy - r)
    path.quadTo(cx + r * 0.18, cy - r * 0.18, cx + r, cy)
    path.quadTo(cx + r * 0.18, cy + r * 0.18, cx, cy + r)
    path.quadTo(cx - r * 0.18, cy + r * 0.18, cx - r, cy)
    path.quadTo(cx - r * 0.18, cy - r * 0.18, cx, cy - r)
    return path


def _heart_path(cx: float, cy: float, r: float) -> QPainterPath:
    path = QPainterPath()
    path.moveTo(cx, cy + r * 0.95)
    path.cubicTo(cx - r * 1.5, cy + r * 0.05, cx - r * 0.75, cy - r * 1.05, cx, cy - r * 0.25)
    path.cubicTo(cx + r * 0.75, cy - r * 1.05, cx + r * 1.5, cy + r * 0.05, cx, cy + r * 0.95)
    return path


def _draw_sparkles(p: QPainter, t: float) -> None:
    specs = ((405.0, 92.0, 15.0, 0.0), (116.0, 108.0, 11.0, 1.7), (412.0, 188.0, 9.0, 3.1))
    for i, (x, y, r, phase) in enumerate(specs):
        pulse = 0.55 + 0.45 * math.sin(t * 5.2 + phase)
        p.setOpacity(0.35 + 0.55 * pulse)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 214, 96, 235))
        p.drawPath(_sparkle_path(x, y, r * (0.78 + 0.25 * pulse)))
        p.setBrush(QColor(255, 250, 220, 240))
        p.drawPath(_sparkle_path(x, y, r * 0.38 * (0.8 + 0.2 * pulse)))


def _draw_hearts(p: QPainter, t: float) -> None:
    for i, (x0, y0, phase) in enumerate(((388.0, 150.0, 0.0), (406.0, 112.0, 1.5))):
        rise = (t * 44.0 + i * 22.0) % 72.0
        x = x0 + 8.0 * math.sin(t * 3.0 + phase)
        y = y0 - rise
        alpha = max(0.0, 1.0 - rise / 72.0)
        p.setOpacity(0.25 + 0.7 * alpha)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 122, 138, 240))
        p.drawPath(_heart_path(x, y, 8.5 + 1.5 * math.sin(t * 6.0 + phase)))
        p.setBrush(QColor(255, 225, 228, 180))
        p.drawEllipse(QPointF(x - 3.0, y - 2.0), 2.2, 1.6)


def _draw_zzz(p: QPainter, t: float) -> None:
    for i in range(3):
        prog = (t * 0.55 + i * 0.33) % 1.0
        x = 360.0 + i * 22.0 + 8.0 * math.sin(prog * math.pi * 2.0)
        y = 112.0 - i * 26.0 - 18.0 * prog
        alpha = max(0.0, math.sin(prog * math.pi))
        size = 8.5 + i * 3.0
        p.setOpacity(0.35 + 0.55 * alpha)
        pen = QPen(QColor(94, 142, 190, 235), 3.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        path = QPainterPath()
        path.moveTo(x - size, y - size)
        path.lineTo(x + size, y - size)
        path.lineTo(x - size, y + size)
        path.lineTo(x + size, y + size)
        p.drawPath(path)


def _draw_exclaim(p: QPainter, t: float) -> None:
    bounce = 2.5 * abs(math.sin(t * 12.0))
    x, y = 402.0, 92.0 - bounce
    p.setOpacity(0.92)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(255, 126, 92, 245))
    p.save()
    p.translate(x, y)
    p.rotate(14.0)
    p.drawRoundedRect(QRectF(-6.0, -22.0, 12.0, 27.0), 5.0, 5.0)
    p.drawEllipse(QPointF(0.0, 16.0), 6.2, 6.2)
    p.restore()


def _draw_steam(p: QPainter, t: float) -> None:
    pulse = 0.5 + 0.5 * math.sin(t * 7.0)
    p.setOpacity(0.85)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(255, 116, 96, 235))
    p.save()
    p.translate(402.0, 104.0)
    p.rotate(16.0)
    for ang in (0.0, 90.0, 180.0, 270.0):
        p.save()
        p.rotate(ang + 45.0 + 8.0 * math.sin(t * 6.0))
        p.drawRoundedRect(QRectF(-2.4, -16.0 - 3.0 * pulse, 4.8, 11.0), 2.4, 2.4)
        p.restore()
    p.restore()
    p.setOpacity(0.55 + 0.25 * pulse)
    p.setBrush(QColor(255, 255, 255, 200))
    for dx, dy, r in ((118.0, 128.0, 10.0), (106.0, 150.0, 7.0), (132.0, 148.0, 6.0)):
        p.drawEllipse(QPointF(dx, dy - 6.0 * pulse), r, r)


def _draw_dots(p: QPainter, t: float) -> None:
    for i in range(3):
        pulse = 0.5 + 0.5 * math.sin(t * 4.0 - i * 0.7)
        x, y = 382.0 + i * 17.0, 96.0 - i * 10.0
        p.setOpacity(0.3 + 0.55 * pulse)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(178, 132, 96, 230))
        p.drawEllipse(QPointF(x, y), 5.2, 5.2)


def _draw_tear(p: QPainter, t: float) -> None:
    drop = (t * 0.8) % 1.0
    p.setOpacity(0.75 * (1.0 - drop * 0.55))
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(145, 204, 240, 235))
    cx, cy = 340.0, 205.0 + drop * 22.0
    path = QPainterPath()
    path.moveTo(cx, cy - 10.0)
    path.cubicTo(cx + 9.0, cy, cx + 7.0, cy + 10.0, cx, cy + 10.0)
    path.cubicTo(cx - 7.0, cy + 10.0, cx - 9.0, cy, cx, cy - 10.0)
    p.drawPath(path)


def _draw_note(p: QPainter, t: float) -> None:
    for i, (x0, phase) in enumerate(((386.0, 0.0), (406.0, 1.9))):
        bob = 5.0 * math.sin(t * 6.0 + phase)
        p.setOpacity(0.86)
        p.setPen(QPen(QColor(56, 142, 132, 245), 3.4, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(x0 + 8.0, 108.0 + bob), QPointF(x0 + 8.0, 82.0 + bob))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(56, 142, 132, 245))
        p.drawEllipse(QPointF(x0, 112.0 + bob), 9.5, 7.0)
        p.save()
        p.translate(x0 + 8.0, 83.0 + bob)
        path = QPainterPath()
        path.moveTo(0.0, 0.0)
        path.quadTo(10.0, 2.0, 11.0, 13.0)
        p.setPen(QPen(QColor(56, 142, 132, 245), 3.4, Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
        p.restore()


def _draw_fx(p: QPainter, visual: RigVisual, t: float) -> None:
    draw = {
        "sparkle": _draw_sparkles,
        "hearts": _draw_hearts,
        "zzz": _draw_zzz,
        "exclaim": _draw_exclaim,
        "steam": _draw_steam,
        "dots": _draw_dots,
        "tear": _draw_tear,
        "note": _draw_note,
    }.get(visual.fx)
    if draw is None:
        return
    p.save()
    try:
        draw(p, t)
    finally:
        p.restore()


# ------------------------------------------------------------------- drawing


def _apply_body_transform(p: QPainter, assets: RigAssets, visual: RigVisual) -> None:
    px, py = assets.body_pivot
    p.translate(visual.body_dx, 0.0)
    p.translate(px, py)
    p.scale(visual.body_scale_x, visual.body_scale_y)
    p.rotate(visual.body_tilt)
    p.translate(-px, -py)


def _apply_head_transform(p: QPainter, assets: RigAssets, visual: RigVisual) -> None:
    px, py = assets.head_pivot
    p.translate(visual.head_dx, visual.head_dy)
    p.translate(px, py)
    p.scale(visual.head_scale, visual.head_scale)
    p.rotate(visual.head_tilt)
    p.translate(-px, -py)


def _draw_layer(p: QPainter, assets: RigAssets, key: str, visual: RigVisual, frame: PoseFrame, glow: float, sheen_phase: float) -> None:
    pix = assets.layer_pixmap(key)
    p.drawPixmap(0, 0, pix)
    if glow > 0.02:
        sweep = math.sin(float(frame.phase) * 1.6 + sheen_phase)
        p.setOpacity(min(0.52, 0.10 + 0.30 * glow + 0.05 * sweep))
        shift = _clamp(frame.yaw / 45.0) * CANVAS * 0.07 + sweep * CANVAS * 0.03
        p.drawPixmap(QRectF(shift, 0.0, CANVAS, CANVAS), assets.sheen(key), QRectF(0, 0, CANVAS, CANVAS))
        p.setOpacity(1.0)


def _paint_rig_canvas(p: QPainter, w: float, h: float, frame: PoseFrame, assets: RigAssets) -> None:
    visual = resolve_rig_visual(frame)
    p.save()
    p.translate(-w * 0.5, -h * 0.5)
    p.scale(w / CANVAS, h / CANVAS)
    glow = _clamp(frame.glow, 0.0, 1.0)
    head_key = f"head:{visual.expression}"
    if glow > 0.02:
        rim_dx = -2.0 - _clamp(frame.yaw / 34.0) * 2.2
        rim_dy = -2.0 + _clamp(frame.pitch / 20.0) * 1.6
        p.save()
        p.setOpacity(min(0.78, 0.22 + 0.46 * glow))
        p.translate(rim_dx, rim_dy)
        p.save()
        _apply_body_transform(p, assets, visual)
        p.drawPixmap(0, 0, assets.rim("body"))
        p.restore()
        p.save()
        _apply_head_transform(p, assets, visual)
        p.drawPixmap(0, 0, assets.rim(head_key))
        p.restore()
        p.restore()
    p.save()
    _apply_body_transform(p, assets, visual)
    _draw_layer(p, assets, "body", visual, frame, glow, frame.dx * 18.0)
    p.restore()
    p.save()
    _apply_head_transform(p, assets, visual)
    _draw_layer(p, assets, head_key, visual, frame, glow, -0.4)
    if visual.blink > 0.02:
        p.setOpacity(visual.blink)
        p.drawPixmap(0, 0, assets.layer_pixmap("head:" + visual.blink_expression))
        p.setOpacity(1.0)
    p.restore()
    _draw_fx(p, visual, float(frame.phase))
    p.restore()


def draw_rig_character(p: QPainter, w: float, h: float, frame: PoseFrame, assets: RigAssets) -> None:
    """Paint a rig-equipped pet; called by ``pet_render.draw_character``."""
    p.save()
    p.translate(w * 0.5 + frame.dx * w, h * 0.5 + frame.dy * h)
    foot_y = h * (FOOT_ANCHOR_Y - 0.5)
    p.translate(0.0, foot_y)
    p.rotate(frame.rotation)
    sx = frame.scale_x * (-1.0 if frame.mirror else 1.0)
    p.scale(sx, frame.scale_y)
    p.translate(0.0, -foot_y)
    _paint_rig_canvas(p, w, h, frame, assets)
    p.restore()


def render_rig_preview(
    assets: RigAssets,
    *,
    size: int = 512,
    pose: str = "idle",
    phase: float = 0.0,
    look_x: float = 0.0,
    look_y: float = 0.0,
    background: QColor | None = None,
) -> QImage:
    """Render a clean full-canvas rig frame for avatars, tests and previews."""
    image = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent if background is None else background)
    frame = PoseFrame(pose=pose, phase=phase, glow=0.35, look_x=look_x, look_y=look_y)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
    _paint_rig_canvas(painter, float(size), float(size), frame, assets)
    painter.end()
    return image