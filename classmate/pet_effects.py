"""Vector particle effects drawn around the pet (stars, notes, ball, zzz…)."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen

from .pet_animations import get_action

CORAL = QColor("#E56B46")
TEAL = QColor("#2E8B84")
GOLD = QColor("#E8AF3C")
CREAM = QColor("#FFF7EA")
PINK = QColor("#F28FA0")
BROWN = QColor("#6B4C3B")
INK = QColor("#4A382D")


def _with_alpha(color: QColor, alpha: float) -> QColor:
    out = QColor(color)
    out.setAlpha(int(max(0, min(255, alpha * 255))))
    return out


def _star_path(x: float, y: float, r: float, inner: float = 0.42) -> QPainterPath:
    path = QPainterPath()
    for i in range(8):
        angle = -math.pi / 2 + i * math.pi / 4
        radius = r if i % 2 == 0 else r * inner
        px = x + math.cos(angle) * radius
        py = y + math.sin(angle) * radius
        if i == 0:
            path.moveTo(px, py)
        else:
            path.lineTo(px, py)
    path.closeSubpath()
    return path


def _heart_path(x: float, y: float, r: float) -> QPainterPath:
    path = QPainterPath()
    path.moveTo(x, y + r * 0.9)
    path.cubicTo(x - r * 1.5, y - r * 0.1, x - r * 0.6, y - r * 1.15, x, y - r * 0.35)
    path.cubicTo(x + r * 0.6, y - r * 1.15, x + r * 1.5, y - r * 0.1, x, y + r * 0.9)
    path.closeSubpath()
    return path


def _draw_sparkles(painter: QPainter, w: float, h: float, t: float, _duration: float, count: int = 4) -> None:
    painter.setPen(Qt.NoPen)
    anchors = ((0.18, 0.24, CORAL), (0.82, 0.28, TEAL), (0.76, 0.15, GOLD), (0.22, 0.48, GOLD))
    for i in range(count):
        fx, fy, color = anchors[i % len(anchors)]
        pulse = 0.55 + 0.45 * math.sin(t * 8.0 + i * 1.3)
        x = w * fx + math.sin(t * 2.4 + i) * w * 0.012
        y = h * fy - math.sin(t * 5.0 + i) * h * 0.02
        painter.setBrush(_with_alpha(color, 0.85 * pulse))
        painter.drawPath(_star_path(x, y, w * (0.028 + 0.012 * pulse)))


def _draw_stars(painter: QPainter, w: float, h: float, t: float, duration: float) -> None:
    _draw_sparkles(painter, w, h, t, duration, count=3)
    painter.setPen(Qt.NoPen)
    for i in range(4):
        phase = ((t / duration) * 1.4 + i * 0.24) % 1.0
        side = -1 if i % 2 else 1
        x = w * (0.5 + side * (0.22 + 0.10 * phase))
        y = h * (0.52 - 0.36 * phase)
        color = (GOLD, CORAL, TEAL, PINK)[i % 4]
        painter.setBrush(_with_alpha(color, 1.0 - phase))
        painter.drawPath(_star_path(x, y, w * (0.025 + 0.012 * math.sin(phase * math.pi))))


def _draw_note(painter: QPainter, x: float, y: float, size: float, color: QColor, alpha: float) -> None:
    pen = QPen(_with_alpha(color, alpha), max(1.6, size * 0.16))
    pen.setCapStyle(Qt.RoundCap)
    painter.setPen(pen)
    painter.setBrush(_with_alpha(color, alpha))
    head = QRectF(x - size * 0.34, y - size * 0.10, size * 0.55, size * 0.42)
    painter.save()
    painter.translate(x, y)
    painter.rotate(-20)
    painter.drawEllipse(head)
    painter.restore()
    stem_x = x + size * 0.22
    painter.drawLine(QPointF(stem_x, y + size * 0.04), QPointF(stem_x, y - size * 0.92))
    flag = QPainterPath()
    flag.moveTo(stem_x, y - size * 0.92)
    flag.quadTo(stem_x + size * 0.52, y - size * 0.72, stem_x + size * 0.34, y - size * 0.38)
    painter.setBrush(Qt.NoBrush)
    painter.drawPath(flag)


def _draw_notes(painter: QPainter, w: float, h: float, t: float, duration: float) -> None:
    painter.save()
    colors = (CORAL, TEAL, GOLD)
    for i in range(3):
        phase = ((t / max(0.4, duration)) * 1.25 + i * 0.29) % 1.0
        side = -1 if i % 2 == 0 else 1
        x = w * (0.5 + side * (0.27 + 0.7 * 0.08 * math.sin(phase * math.tau + i)))
        y = h * (0.48 - 0.28 * phase)
        _draw_note(painter, x + math.sin(phase * math.tau * 1.3 + i) * w * 0.02, y, w * 0.085, colors[i], 1.0 - phase * 0.85)
    painter.restore()


def _draw_hearts(painter: QPainter, w: float, h: float, t: float, duration: float) -> None:
    painter.setPen(Qt.NoPen)
    colors = (PINK, CORAL, PINK, GOLD)
    for i in range(4):
        phase = ((t / max(0.5, duration)) * 1.2 + i * 0.25) % 1.0
        side = -1 if i % 2 == 0 else 1
        x = w * (0.5 + side * (0.20 + 0.05 * i * 0.4 + 0.02 * math.sin(phase * 6.0 + i)))
        y = h * (0.55 - 0.30 * phase)
        r = w * (0.026 + 0.010 * math.sin(phase * math.pi))
        painter.setBrush(_with_alpha(colors[i], 1.0 - phase * 0.9))
        painter.drawPath(_heart_path(x, y, r))


def _draw_shuttle(painter: QPainter, w: float, h: float, t: float, duration: float) -> None:
    hp = (t / max(0.2, duration / 2.0)) % 1.0
    x = w * (0.25 + 0.08 * hp)
    y = h * (0.60 - 0.34 * math.sin(math.pi * hp))
    size = w * 0.085
    painter.save()
    painter.translate(x, y)
    painter.rotate(-25 + 70 * hp)
    painter.setPen(QPen(_with_alpha(BROWN, 0.75), max(1.2, w * 0.009)))
    for i, angle in enumerate((-24, 0, 24)):
        painter.save()
        painter.rotate(angle)
        feather = QPainterPath()
        feather.moveTo(0, -size * 0.1)
        feather.cubicTo(-size * 0.30, -size * 0.55, -size * 0.16, -size * 0.95, 0, -size * 1.1)
        feather.cubicTo(size * 0.16, -size * 0.95, size * 0.30, -size * 0.55, 0, -size * 0.1)
        painter.setBrush(_with_alpha((CREAM, TEAL, GOLD)[i], 0.96))
        painter.drawPath(feather)
        painter.restore()
    painter.setPen(QPen(_with_alpha(BROWN, 0.8), max(1.2, w * 0.009)))
    painter.setBrush(CORAL)
    painter.drawEllipse(QPointF(0, 0), size * 0.28, size * 0.28)
    painter.setBrush(_with_alpha(CREAM, 0.75))
    painter.setPen(Qt.NoPen)
    painter.drawEllipse(QPointF(-size * 0.07, -size * 0.08), size * 0.08, size * 0.08)
    painter.restore()


def _draw_ball(painter: QPainter, w: float, h: float, t: float, duration: float) -> None:
    hp = (t / max(0.3, duration / 2.0)) % 1.0
    x = w * (0.5 + 0.025 * math.sin(math.tau * hp))
    y = h * (0.30 - 0.21 * math.sin(math.pi * hp))
    r = w * 0.058
    painter.save()
    painter.setPen(QPen(_with_alpha(BROWN, 0.78), max(1.3, w * 0.010)))
    painter.setBrush(CORAL)
    painter.drawEllipse(QPointF(x, y), r, r)
    painter.setPen(Qt.NoPen)
    painter.setBrush(_with_alpha(CREAM, 0.92))
    painter.drawPath(_star_path(x - r * 0.12, y - r * 0.12, r * 0.42))
    painter.setBrush(_with_alpha(GOLD, 0.85))
    painter.drawEllipse(QPointF(x + r * 0.42, y + r * 0.36), r * 0.16, r * 0.16)
    painter.restore()


def _draw_crumbs(painter: QPainter, w: float, h: float, t: float, _duration: float) -> None:
    painter.setPen(QPen(_with_alpha(BROWN, 0.55), max(1.0, w * 0.007)))
    for i in range(6):
        phase = ((t * 1.6 + i * 0.17) % 1.0)
        side = -1 if i % 2 else 1
        x = w * (0.36 + side * 0.035 * i + 0.02 * math.sin(phase * 5.0 + i))
        y = h * (0.55 - 0.15 * phase + 0.03 * math.cos(phase * 6.0))
        painter.setBrush(_with_alpha(CREAM if i % 3 else GOLD, 1.0 - phase * 0.85))
        painter.drawEllipse(QPointF(x, y), w * 0.014, w * 0.010)


def _draw_pages(painter: QPainter, w: float, h: float, t: float, duration: float) -> None:
    painter.save()
    for i in range(3):
        phase = ((t / max(0.6, duration)) * 1.1 + i * 0.31) % 1.0
        side = -1 if i % 2 == 0 else 1
        x = w * (0.5 + side * (0.20 + 0.08 * phase))
        y = h * (0.50 - 0.24 * phase)
        painter.save()
        painter.translate(x, y)
        painter.rotate(side * (18 + 40 * phase) + math.sin(phase * 6.0) * 8)
        pen = QPen(_with_alpha(BROWN, 0.7), max(1.1, w * 0.008))
        painter.setPen(pen)
        painter.setBrush(_with_alpha(CREAM, 1.0 - phase * 0.8))
        rect = QRectF(-w * 0.035, -w * 0.045, w * 0.07, w * 0.09)
        painter.drawRoundedRect(rect, w * 0.012, w * 0.012)
        painter.setPen(QPen(_with_alpha((CORAL, TEAL, GOLD)[i], 0.85), max(1.0, w * 0.007)))
        painter.drawLine(rect.left() + w * 0.012, rect.top() + w * 0.025, rect.right() - w * 0.012, rect.top() + w * 0.025)
        painter.drawLine(rect.left() + w * 0.012, rect.top() + w * 0.045, rect.right() - w * 0.020, rect.top() + w * 0.045)
        painter.restore()
    painter.restore()


def _draw_zzz(painter: QPainter, w: float, h: float, t: float, _duration: float) -> None:
    painter.save()
    font = QFont("Segoe UI", max(8, int(w * 0.070)), QFont.Bold)
    painter.setFont(font)
    for i in range(3):
        phase = (t * 0.34 + i * 0.33) % 1.0
        alpha = max(0.0, 0.78 * (1.0 - phase))
        painter.setPen(_with_alpha(QColor("#4E7C86"), alpha))
        x = w * (0.68 + i * 0.035) + math.sin(phase * 5.0) * w * 0.01
        y = h * (0.39 - phase * 0.14)
        painter.drawText(QPointF(x, y), "z" if i % 2 else "Z")
    painter.restore()


def _draw_dots(painter: QPainter, w: float, h: float, t: float, _duration: float) -> None:
    painter.save()
    for i in range(3):
        phase = (t * 0.8 - i * 0.17) % 1.0
        r = w * (0.014 + 0.0045 * i)
        alpha = 0.85 * (1.0 - 0.55 * phase)
        x = w * (0.74 + i * 0.048)
        y = h * (0.27 - phase * 0.045)
        painter.setPen(QPen(_with_alpha(BROWN, min(0.75, alpha)), max(1.2, w * 0.007)))
        painter.setBrush(_with_alpha(CREAM, alpha))
        painter.drawEllipse(QPointF(x, y), r, r)
    painter.restore()


def _draw_rings(painter: QPainter, w: float, h: float, t: float, _duration: float) -> None:
    painter.save()
    painter.setBrush(Qt.NoBrush)
    center = QPointF(w * 0.57, h * 0.33)
    for i in range(2):
        phase = (t * 0.8 + i * 0.5) % 1.0
        radius = w * (0.08 + 0.15 * phase)
        painter.setPen(QPen(_with_alpha(TEAL, 0.45 * (1.0 - phase)), max(1.8, w * 0.012)))
        painter.drawEllipse(center, radius, radius)
    painter.restore()


def _draw_anger(painter: QPainter, w: float, h: float, t: float, _duration: float) -> None:
    painter.save()
    pulse = 0.75 + 0.25 * math.sin(t * 10.0)
    x, y = w * 0.74, h * 0.26
    size = w * 0.035 * pulse
    pen = QPen(_with_alpha(QColor("#D94B45"), 0.92), max(1.8, w * 0.013))
    pen.setCapStyle(Qt.RoundCap)
    painter.setPen(pen)
    for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
        path = QPainterPath()
        path.moveTo(x + sx * size * 0.2, y + sy * size * 0.15)
        path.quadTo(x + sx * size * 0.9, y + sy * size * 0.35, x + sx * size * 1.0, y + sy * size * 0.95)
        painter.drawPath(path)
    painter.setPen(Qt.NoPen)
    painter.setBrush(_with_alpha(CREAM, 0.55))
    painter.drawEllipse(QPointF(w * 0.22, h * 0.42), w * 0.025 * pulse, w * 0.018 * pulse)
    painter.restore()


def _draw_burst(painter: QPainter, w: float, h: float, t: float, duration: float) -> None:
    p = max(0.0, min(1.0, t / max(0.15, duration)))
    ease = 1.0 - (1.0 - p) ** 3
    cx, cy = w * 0.5, h * 0.50
    radius = w * (0.10 + 0.30 * ease)
    painter.setBrush(Qt.NoBrush)
    pen = QPen(_with_alpha(CORAL, (1.0 - p) * 0.75), max(1.2, w * 0.010))
    painter.setPen(pen)
    painter.drawEllipse(QPointF(cx, cy), radius, radius)
    painter.setPen(Qt.NoPen)
    for i in range(6):
        angle = -math.pi / 2 + i * math.tau / 6 + 0.25
        dist = radius * (0.92 + 0.08 * math.sin(i * 1.7))
        x = cx + math.cos(angle) * dist
        y = cy + math.sin(angle) * dist * 0.86
        color = (GOLD, CORAL, TEAL)[i % 3]
        painter.setBrush(_with_alpha(color, (1.0 - p) * 0.95))
        painter.drawPath(_star_path(x, y, w * (0.020 + 0.012 * (1.0 - p))))


_EFFECTS = {
    "sparkles": _draw_sparkles,
    "stars": _draw_stars,
    "notes": _draw_notes,
    "hearts": _draw_hearts,
    "shuttle": _draw_shuttle,
    "ball": _draw_ball,
    "crumbs": _draw_crumbs,
    "pages": _draw_pages,
    "zzz": _draw_zzz,
    "dots": _draw_dots,
    "rings": _draw_rings,
    "anger": _draw_anger,
    "burst": _draw_burst,
}


def draw_effects(painter: QPainter, w: float, h: float, action_key: str, t: float, duration: float) -> None:
    spec = get_action(action_key)
    fn = _EFFECTS.get(spec.effect)
    if fn is None:
        return
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)
    fn(painter, w, h, max(0.0, t), max(0.1, duration))
    painter.restore()