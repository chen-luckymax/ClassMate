"""Layered 2D puppet ("rig") renderer for the desktop pet skin pack.

A rig skin ships two transparent 512px layers (``body.png`` and a face-less
``head.png``) plus ``rig.json`` anchors.  Faces are painted at runtime with
Qt vectors (expressive eyes, brows, mouth, blush), so expressions blend and
blink freely instead of swapping whole flat images.  Motion adds secondary
follow-through (head lag/tilt, gaze tracking, blinking, chewing) on top of the
existing procedural pose curves.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)

from .pet_animations import FOOT_ANCHOR_Y, PoseFrame

CANVAS = 512.0
_LAYER_COLOR = QColor(255, 243, 207, 255)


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
            eye_rx=float(raw.get("eye_rx", 21.0)),
            eye_ry=float(raw.get("eye_ry", 18.5)),
            brow_y=float(raw.get("brow_y", 185.0)),
            mouth=_pair(raw.get("mouth"), "face.mouth"),
            blush_left=_pair(raw.get("blush_left"), "face.blush_left"),
            blush_right=_pair(raw.get("blush_right"), "face.blush_right"),
        )


class RigAssets:
    """Loaded rig layers, cached lighting passes and static previews."""

    def __init__(
        self,
        head: QPixmap,
        body: QPixmap,
        face: RigFaceGeometry,
        head_pivot: tuple[float, float],
        body_pivot: tuple[float, float],
    ) -> None:
        self.head = head
        self.body = body
        self.face = face
        self.head_pivot = head_pivot
        self.body_pivot = body_pivot
        self._rim: dict[str, QPixmap] = {}
        self._sheen: dict[str, QPixmap] = {}
        self._preview: dict[str, QPixmap] = {}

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
        if body.width() != body.height() or head.width() != head.height():
            raise ValueError("rig.json: 图层必须是正方形画布")
        return cls(
            head=head,
            body=body,
            face=RigFaceGeometry.from_manifest(data.get("face")),
            head_pivot=_pair(pivots.get("head"), "pivots.head"),
            body_pivot=_pair(pivots.get("body"), "pivots.body"),
        )

    def layer(self, name: str) -> QPixmap:
        return self.head if name == "head" else self.body

    def rim(self, name: str) -> QPixmap:
        cached = self._rim.get(name)
        if cached is not None:
            return cached
        base = self.layer(name)
        out = QPixmap(base.size())
        out.fill(Qt.transparent)
        p = QPainter(out)
        p.drawPixmap(0, 0, base)
        p.setCompositionMode(QPainter.CompositionMode_SourceIn)
        p.fillRect(out.rect(), _LAYER_COLOR)
        p.end()
        self._rim[name] = out
        return out

    def sheen(self, name: str) -> QPixmap:
        cached = self._sheen.get(name)
        if cached is not None:
            return cached
        base = self.layer(name)
        w, h = float(base.width()), float(base.height())
        out = QPixmap(base.size())
        out.fill(Qt.transparent)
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
        self._sheen[name] = out
        return out

    def preview_pixmap(self, pose: str = "idle", size: int = 512) -> QPixmap:
        key = f"{pose}:{size}"
        cached = self._preview.get(key)
        if cached is None:
            image = render_rig_preview(self, size=size, pose=pose)
            cached = QPixmap.fromImage(image)
            self._preview[key] = cached
        return cached


@dataclass(frozen=True)
class _Preset:
    eye_mode: str = "open"
    eye_open: float = 1.0
    mouth: str = "smile"
    blush: float = 0.55
    brow_raise: float = 0.0
    brow_tilt: float = 0.0
    sparkle: float = 0.0
    gaze_bias: tuple[float, float] = (0.0, 0.0)
    head_tilt: float = 0.0
    head_dx: float = 0.0
    head_dy: float = 0.0


_PRESETS: dict[str, _Preset] = {
    "neutral": _Preset(),
    "sparkle": _Preset(eye_open=1.06, mouth="open_smile", blush=0.8, brow_raise=2.2, sparkle=1.0),
    "wink": _Preset(eye_mode="wink", mouth="open_smile", blush=0.78, brow_raise=1.0, sparkle=0.5),
    "think": _Preset(eye_open=0.94, mouth="small_o", blush=0.5, brow_tilt=4.0, brow_raise=0.8, gaze_bias=(-0.6, -0.5), head_tilt=-2.8, head_dx=-1.2),
    "listen": _Preset(eye_open=1.05, mouth="small_smile", blush=0.62, brow_raise=1.8, sparkle=0.18, head_tilt=1.4),
    "read": _Preset(eye_open=0.94, mouth="small_smile", blush=0.52, brow_raise=0.4, gaze_bias=(0.0, 0.65), head_tilt=1.8, head_dy=1.0),
    "sleep": _Preset(eye_mode="closed", mouth="sleep", blush=0.42, brow_raise=-0.5),
    "yawn": _Preset(eye_mode="closed", mouth="yawn", blush=0.5, brow_raise=1.5),
    "stretch": _Preset(eye_mode="closed", mouth="small_o", blush=0.55, brow_raise=1.0),
    "eat": _Preset(eye_mode="happy", mouth="chew", blush=0.85, brow_raise=1.2),
    "shy": _Preset(eye_mode="happy", mouth="small_smile", blush=1.0, brow_raise=0.6, head_tilt=2.6, head_dx=1.2),
    "pout": _Preset(eye_open=0.62, mouth="pout", blush=0.9, brow_tilt=5.0, brow_raise=-0.4),
    "surprised": _Preset(eye_open=1.22, mouth="o", blush=0.42, brow_raise=4.0),
}

_POSE_EXPR: dict[str, str] = {
    "idle": "neutral",
    "wave": "wink",
    "happy": "sparkle",
    "think": "think",
    "listen": "listen",
    "sleep": "sleep",
    "yawn": "yawn",
    "stretch": "stretch",
    "eat": "eat",
    "icecream": "eat",
    "read": "read",
    "dance": "sparkle",
    "kick": "sparkle",
    "ball": "sparkle",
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
_CLOSED_EYES = {"closed", "happy", "wink"}


@dataclass(frozen=True)
class RigVisual:
    preset: _Preset
    blink: float
    gaze_x: float
    gaze_y: float
    mouth_open: float
    head_tilt: float
    head_dx: float
    head_dy: float
    body_tilt: float
    body_dx: float


def _pulse(t: float, center: float, width: float) -> float:
    u = abs((t - center) / (width * 0.5))
    if u >= 1.0:
        return 0.0
    return 0.5 * (1.0 + math.cos(math.pi * u))


def _blink_for(pose: str, t: float, preset: _Preset) -> float:
    if preset.eye_mode in _CLOSED_EYES:
        return 0.0
    if pose == "idle":
        # Two slightly different blinks per 4s loop reads far more alive than
        # the old single hard-coded blink keyframe.
        return max(_pulse(t, 1.78, 0.16), _pulse(t, 3.44, 0.14))
    seed = sum(ord(ch) for ch in pose) % 7
    start = 0.85 + seed * 0.11
    return _pulse(t, start, 0.14)


def _pose_motion(pose: str, t: float) -> tuple[float, float, float, float]:
    """Return (head_tilt, head_dx, head_dy, body_tilt) micro-motion."""
    if pose == "wave":
        s = math.sin(t * 5.7)
        return 2.2 * s, 1.4 * math.sin(t * 2.85), -1.8 * abs(math.sin(t * 2.85)), 0.8 * s
    if pose in {"happy", "jump"}:
        hop = abs(math.sin(t * math.pi))
        return 1.4 * math.sin(t * math.pi), 0.0, -2.2 * hop, 0.6 * math.sin(t * math.pi)
    if pose == "dance":
        s = math.sin(t * 7.85)
        return 2.8 * s, 2.0 * s, -2.0 * abs(s), 1.0 * s
    if pose == "wiggle":
        s = math.sin(t * 17.95)
        return 2.0 * s, 1.5 * s, -1.4 * abs(s), 0.8 * s
    if pose == "kick":
        s = math.sin(t * 6.98)
        return 1.4 * s, 0.8 * s, -1.4 * abs(s), 0.5 * s
    if pose == "ball":
        s = math.sin(t * 5.71)
        return 1.6 * s, 0.8 * s, -1.6 * abs(s), 0.6 * s
    if pose == "think":
        return -2.4 + 1.2 * math.sin(t * 3.49), 0.9 * math.sin(t * 1.7), 0.7 * math.sin(t * 2.2), 0.4 * math.sin(t * 3.0)
    if pose == "listen":
        return 1.0 + 1.4 * math.sin(t * 4.19), 0.8 * math.sin(t * 2.0), 0.8 * math.sin(t * 3.0), 0.5 * math.sin(t * 3.0)
    if pose == "read":
        return 1.4 + 0.7 * math.sin(t * 1.6), 2.0 * math.sin(t * 2.24), 0.7 * math.sin(t * 2.0), 0.3 * math.sin(t * 2.24)
    if pose in {"sleep", "sleep_alt"}:
        s = math.sin(t * 1.57)
        return 0.9 * s, 0.0, 1.1 * s, 0.0
    if pose == "yawn":
        s = math.sin(t * 2.62)
        return -1.0 + 1.4 * s, 0.0, -1.2 * s, 0.4 * s
    if pose == "stretch":
        s = math.sin(t * 2.62)
        return -2.0 + 1.4 * s, 0.0, -1.5 * s, 0.5 * s
    if pose in {"eat", "eat_alt", "icecream"}:
        s = math.sin(t * (7.2 if pose == "icecream" else 8.6))
        return 0.9 * s, 0.0, 1.0 * s, 0.4 * s
    if pose == "shy":
        return 2.2 + 1.0 * math.sin(t * 4.0), 1.2 + 0.6 * math.sin(t * 3.0), 0.6 * math.sin(t * 3.0), 0.6 * math.sin(t * 4.0)
    if pose == "pout":
        s = math.sin(t * 9.0)
        return 2.0 * s, 1.6 * s, -0.8 * abs(s), 0.6 * s
    if pose == "surprised":
        return 0.8 * math.sin(t * 16.0), 0.0, -1.2 + 0.5 * math.sin(t * 12.0), 0.3 * math.sin(t * 12.0)
    # idle
    return (
        0.9 * math.sin(t * 1.57) + 0.35 * math.sin(t * 2.45),
        0.8 * math.sin(t * 1.2 + 0.5),
        -0.3 + 0.6 * math.sin(t * 1.57),
        0.35 * math.sin(t * 1.2),
    )


def resolve_rig_visual(frame: PoseFrame) -> RigVisual:
    pose = _POSE_ALIAS.get(frame.pose, frame.pose)
    if pose not in _POSE_EXPR:
        pose = "idle"
    preset = _PRESETS[_POSE_EXPR[pose]]
    t = float(frame.phase)
    tilt, dx, dy, body_tilt = _pose_motion(pose, t)
    lx, ly = _clamp(frame.look_x), _clamp(frame.look_y)
    has_look = abs(lx) + abs(ly) > 0.04
    bx, by = preset.gaze_bias
    if has_look:
        lwx, lwy = {"read": (0.55, 0.30), "think": (0.25, 0.20)}.get(pose, (0.92, 0.78))
        gx = lx * lwx + bx * 0.4
        gy = ly * lwy + by * 0.4
    else:
        seed = (sum(ord(c) for c in pose) % 11) * 0.23
        wander_x = 0.36 * math.sin(t * 1.15 + seed) + 0.16 * math.sin(t * 2.65 + 0.7)
        wander_y = 0.15 * math.sin(t * 1.55 + 1.1 + seed) + 0.09 * math.sin(t * 2.3 + 0.2)
        gx, gy = wander_x + bx, wander_y + by
    wind = _clamp(frame.wind)
    yaw = _clamp(frame.yaw / 34.0)
    pitch = _clamp(frame.pitch / 20.0)
    head_tilt = tilt + lx * 2.6 + wind * -3.4 + yaw * 1.4 + preset.head_tilt
    head_dx = dx + lx * 2.3 + wind * -2.2 + yaw * 3.0 + preset.head_dx
    head_dy = dy + ly * 1.2 + pitch * 1.6 + preset.head_dy
    mouth_open = 0.5 + 0.5 * math.sin(t * (6.5 if frame.pose == "icecream" else 8.4))
    return RigVisual(
        preset=preset,
        blink=_blink_for(pose, t, preset),
        gaze_x=_clamp(gx),
        gaze_y=_clamp(gy),
        mouth_open=mouth_open,
        head_tilt=_clamp(head_tilt, -8.0, 8.0),
        head_dx=_clamp(head_dx, -6.0, 6.0),
        head_dy=_clamp(head_dy, -5.0, 5.0),
        body_tilt=_clamp(body_tilt + lx * 0.8 + wind * 1.4, -3.0, 3.0),
        body_dx=_clamp(lx * 1.0 + wind * -0.8, -2.0, 2.0),
    )




def _draw_eye(
    painter: QPainter,
    cx: float,
    cy: float,
    side: int,
    rx: float,
    ry: float,
    openness: float,
    gaze_x: float,
    gaze_y: float,
    sparkle: float,
    happy_arc: bool,
) -> None:
    painter.save()
    painter.translate(cx, cy)
    if happy_arc:
        path = QPainterPath()
        path.moveTo(-rx * 0.9, ry * 0.25)
        path.quadTo(0.0, -ry * 0.75, rx * 0.9, ry * 0.25)
        painter.setPen(QPen(QColor("#4a2517"), 3.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)
        ox = -rx * 0.9 if side < 0 else rx * 0.9
        painter.setPen(QPen(QColor("#4a2517"), 2.2, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(QPointF(ox, ry * 0.25), QPointF(ox + (-4.0 if side < 0 else 4.0), ry * 0.25 - 2.0))
        painter.restore()
        return
    if openness <= 0.12:
        path = QPainterPath()
        path.moveTo(-rx * 0.86, -1.0)
        path.quadTo(0.0, ry * 0.5, rx * 0.86, -1.0)
        painter.setPen(QPen(QColor("#4a2517"), 3.3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)
        ox = -rx * 0.86 if side < 0 else rx * 0.86
        painter.setPen(QPen(QColor("#4a2517"), 2.0, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(QPointF(ox, -1.0), QPointF(ox + (-4.0 if side < 0 else 4.0), 1.0))
        painter.restore()
        return
    close = 1.0 - openness
    top_y = -ry * (1.12 - 1.02 * close)
    bot_y = ry * 0.78
    lens = QPainterPath()
    lens.moveTo(-rx, 0.5)
    lens.cubicTo(-rx * 0.72, top_y * 1.15, rx * 0.72, top_y * 1.15, rx, 0.5)
    lens.cubicTo(rx * 0.68, bot_y, -rx * 0.68, bot_y, -rx, 0.5)
    painter.save()
    painter.setClipPath(lens)
    painter.fillPath(lens, QColor("#fff8f1"))
    shadow = QLinearGradient(0.0, top_y, 0.0, 2.0)
    shadow.setColorAt(0.0, QColor(110, 65, 50, 58))
    shadow.setColorAt(1.0, QColor(110, 65, 50, 0))
    painter.fillRect(QRectF(-rx - 2.0, top_y - 4.0, rx * 2.0 + 4.0, max(1.0, 2.0 - top_y + 4.0)), QBrush(shadow))
    gx = _clamp(gaze_x)
    gy = _clamp(gaze_y)
    ix = gx * rx * 0.22
    iy = 1.0 + gy * ry * 0.18
    irx, iry = rx * 0.70, ry * 0.93
    iris = QLinearGradient(0.0, iy - iry, 0.0, iy + iry)
    iris.setColorAt(0.0, QColor("#612a15"))
    iris.setColorAt(0.35, QColor("#a8441c"))
    iris.setColorAt(0.72, QColor("#ef9b3f"))
    iris.setColorAt(1.0, QColor("#ffe08a"))
    painter.setPen(QPen(QColor("#542713"), 1.8))
    painter.setBrush(QBrush(iris))
    painter.drawEllipse(QPointF(ix, iy), irx, iry)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(255, 224, 145, 95))
    painter.drawEllipse(QPointF(ix, iy + iry * 0.36), irx * 0.62, iry * 0.38)
    painter.setBrush(QColor("#3b1a10"))
    painter.drawEllipse(QPointF(ix, iy - iry * 0.02), irx * 0.34, iry * 0.46)
    painter.setBrush(QColor(255, 255, 250, 248))
    painter.drawEllipse(QPointF(ix - irx * 0.35, iy - iry * 0.42), irx * 0.28, iry * 0.24)
    painter.setBrush(QColor(255, 250, 230, 215))
    painter.drawEllipse(QPointF(ix + irx * 0.38, iy + iry * 0.34), irx * 0.13, iry * 0.11)
    if sparkle > 0.01:
        sx, sy, sr = ix + irx * 0.36, iy - iry * 0.40, 4.2 + 2.0 * sparkle
        star = QPainterPath()
        star.moveTo(sx, sy - sr)
        star.quadTo(sx + sr * 0.18, sy - sr * 0.18, sx + sr, sy)
        star.quadTo(sx + sr * 0.18, sy + sr * 0.18, sx, sy + sr)
        star.quadTo(sx - sr * 0.18, sy + sr * 0.18, sx - sr, sy)
        star.quadTo(sx - sr * 0.18, sy - sr * 0.18, sx, sy - sr)
        painter.setBrush(QColor(255, 255, 255, int(180 + 70 * sparkle)))
        painter.drawPath(star)
    painter.restore()
    lid = QPainterPath()
    lid.moveTo(-rx, 0.5)
    lid.cubicTo(-rx * 0.72, top_y * 1.15, rx * 0.72, top_y * 1.15, rx, 0.5)
    painter.setPen(QPen(QColor("#462316"), 3.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    painter.setBrush(Qt.NoBrush)
    painter.drawPath(lid)
    ox = -rx if side < 0 else rx
    wing = QPainterPath()
    wing.moveTo(ox, 0.5)
    wing.quadTo(ox + (-5.0 if side < 0 else 5.0), -1.0, ox + (-7.0 if side < 0 else 7.0), -4.5)
    painter.setPen(QPen(QColor("#462316"), 2.6, Qt.SolidLine, Qt.RoundCap))
    painter.drawPath(wing)
    lower = QPainterPath()
    lower.moveTo(-rx * 0.72, bot_y * 0.72)
    lower.quadTo(0.0, bot_y * 0.98, rx * 0.72, bot_y * 0.72)
    painter.setPen(QPen(QColor("#6b3521"), 1.5, Qt.SolidLine, Qt.RoundCap))
    painter.setBrush(Qt.NoBrush)
    painter.drawPath(lower)
    if openness > 0.45:
        crease = QPainterPath()
        crease.moveTo(-rx * 0.60, top_y * 1.02 - 4.5)
        crease.quadTo(0.0, top_y * 1.15 - 7.5, rx * 0.60, top_y * 1.02 - 4.5)
        painter.setPen(QPen(QColor(120, 78, 60, 115), 1.4, Qt.SolidLine, Qt.RoundCap))
        painter.drawPath(crease)
    painter.restore()


def _draw_brows(painter: QPainter, geom: RigFaceGeometry, preset: _Preset) -> None:
    for cx, side in ((geom.left_eye[0], -1), (geom.right_eye[0], 1)):
        painter.save()
        painter.translate(cx, geom.brow_y - preset.brow_raise)
        painter.rotate(preset.brow_tilt * (-side) * 0.35)
        path = QPainterPath()
        path.moveTo(-13.5, 2.0)
        path.quadTo(0.0, -3.0, 13.5, 1.0)
        painter.setPen(QPen(QColor(112, 66, 44, 205), 2.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)
        painter.restore()


def _draw_mouth(painter: QPainter, mx: float, my: float, mouth: str, mouth_open: float) -> None:
    painter.save()
    painter.setPen(QPen(QColor("#7c3d2b"), 2.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    if mouth in {"smile", "small_smile"}:
        w = 8.5 if mouth == "smile" else 6.5
        path = QPainterPath()
        path.moveTo(mx - w, my - 1.5)
        path.quadTo(mx, my + 5.0, mx + w, my - 1.5)
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)
    elif mouth == "flat":
        painter.drawLine(QPointF(mx - 5.0, my + 1.0), QPointF(mx + 5.0, my + 1.0))
    elif mouth == "pout":
        path = QPainterPath()
        path.moveTo(mx - 6.0, my + 3.4)
        path.quadTo(mx, my - 3.0, mx + 6.0, my + 3.4)
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)
    elif mouth == "sleep":
        path = QPainterPath()
        path.moveTo(mx - 5.0, my)
        path.quadTo(mx, my + 3.2, mx + 5.0, my)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor("#7c3d2b"), 2.4, Qt.SolidLine, Qt.RoundCap))
        painter.drawPath(path)
    elif mouth in {"o", "small_o"}:
        rx, ry = (5.6, 7.2) if mouth == "o" else (4.0, 5.0)
        painter.setBrush(QColor("#8d3a2e"))
        painter.setPen(QPen(QColor("#6e3024"), 2.0))
        painter.drawEllipse(QPointF(mx, my + 2.0), rx, ry)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#f39a90"))
        painter.drawEllipse(QPointF(mx, my + 4.4), rx * 0.58, ry * 0.34)
    elif mouth == "yawn":
        grow = 0.88 + 0.12 * _clamp(mouth_open, 0.0, 1.0)
        painter.setBrush(QColor("#8d3a2e"))
        painter.setPen(QPen(QColor("#6e3024"), 2.2))
        painter.drawEllipse(QPointF(mx, my + 4.0), 8.6 * grow, 12.0 * grow)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#f39a90"))
        painter.drawEllipse(QPointF(mx, my + 9.0 * grow), 5.4 * grow, 4.0 * grow)
    elif mouth in {"open_smile", "chew"}:
        op = 1.0 if mouth == "open_smile" else max(0.15, mouth_open)
        h = 7.5 + 6.0 * op
        w = 11.5
        path = QPainterPath()
        path.moveTo(mx - w, my - 2.0)
        path.quadTo(mx, my - 5.0 + 1.0 * (1.0 - op), mx + w, my - 2.0)
        path.quadTo(mx, my - 2.0 + h * 1.9, mx - w, my - 2.0)
        painter.setBrush(QColor("#9a3d30"))
        painter.setPen(QPen(QColor("#6e3024"), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawPath(path)
        painter.save()
        painter.setClipPath(path)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#f49a8e"))
        painter.drawEllipse(QPointF(mx, my + 6.0), 7.5, 5.0)
        painter.restore()
        painter.setPen(QPen(QColor("#6e3024"), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)
    painter.restore()


def _draw_face(painter: QPainter, geom: RigFaceGeometry, visual: RigVisual) -> None:
    preset = visual.preset
    painter.save()
    painter.setPen(Qt.NoPen)
    for bx, by in (geom.blush_left, geom.blush_right):
        grad = QRadialGradient(QPointF(bx, by), 17.0)
        grad.setColorAt(0.0, QColor(244, 112, 102, int(92 * preset.blush)))
        grad.setColorAt(0.55, QColor(244, 122, 110, int(46 * preset.blush)))
        grad.setColorAt(1.0, QColor(244, 122, 110, 0))
        painter.setBrush(QBrush(grad))
        painter.drawEllipse(QPointF(bx, by), 17.0, 9.5)
    painter.restore()
    _draw_brows(painter, geom, preset)
    if preset.eye_mode == "closed":
        open_l = open_r = 0.0
    else:
        open_l = open_r = preset.eye_open * (1.0 - visual.blink)
    if preset.eye_mode == "wink":
        _draw_eye(painter, geom.left_eye[0], geom.left_eye[1], -1, geom.eye_rx, geom.eye_ry,
                  open_l, visual.gaze_x, visual.gaze_y, preset.sparkle, happy_arc=False)
        _draw_eye(painter, geom.right_eye[0], geom.right_eye[1], 1, geom.eye_rx, geom.eye_ry,
                  0.0, visual.gaze_x, visual.gaze_y, 0.0, happy_arc=False)
    else:
        happy = preset.eye_mode == "happy"
        eyes = ((geom.left_eye, -1, open_l), (geom.right_eye, 1, open_r))
        for (cx, cy), side, op in eyes:
            _draw_eye(painter, cx, cy, side, geom.eye_rx, geom.eye_ry, op,
                      visual.gaze_x, visual.gaze_y, preset.sparkle, happy_arc=happy)
    _draw_mouth(painter, geom.mouth[0], geom.mouth[1], preset.mouth, visual.mouth_open)


def _apply_body_transform(painter: QPainter, assets: RigAssets, visual: RigVisual) -> None:
    px, py = assets.body_pivot
    painter.translate(visual.body_dx, 0.0)
    painter.translate(px, py)
    painter.rotate(visual.body_tilt)
    painter.translate(-px, -py)


def _apply_head_transform(painter: QPainter, assets: RigAssets, visual: RigVisual) -> None:
    px, py = assets.head_pivot
    painter.translate(visual.head_dx, visual.head_dy)
    painter.translate(px, py)
    painter.rotate(visual.head_tilt)
    painter.translate(-px, -py)


def _paint_rig_canvas(painter: QPainter, w: float, h: float, frame: PoseFrame, assets: RigAssets) -> None:
    """Draw the 512px rig mapped onto a ``w x h`` stage after global transform."""
    visual = resolve_rig_visual(frame)
    painter.save()
    painter.translate(-w * 0.5, -h * 0.5)
    painter.scale(w / CANVAS, h / CANVAS)
    glow = _clamp(frame.glow, 0.0, 1.0)
    if glow > 0.02:
        rim_dx = -2.0 - _clamp(frame.yaw / 34.0) * 2.2
        rim_dy = -2.0 + _clamp(frame.pitch / 20.0) * 1.6
        painter.save()
        painter.setOpacity(min(0.78, 0.22 + 0.46 * glow))
        painter.translate(rim_dx, rim_dy)
        painter.save()
        _apply_body_transform(painter, assets, visual)
        painter.drawPixmap(0, 0, assets.rim("body"))
        painter.restore()
        painter.save()
        _apply_head_transform(painter, assets, visual)
        painter.drawPixmap(0, 0, assets.rim("head"))
        painter.restore()
        painter.restore()
    painter.save()
    _apply_body_transform(painter, assets, visual)
    painter.drawPixmap(0, 0, assets.layer("body"))
    if glow > 0.02:
        sweep = math.sin(float(frame.phase) * 1.6 + frame.dx * 18.0)
        painter.setOpacity(min(0.58, 0.12 + 0.34 * glow + 0.05 * sweep))
        shift = _clamp(frame.yaw / 45.0) * CANVAS * 0.08 + sweep * CANVAS * 0.035
        painter.drawPixmap(QRectF(shift, 0.0, CANVAS, CANVAS), assets.sheen("body"), QRectF(0, 0, CANVAS, CANVAS))
    painter.restore()
    painter.save()
    _apply_head_transform(painter, assets, visual)
    painter.drawPixmap(0, 0, assets.layer("head"))
    _draw_face(painter, assets.face, visual)
    if glow > 0.02:
        sweep = math.sin(float(frame.phase) * 1.6 - 0.4)
        painter.setOpacity(min(0.42, 0.08 + 0.26 * glow + 0.04 * sweep))
        shift = _clamp(frame.yaw / 45.0) * CANVAS * 0.06 + sweep * CANVAS * 0.03
        painter.drawPixmap(QRectF(shift, 0.0, CANVAS, CANVAS), assets.sheen("head"), QRectF(0, 0, CANVAS, CANVAS))
    painter.restore()
    painter.restore()


def draw_rig_character(painter: QPainter, w: float, h: float, frame: PoseFrame, assets: RigAssets) -> None:
    """Paint a rig-equipped pet; called by ``pet_render.draw_character``."""
    painter.save()
    painter.translate(w * 0.5 + frame.dx * w, h * 0.5 + frame.dy * h)
    foot_y = h * (FOOT_ANCHOR_Y - 0.5)
    painter.translate(0.0, foot_y)
    painter.rotate(frame.rotation)
    sx = frame.scale_x * (-1.0 if frame.mirror else 1.0)
    painter.scale(sx, frame.scale_y)
    painter.translate(0.0, -foot_y)
    _paint_rig_canvas(painter, w, h, frame, assets)
    painter.restore()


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