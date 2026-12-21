"""Cut-out puppet renderer for the desktop pet ``rig`` skin.

Every layer (ribbons, legs, skirt, torso, head, arms) is cut from the SAME
approved trial painting (see ``scripts/build_xiaoye_rig.py``), so outlines,
lighting and proportions line up pixel-for-pixel.  Runtime draw order:

    ribbons -> legs -> skirt -> torso -> head -> face patch -> blink -> arms -> fx

Arms pivot at the shoulders, legs at the hips and the skirt at the waist, so
actions actually wave, step, kick, bounce and stretch instead of rocking the
whole sprite.  Three extra full-charge poses from the trial expression sheet
(surprised / wink / yawn) are used as complete sprites for the matching
actions.  Expressions only replace eye/mouth features on the trial face, and
blinking is a real eyelid patch rather than a face swap.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPixmap

from .pet_animations import FOOT_ANCHOR_Y, PoseFrame

CANVAS = 512.0
_EXPR_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,19}$")
_GAZE_NAME_RE = re.compile(r"^[nsew]{1,2}$")
_POSE_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,19}$")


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
            eye_rx=float(raw.get("eye_rx", 24.0)),
            eye_ry=float(raw.get("eye_ry", 22.0)),
            brow_y=float(raw.get("brow_y", 166.0)),
            mouth=_pair(raw.get("mouth"), "face.mouth"),
            blush_left=_pair(raw.get("blush_left"), "face.blush_left"),
            blush_right=_pair(raw.get("blush_right"), "face.blush_right"),
        )


class RigAssets:
    """Loaded trial-derived puppet layers, face patches, gaze heads and poses."""

    def __init__(
        self,
        *,
        head: QPixmap,
        body: QPixmap,
        torso: QPixmap | None = None,
        skirt: QPixmap | None = None,
        arms: dict[str, QPixmap] | None = None,
        legs: dict[str, QPixmap] | None = None,
        ribbons: dict[str, QPixmap] | None = None,
        poses: dict[str, QPixmap] | None = None,
        patches: dict[str, QPixmap] | None = None,
        blink_patch: QPixmap | None = None,
        gaze: dict[str, QPixmap] | None = None,
        face: RigFaceGeometry,
        head_pivot: tuple[float, float],
        body_pivot: tuple[float, float],
        ribbon_pivots: dict[str, tuple[float, float]] | None = None,
        arm_pivots: dict[str, tuple[float, float]] | None = None,
        skirt_pivot: tuple[float, float] | None = None,
        leg_pivots: dict[str, tuple[float, float]] | None = None,
    ) -> None:
        if head.isNull() or body.isNull():
            raise ValueError("rig.json: 缺少头/身体图层")
        self.head = head
        self.body = body
        self.torso = torso if torso is not None and not torso.isNull() else body
        self.skirt = skirt
        self.arms = dict(arms or {})
        self.legs = dict(legs or {})
        self.ribbons = dict(ribbons or {})
        self.poses = dict(poses or {})
        self.patches = dict(patches or {})
        self.blink_patch = blink_patch
        self.gaze = dict(gaze or {})
        self.face = face
        self.head_pivot = head_pivot
        self.body_pivot = body_pivot
        self.ribbon_pivots = dict(ribbon_pivots or {})
        self.arm_pivots = dict(arm_pivots or {})
        self.skirt_pivot = skirt_pivot or (body_pivot[0], 326.0)
        self.leg_pivots = dict(leg_pivots or {})
        self._preview: dict[tuple[str, int], QPixmap] = {}
        self._full: dict[str, QPixmap] = {}

    @classmethod
    def load(cls, root: Path | str, manifest_rel: str = "rig.json") -> "RigAssets":
        folder = Path(root)
        data = json.loads((folder / manifest_rel).read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("schema_version") != 1:
            raise ValueError("rig.json: schema_version 必须为 1")
        layers = data.get("layers")
        pivots = data.get("pivots")
        if not isinstance(layers, dict) or not isinstance(pivots, dict):
            raise ValueError("rig.json: 缺少 layers/pivots")
        head = QPixmap(str(_safe_rel(folder, layers.get("head"), "layers.head")))
        body = QPixmap(str(_safe_rel(folder, layers.get("body"), "layers.body")))
        if head.isNull() or body.isNull():
            raise ValueError("rig.json: 图层图片无法读取")
        if head.width() != head.height() or body.width() != body.height() or body.size() != head.size():
            raise ValueError("rig.json: 图层必须是同尺寸正方形画布")

        def load_checked(raw, name: str) -> QPixmap:
            pix = QPixmap(str(_safe_rel(folder, raw, name)))
            if pix.isNull() or pix.size() != head.size():
                raise ValueError(f"rig.json: {name} 无法读取或尺寸不一致")
            return pix

        def load_map(key: str, allowed: tuple[str, ...] | None = None) -> dict[str, QPixmap]:
            out: dict[str, QPixmap] = {}
            raw = layers.get(key)
            if isinstance(raw, dict):
                for name, rel in raw.items():
                    if allowed is not None and name not in allowed:
                        raise ValueError(f"rig.json: layers.{key} 键不合法：{name!r}")
                    if not isinstance(name, str) or not _POSE_NAME_RE.fullmatch(name):
                        raise ValueError(f"rig.json: layers.{key} 键不合法：{name!r}")
                    out[name] = load_checked(rel, f"layers.{key}.{name}")
            return out

        torso = None
        if layers.get("torso") is not None:
            torso = load_checked(layers.get("torso"), "layers.torso")
        skirt = None
        if layers.get("skirt") is not None:
            skirt = load_checked(layers.get("skirt"), "layers.skirt")
        arms = load_map("arms", ("left", "right"))
        legs = load_map("legs", ("left", "right"))
        ribbons = load_map("ribbons", ("left", "right"))
        poses = load_map("poses")

        patches: dict[str, QPixmap] = {}
        raw_exprs = layers.get("expressions")
        if isinstance(raw_exprs, dict):
            for name, rel in raw_exprs.items():
                if not isinstance(name, str) or not _EXPR_NAME_RE.fullmatch(name):
                    raise ValueError(f"rig.json: 表情名不合法：{name!r}")
                if name == "neutral":
                    continue
                patches[name] = load_checked(rel, f"layers.expressions.{name}")

        blink_patch = None
        if layers.get("blink") is not None:
            blink_patch = load_checked(layers.get("blink"), "layers.blink")

        gaze: dict[str, QPixmap] = {}
        raw_gaze = layers.get("gaze")
        if isinstance(raw_gaze, dict):
            for name, rel in raw_gaze.items():
                if not isinstance(name, str) or not _GAZE_NAME_RE.fullmatch(name):
                    raise ValueError(f"rig.json: 视线方向不合法：{name!r}")
                gaze[name] = load_checked(rel, f"layers.gaze.{name}")

        def pivots_for(keys: tuple[str, ...]) -> dict[str, tuple[float, float]]:
            return {name: _pair(pivots.get(key), f"pivots.{key}") for name, key in keys}

        return cls(
            head=head,
            body=body,
            torso=torso,
            skirt=skirt,
            arms=arms,
            legs=legs,
            ribbons=ribbons,
            poses=poses,
            patches=patches,
            blink_patch=blink_patch,
            gaze=gaze,
            face=RigFaceGeometry.from_manifest(data.get("face")),
            head_pivot=_pair(pivots.get("head"), "pivots.head"),
            body_pivot=_pair(pivots.get("body"), "pivots.body"),
            ribbon_pivots=pivots_for((("left", "ribbon_left"), ("right", "ribbon_right"))) if ribbons else {},
            arm_pivots=pivots_for((("left", "arm_left"), ("right", "arm_right"))) if arms else {},
            skirt_pivot=_pair(pivots.get("skirt"), "pivots.skirt") if skirt is not None else None,
            leg_pivots=pivots_for((("left", "leg_left"), ("right", "leg_right"))) if legs else {},
        )

    def layer_pixmap(self, key: str) -> QPixmap:
        if key == "body":
            return self.body
        if key == "head":
            return self.head
        if key.startswith("ribbon:"):
            return self.ribbons.get(key.split(":", 1)[1], self.head)
        if key.startswith("gaze:"):
            return self.gaze.get(key.split(":", 1)[1], self.head)
        name = key.split(":", 1)[1] if key.startswith("head:") else key
        return self.patches.get(name, self.head)

    def head_pixmap(self, gaze_key: str) -> QPixmap:
        if gaze_key and gaze_key in self.gaze:
            return self.gaze[gaze_key]
        return self.head

    def full_pixmap(self, expression: str) -> QPixmap:
        """Static composition for tray/card avatars (uses the whole body layer)."""
        cached = self._full.get(expression)
        if cached is not None:
            return cached
        out = QPixmap(self.body.size())
        out.fill(Qt.transparent)
        p = QPainter(out)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        for name in ("left", "right"):
            if name in self.ribbons:
                p.drawPixmap(0, 0, self.ribbons[name])
        p.drawPixmap(0, 0, self.body)
        p.drawPixmap(0, 0, self.head)
        patch = self.patches.get(expression)
        if patch is not None:
            p.drawPixmap(0, 0, patch)
        p.end()
        self._full[expression] = out
        return out

    def preview_pixmap(self, pose: str = "idle", size: int = 512) -> QPixmap:
        key = (pose, size)
        cached = self._preview.get(key)
        if cached is None:
            cached = QPixmap.fromImage(render_rig_preview(self, size=size, pose=pose))
            self._preview[key] = cached
        return cached


_EXPR_BY_POSE: dict[str, str] = {
    "idle": "neutral",
    "wave": "wink",
    "happy": "happy",
    "jump": "happy",
    "spin": "happy",
    "dance": "happy",
    "wiggle": "happy",
    "think": "think",
    "listen": "listen",
    "sleep": "sleep",
    "yawn": "yawn",
    "stretch": "yawn",
    "eat": "eat",
    "icecream": "eat",
    "read": "think",
    "kick": "happy",
    "ball": "happy",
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
    "bounce": "happy",
    "drag": "surprised",
}
_BLINKABLE = {"neutral"}
_FX_BY_POSE: dict[str, str] = {
    "wave": "sparkle",
    "happy": "sparkle",
    "jump": "sparkle",
    "spin": "sparkle",
    "dance": "note",
    "wiggle": "note",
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
# Actions that use a complete alternate pose sprite from the trial sheet.
_SPRITE_BY_POSE: dict[str, str] = {
    "surprised": "surprised",
    "yawn": "yawn",
    "wave": "wink",
}


@dataclass(frozen=True)
class RigVisual:
    expression: str
    blink: float
    gaze: str
    head_tilt: float
    head_dy: float
    head_sx: float
    head_sy: float
    ribbon_left: float
    ribbon_right: float
    tilt: float
    dx: float
    dy: float
    scale_x: float
    scale_y: float
    fx: str
    arm_left: float = 0.0
    arm_right: float = 0.0
    skirt: float = 0.0
    leg_left: float = 0.0
    leg_right: float = 0.0
    pose_sprite: str = ""


def _pulse(t: float, center: float, width: float) -> float:
    u = abs((t - center) / (width * 0.5))
    if u >= 1.0:
        return 0.0
    return 0.5 * (1.0 + math.cos(math.pi * u))


def _blink_for(pose: str, t: float, expression: str) -> float:
    if expression not in _BLINKABLE:
        return 0.0
    if pose == "idle":
        return max(_pulse(t, 1.72, 0.15), _pulse(t, 3.46, 0.14))
    seed = sum(ord(ch) for ch in pose) % 7
    return _pulse(t, 0.85 + seed * 0.11, 0.14)


def _pose_motion(pose: str, t: float) -> tuple[float, float, float, float, float]:
    """Whole-body (tilt, dx, dy, sx, sy); pivot is at the feet."""
    breath = math.sin(t * 1.75)
    base = (
        0.55 * math.sin(t * 1.35) + 0.18 * math.sin(t * 2.5),
        0.45 * math.sin(t * 1.05 + 0.4),
        -0.55 * breath,
        1.0 - 0.007 * breath,
        1.0 + 0.011 * breath,
    )
    if pose == "wave":
        # Full-body wink/point sprite: two cheery bounces with a tilted sway.
        b = abs(math.sin(t * 5.1))
        return 2.4 * math.sin(t * 5.1 + 0.4), 2.0 * math.sin(t * 5.1), -2.8 * b, 1.0 - 0.014 * b, 1.0 + 0.028 * b
    if pose == "happy":
        hop = abs(math.sin(t * math.pi))
        return 1.2 * math.sin(t * math.pi), 0.0, -5.2 * hop, 1.0 - 0.026 * hop, 1.0 + 0.046 * hop
    if pose == "jump":
        hop = abs(math.sin(t * math.pi / 0.9))
        return 1.0 * math.sin(t * math.pi), 0.0, -6.4 * hop, 1.0 - 0.03 * hop, 1.0 + 0.06 * hop
    if pose == "spin":
        turn = abs(math.cos(t * math.pi * 2.0 / 0.75))
        return 0.8 * math.sin(t * 8.4), 0.0, -3.0 * turn, 0.74 + 0.26 * turn, 1.0 + 0.035 * (1.0 - turn)
    if pose == "dance":
        s = math.sin(t * 5.24)
        return 1.8 * s, 2.6 * s, -2.8 * abs(s), 1.0 - 0.013 * abs(s), 1.0 + 0.028 * abs(s)
    if pose == "wiggle":
        s = math.sin(t * 12.0)
        return 1.4 * s, 2.8 * s, -1.6 * abs(s), 1.0 - 0.010 * abs(s), 1.0 + 0.020 * abs(s)
    if pose == "kick":
        k = max(0.0, math.sin(t * 6.98))
        return -3.2 * k, -1.6 * k, -2.4 * k, 1.0 - 0.010 * k, 1.0 + 0.022 * k
    if pose == "ball":
        u = abs(math.sin(t * 8.57))
        return 0.8 * math.sin(t * 8.57), 0.0, -3.4 * u, 1.0 - 0.014 * u, 1.0 + 0.030 * u
    if pose == "stretch":
        rise = max(0.0, math.sin(t * math.pi / 2.4 * 0.5 + 0.2))
        return -1.4 * rise, 0.0, -2.6 * rise, 1.0 - 0.022 * rise, 1.0 + 0.07 * rise
    if pose == "think":
        return -1.2 + 0.6 * math.sin(t * 3.2), -0.8 + 0.5 * math.sin(t * 1.7), 0.4 * math.sin(t * 2.2), 1.0 - 0.006 * breath, 1.0 + 0.009 * breath
    if pose == "listen":
        return 1.0 + 0.6 * math.sin(t * 2.1), 0.6 * math.sin(t * 1.4), 0.8 * math.sin(t * 2.4), 1.0, 1.0 + 0.010 * math.sin(t * 2.4)
    if pose == "read":
        return 0.9 + 0.4 * math.sin(t * 1.6), 0.4, 0.8 + 0.5 * math.sin(t * 2.24), 1.0, 0.99 + 0.006 * math.sin(t * 2.24)
    if pose in {"sleep", "sleep_alt"}:
        s = math.sin(t * 1.25)
        return 1.0 + 0.4 * s, 0.0, 1.2 * s, 1.0 - 0.012 * s, 1.0 + 0.020 * s
    if pose in {"yawn", "surprised"}:
        s = math.sin(t * (3.1 if pose == "yawn" else 14.0))
        return 0.8 * s, 0.0, -1.2 * abs(s), 1.0 - 0.01 * abs(s), 1.0 + 0.022 * abs(s)
    if pose in {"eat", "eat_alt", "icecream"}:
        s = math.sin(t * (8.0 if pose == "icecream" else 8.8))
        return 0.8 * s, 0.0, -1.6 * abs(s), 1.0 - 0.010 * abs(s), 1.0 + 0.022 * abs(s)
    if pose == "shy":
        s = math.sin(t * 3.4)
        return 1.2 + 0.5 * s, 0.8 + 0.3 * s, 0.0, 1.0 - 0.008 * breath, 1.0 + 0.012 * breath
    if pose == "pout":
        s = math.sin(t * 8.8)
        return 1.4 * s, 1.2 * s, -1.0 * abs(s), 1.0, 1.0 + 0.014 * abs(s)
    return base


def _gaze_key(lx: float, ly: float) -> str:
    x = -1 if lx < -0.28 else (1 if lx > 0.28 else 0)
    y = -1 if ly < -0.32 else (1 if ly > 0.32 else 0)
    if x == 0 and y == 0:
        return ""
    if y == 0:
        return "e" if x > 0 else "w"
    if x == 0:
        return "s" if y > 0 else "n"
    return ("s" if y > 0 else "n") + ("e" if x > 0 else "w")


def _limb_motion(pose: str, t: float) -> tuple[float, float, float, float, float]:
    """Return (arm_left, arm_right, skirt, leg_left, leg_right) in degrees."""
    breath = math.sin(t * 1.75)
    arm_l = 1.4 + 1.0 * math.sin(t * 1.55 + 0.3)
    arm_r = 1.4 + 1.0 * math.sin(t * 1.55 + 1.2)
    skirt = 0.7 * math.sin(t * 1.45 + 0.4)
    leg_l = 0.0
    leg_r = 0.0
    if pose == "wave":
        s = math.sin(t * 10.2)
        arm_r = 74.0 + 14.0 * s
        arm_l = 6.0 + 2.0 * math.sin(t * 10.2 + 0.8)
        skirt = 3.2 * s
        leg_l = 1.5 + 1.0 * abs(s)
        leg_r = 1.5 + 1.0 * abs(s)
    elif pose in {"happy", "jump"}:
        hop = abs(math.sin(t * math.pi)) if pose == "happy" else abs(math.sin(t * math.pi / 0.9))
        arm_l = 30.0 * hop + 6.0
        arm_r = 30.0 * hop + 6.0
        skirt = 2.6 * math.sin(t * math.pi * 2.0)
        leg_l = 9.0 * hop
        leg_r = 9.0 * hop
    elif pose == "spin":
        turn = abs(math.cos(t * math.pi * 2.0 / 0.75))
        arm_l = 22.0 + 8.0 * turn
        arm_r = 22.0 + 8.0 * turn
        skirt = 5.0 * math.sin(t * math.pi * 4.0)
        leg_l = 3.0 * turn
        leg_r = 3.0 * turn
    elif pose == "dance":
        s = math.sin(t * 5.24)
        arm_l = 27.0 + 24.0 * s
        arm_r = 27.0 - 24.0 * s
        skirt = 6.0 * s
        leg_l = 7.0 * max(0.0, s)
        leg_r = 7.0 * max(0.0, -s)
    elif pose == "wiggle":
        s = math.sin(t * 12.0)
        arm_l = 13.0 + 5.0 * s
        arm_r = 13.0 - 5.0 * s
        skirt = 8.0 * s
        leg_l = 3.5 * max(0.0, s)
        leg_r = 3.5 * max(0.0, -s)
    elif pose == "kick":
        k = max(0.0, math.sin(t * 6.98))
        arm_l = 18.0 + 10.0 * k
        arm_r = 18.0 + 10.0 * k
        skirt = -6.0 * k
        leg_r = 23.0 * k
        leg_l = 1.5 * k
    elif pose == "ball":
        u = math.sin(t * 8.57)
        arm_l = 46.0 + 16.0 * u
        arm_r = 46.0 + 16.0 * u
        skirt = 2.0 * math.sin(t * 8.57 + 0.6)
        leg_l = 4.0 * abs(u)
        leg_r = 4.0 * abs(u)
    elif pose == "stretch":
        rise = max(0.0, math.sin(t * math.pi / 2.4 * 0.5 + 0.2))
        arm_l = 104.0 * rise
        arm_r = 104.0 * rise
        skirt = 1.5 * math.sin(t * 1.2)
        leg_l = 1.5 * rise
        leg_r = 1.5 * rise
    elif pose == "think":
        arm_r = 24.0 + 2.0 * math.sin(t * 2.0)
        arm_l = 5.0 + 1.5 * breath
        skirt = 1.2 * math.sin(t * 1.4)
    elif pose == "listen":
        arm_l = 31.0 + 4.0 * math.sin(t * 2.5)
        arm_r = 5.0 + 1.5 * breath
        skirt = 1.4 * math.sin(t * 1.7 + 0.4)
        leg_l = 1.0
        leg_r = 1.0
    elif pose == "read":
        arm_l = 16.0 + 2.0 * math.sin(t * 2.24)
        arm_r = 16.0 + 2.0 * math.sin(t * 2.24 + 0.4)
        skirt = 1.0 * math.sin(t * 1.4)
    elif pose in {"sleep", "sleep_alt"}:
        arm_l = 1.0 + 0.8 * breath
        arm_r = 1.0 + 0.8 * breath
        skirt = 1.0 * math.sin(t * 1.25)
        leg_l = 1.0 * max(0.0, breath)
        leg_r = 1.0 * max(0.0, breath)
    elif pose == "yawn":
        arm_l = 3.0 + 1.0 * breath
        arm_r = 3.0 + 1.0 * breath
        skirt = 1.2 * math.sin(t * 1.25)
    elif pose in {"eat", "eat_alt", "icecream"}:
        s = math.sin(t * (8.0 if pose == "icecream" else 8.8))
        arm_r = 24.0 + 8.0 * s
        arm_l = 14.0 + 4.0 * s
        skirt = 2.4 * s
        leg_l = 2.0 * abs(s)
        leg_r = 2.0 * abs(s)
    elif pose == "shy":
        s = math.sin(t * 3.4)
        arm_l = 2.0 + 1.5 * s
        arm_r = 2.0 + 1.5 * s
        skirt = 2.6 * s
        leg_l = 1.5 * max(0.0, s)
        leg_r = 1.5 * max(0.0, s)
    elif pose == "pout":
        s = math.sin(t * 8.8)
        arm_l = 15.0 + 6.0 * abs(s)
        arm_r = 15.0 + 6.0 * abs(s)
        skirt = 4.5 * s
        leg_l = 7.0 * max(0.0, s)
        leg_r = 7.0 * max(0.0, -s)
    elif pose == "surprised":
        s = math.sin(t * 14.0)
        arm_l = 2.0 + 1.0 * abs(s)
        arm_r = 2.0 + 1.0 * abs(s)
        skirt = 1.6 * s
    return arm_l, arm_r, skirt, leg_l, leg_r


def resolve_rig_visual(frame: PoseFrame, available_poses: dict[str, QPixmap] | None = None) -> RigVisual:
    pose = _POSE_ALIAS.get(frame.pose, frame.pose)
    if pose not in _EXPR_BY_POSE:
        pose = "idle"
    expression = _EXPR_BY_POSE[pose]
    t = float(frame.phase)
    tilt, dx, dy, sx, sy = _pose_motion(pose, t)
    arm_l, arm_r, skirt, leg_l, leg_r = _limb_motion(pose, t)
    lx, ly = _clamp(frame.look_x), _clamp(frame.look_y)
    wind = _clamp(frame.wind)
    yaw = _clamp(frame.yaw / 34.0)
    pitch = _clamp(frame.pitch / 20.0)
    breath = math.sin(t * 1.75)

    # Secondary motion: head floats on the neck with a softer lagged pendulum;
    # ribbons trail behind the torso; lifted arms fan the skirt slightly.
    head_accent = {
        "wave": 3.2 * math.sin(t * 10.2 + 0.35),
        "happy": 2.6 * math.sin(t * math.pi * 2.0 + 0.4),
        "jump": 3.0 * math.sin(t * math.pi * 2.0 + 0.4),
        "dance": 3.4 * math.sin(t * 5.24 + 0.5),
        "wiggle": 3.8 * math.sin(t * 12.0 + 0.5),
        "kick": 2.6 * max(0.0, math.sin(t * 6.98)),
        "ball": 2.4 * math.sin(t * 8.57 + 0.4),
        "think": -3.2 + 1.2 * math.sin(t * 3.2 + 0.6),
        "listen": 3.8 + 1.0 * math.sin(t * 2.1 + 0.4),
        "sleep": 3.6 + 0.8 * math.sin(t * 1.25 + 0.5),
        "stretch": -2.6 + 1.2 * math.sin(t * 2.0 + 0.4),
        "yawn": -1.8 + 1.0 * math.sin(t * 2.5 + 0.5),
        "shy": 3.4 + 1.0 * math.sin(t * 3.4 + 0.6),
        "pout": 2.8 * math.sin(t * 8.8 + 0.4),
        "surprised": 1.6 * math.sin(t * 14.0 + 0.5),
        "spin": 2.0 * math.sin(t * 8.4 + 0.5),
        "eat": 1.6 * math.sin(t * 8.8 + 0.4),
        "icecream": 1.8 * math.sin(t * 8.0 + 0.4),
        "read": 1.6 + 0.8 * math.sin(t * 2.24 + 0.5),
    }.get(pose, 0.0)
    head_tilt = (
        -0.26 * tilt
        + 1.4 * math.sin(t * 1.25 + 0.85)
        + lx * 3.0
        + wind * -2.0
        + yaw * 1.0
        + head_accent
    )
    head_dy = 1.3 * math.sin(t * 1.75 - 0.55) + ly * 1.1 + pitch * 1.4
    if pose in {"read", "think"}:
        head_dy += 1.8
    if pose in {"sleep", "sleep_alt"}:
        head_dy += 2.0

    swing = {
        "wave": 5.6, "happy": 6.4, "jump": 6.8, "dance": 7.0, "wiggle": 7.4,
        "kick": 5.6, "ball": 5.4, "shy": 3.4, "pout": 4.6, "surprised": 5.0,
        "spin": 5.0, "eat": 4.4, "icecream": 4.6, "stretch": 4.2,
    }.get(pose, 3.0)
    ribbon_left = (
        swing * math.sin(t * 1.65 + 0.25)
        + 0.55 * head_accent
        - 0.35 * tilt
        + wind * 5.0
        - lx * 1.4
        - 0.25 * arm_l
    )
    ribbon_right = (
        -swing * math.sin(t * 1.65 + 0.95)
        + 0.55 * head_accent
        - 0.35 * tilt
        + wind * 5.8
        - lx * 1.9
        - 0.25 * arm_r
    )

    sprite = _SPRITE_BY_POSE.get(pose, "")
    if available_poses is not None and sprite not in available_poses:
        sprite = ""

    return RigVisual(
        expression=expression,
        blink=_clamp(_blink_for(pose, t, expression), 0.0, 1.0),
        gaze=_gaze_key(lx, ly),
        head_tilt=_clamp(head_tilt, -8.0, 8.0),
        head_dy=_clamp(head_dy, -4.0, 4.5),
        head_sx=1.0 - 0.007 * breath,
        head_sy=1.0 + 0.009 * breath,
        ribbon_left=_clamp(ribbon_left, -11.0, 11.0),
        ribbon_right=_clamp(ribbon_right, -11.0, 11.0),
        tilt=_clamp(tilt + lx * 2.6 + wind * -2.2 + yaw * 1.1, -6.5, 6.5),
        dx=_clamp(dx + lx * 2.2 + wind * -1.6 + yaw * 2.0, -5.0, 5.0),
        dy=_clamp(dy + ly * 1.4 + pitch * 1.2, -8.0, 7.0),
        scale_x=_clamp(sx, 0.72, 1.06),
        scale_y=_clamp(sy, 0.93, 1.09),
        fx=_FX_BY_POSE.get(pose, ""),
        arm_left=_clamp(arm_l, -10.0, 125.0),
        arm_right=_clamp(arm_r, -10.0, 125.0),
        skirt=_clamp(skirt, -9.0, 9.0),
        leg_left=_clamp(leg_l, -4.0, 22.0),
        leg_right=_clamp(leg_r, -4.0, 22.0),
        pose_sprite=sprite,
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
    for x, y, r, phase in specs:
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
        p.setPen(QPen(QColor(94, 142, 190, 235), 3.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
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
    for x0, phase in ((386.0, 0.0), (406.0, 1.9)):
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


def _apply_character_pose(p: QPainter, assets: RigAssets, visual: RigVisual) -> None:
    px, py = assets.body_pivot
    p.translate(visual.dx, visual.dy)
    p.translate(px, py)
    p.scale(visual.scale_x, visual.scale_y)
    p.rotate(visual.tilt)
    p.translate(-px, -py)


def _draw_ribbons(p: QPainter, assets: RigAssets, visual: RigVisual) -> None:
    for name, angle in (("left", visual.ribbon_left), ("right", visual.ribbon_right)):
        layer = assets.ribbons.get(name)
        if layer is None:
            continue
        px, py = assets.ribbon_pivots.get(name, assets.head_pivot)
        p.save()
        p.translate(px, py)
        p.rotate(angle)
        p.translate(-px, -py)
        p.drawPixmap(0, 0, layer)
        p.restore()


def _draw_pivoted(p: QPainter, layer: QPixmap, pivot: tuple[float, float], angle: float) -> None:
    px, py = pivot
    p.save()
    p.translate(px, py)
    p.rotate(angle)
    p.translate(-px, -py)
    p.drawPixmap(0, 0, layer)
    p.restore()


def _draw_body(p: QPainter, assets: RigAssets, visual: RigVisual) -> None:
    if assets.skirt is not None:
        _draw_pivoted(p, assets.skirt, assets.skirt_pivot, visual.skirt)
    if assets.legs:
        for name, angle in (("left", visual.leg_left), ("right", visual.leg_right)):
            layer = assets.legs.get(name)
            if layer is None:
                continue
            pivot = assets.leg_pivots.get(name, (_leg_default_x(name), 397.0))
            _draw_pivoted(p, layer, pivot, angle if name == "left" else -angle)
    p.drawPixmap(0, 0, assets.torso)


def _leg_default_x(name: str) -> float:
    return 232.0 if name == "left" else 286.0


def _draw_head(p: QPainter, assets: RigAssets, visual: RigVisual) -> None:
    px, py = assets.head_pivot
    p.save()
    p.translate(0.0, visual.head_dy)
    p.translate(px, py)
    p.scale(visual.head_sx, visual.head_sy)
    p.rotate(visual.head_tilt)
    p.translate(-px, -py)
    p.drawPixmap(0, 0, assets.head_pixmap(visual.gaze))
    patch = assets.patches.get(visual.expression)
    if patch is not None:
        p.drawPixmap(0, 0, patch)
    if visual.blink > 0.02 and assets.blink_patch is not None:
        p.setOpacity(visual.blink)
        p.drawPixmap(0, 0, assets.blink_patch)
        p.setOpacity(1.0)
    p.restore()


def _draw_arms(p: QPainter, assets: RigAssets, visual: RigVisual) -> None:
    for name, angle in (("left", visual.arm_left), ("right", visual.arm_right)):
        layer = assets.arms.get(name)
        if layer is None:
            continue
        pivot = assets.arm_pivots.get(name, (201.0 if name == "left" else 316.0, 284.0))
        _draw_pivoted(p, layer, pivot, angle if name == "left" else -angle)


def _paint_rig_canvas(p: QPainter, w: float, h: float, frame: PoseFrame, assets: RigAssets) -> None:
    visual = resolve_rig_visual(frame, assets.poses if assets.poses else None)
    p.save()
    p.translate(-w * 0.5, -h * 0.5)
    p.scale(w / CANVAS, h / CANVAS)
    p.save()
    _apply_character_pose(p, assets, visual)
    sprite = assets.poses.get(visual.pose_sprite) if visual.pose_sprite else None
    if sprite is not None:
        p.drawPixmap(0, 0, sprite)
    else:
        _draw_ribbons(p, assets, visual)
        _draw_body(p, assets, visual)
        _draw_head(p, assets, visual)
        if assets.arms:
            _draw_arms(p, assets, visual)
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
    frame = PoseFrame(pose=pose, phase=phase, look_x=look_x, look_y=look_y)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
    painter.translate(size * 0.5, size * 0.5)
    _paint_rig_canvas(painter, float(size), float(size), frame, assets)
    painter.end()
    return image