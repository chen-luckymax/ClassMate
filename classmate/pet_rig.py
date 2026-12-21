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
from collections import OrderedDict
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
        clips: dict[str, dict] | None = None,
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
        self.clips: dict[str, dict] = dict(clips or {})
        self._clip_sheets: OrderedDict[str, QPixmap] = OrderedDict()
        self._preview: dict[tuple[str, int], QPixmap] = {}
        self._full: dict[str, QPixmap] = {}

    def clip_pixmap(self, name: str) -> QPixmap | None:
        """Lazily load and LRU-cache a clip atlas (keeps memory bounded)."""
        meta = self.clips.get(name)
        if not meta:
            return None
        pix = self._clip_sheets.get(name)
        if pix is not None:
            self._clip_sheets.move_to_end(name)
            return pix
        raw = meta.get("sheet_path")
        if raw is None:
            return None
        pix = QPixmap(str(raw))
        if pix.isNull():
            return None
        self._clip_sheets[name] = pix
        while len(self._clip_sheets) > 2:
            self._clip_sheets.popitem(last=False)
        return pix

    def has_clip(self, action_key: str) -> bool:
        return _CLIP_FOR_ACTION.get(action_key, action_key) in self.clips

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

        clips: dict[str, dict] = {}
        raw_clips = data.get("clips")
        if isinstance(raw_clips, dict):
            for name, raw in raw_clips.items():
                if not isinstance(name, str) or not _POSE_NAME_RE.fullmatch(name) or not isinstance(raw, dict):
                    raise ValueError(f"rig.json: clips.{name!r} 不合法")
                rel = Path(str(raw.get("sheet", "")).strip())
                if rel.is_absolute() or rel.suffix.lower() not in {".png", ".webp"} or any(
                    p in {"", ".", ".."} for p in rel.parts
                ):
                    raise ValueError(f"rig.json: clips.{name}.sheet 路径不合法")
                sheet_path = (folder / rel).resolve()
                try:
                    sheet_path.relative_to(folder.resolve())
                except ValueError as exc:
                    raise ValueError(f"rig.json: clips.{name}.sheet 越出皮肤目录") from exc
                frames = int(raw.get("frames", 0))
                fps = float(raw.get("fps", 0))
                cols = int(raw.get("cols", 0))
                rows = int(raw.get("rows", 0))
                tile = int(raw.get("tile", 0))
                canvas = int(raw.get("canvas", 0))
                if (
                    frames <= 0 or not 8 <= fps <= 60 or cols <= 0 or rows <= 0
                    or rows * cols < frames or tile <= 0 or canvas <= 0
                ):
                    raise ValueError(f"rig.json: clips.{name} 元数据不合法")
                clips[name] = {
                    **raw,
                    "frames": frames,
                    "fps": fps,
                    "cols": cols,
                    "rows": rows,
                    "tile": tile,
                    "canvas": canvas,
                    "duration": float(raw.get("duration", frames / fps)),
                    "sheet_path": sheet_path,
                }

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
            clips=clips,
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
    "wave": "happy",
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
# Actions that use a complete alternate pose sprite from the trial sheets.
_SPRITE_BY_POSE: dict[str, str] = {
    "surprised": "surprised",
    "yawn": "yawn",
    "wave": "wave",
    "happy": "cheer",
    "jump": "cheer",
    "spin": "dance",
    "dance": "dance",
    "wiggle": "dance",
    "kick": "kick",
    "ball": "ball",
    "stretch": "stretch",
    "eat": "eat",
    "icecream": "icecream",
    "read": "read",
    "think": "think",
    "listen": "listen",
    "shy": "shy",
}
# Actions drawn as a 4-frame same-character flipbook: pose -> (sequence, seconds per frame).
_FRAME_SEQUENCE: dict[str, tuple[str, float]] = {
    "wave": ("wave", 0.16),
    "dance": ("dance", 0.30),
    "wiggle": ("dance", 0.175),
}
# Dense 24fps AI-video action clips (dsh-pet style).  Aliases let neighbouring
# actions share a suitable clip instead of dropping back to a single still pose.
_CLIP_FOR_ACTION: dict[str, str] = {
    "wave": "wave",
    "happy": "happy",
    "jump": "happy",
    "spin": "dance",
    "dance": "dance",
    "wiggle": "wiggle",
    "kick": "kick",
    "ball": "ball",
    "stretch": "stretch",
    "yawn": "stretch",
    "eat": "eat",
    "icecream": "icecream",
    "read": "read",
    "think": "think",
    "shy": "shy",
}
CLIP_FADE_IN = 0.16
CLIP_FADE_OUT = 0.24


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
    clip: str = ""
    clip_frame: int = 0
    clip_opacity: float = 1.0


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


def _grounded_hop(p: float) -> tuple[float, float]:
    """Return (lift 0..1, squash) for a weighty crouch-hop-land cycle."""
    p = p % 1.0
    if p < 0.16:
        return 0.0, 0.040 * math.sin(0.5 * math.pi * p / 0.16)
    if p < 0.80:
        u = (p - 0.16) / 0.64
        lift = math.sin(math.pi * u)
        return lift, 0.040 * (1.0 - u) ** 3 - 0.020 * lift
    u = (p - 0.80) / 0.20
    return 0.0, 0.050 * math.sin(math.pi * min(1.0, u / 0.60)) * (1.0 - 0.4 * u)


def _pose_motion(pose: str, t: float, action: str = "") -> tuple[float, float, float, float, float]:
    """Grounded whole-body (tilt, dx, dy, sx, sy) in 512-canvas units.

    Feet stay planted: vertical motion is reserved for real hops with a
    crouch/landing squash, and all idle/action sway is intentionally small.
    """
    breath = math.sin(t * 1.6)
    base = (
        0.18 * math.sin(t * 1.1),
        0.10 * math.sin(t * 0.9 + 0.4),
        0.0,
        1.0 - 0.002 * breath,
        1.0 + 0.004 * breath,
    )
    if pose == "wave":
        s = math.sin(t * 5.2)
        return 0.70 * s, 0.45 * s, 0.0, 1.0, 1.0 + 0.003 * abs(s)
    if pose in {"happy", "jump"}:
        if action == "bounce":
            p = min(1.0, max(0.0, t / 0.55))
            lift = math.sin(math.pi * p)
            return 0.4 * math.sin(math.tau * p), 0.0, -10.0 * lift, 1.0 + 0.02 * lift, 1.0 + 0.015 * lift
        lift, squash = _grounded_hop(t)
        return 0.45 * math.sin(math.tau * (t % 1.0)), 0.0, -16.0 * lift, 1.0 + 0.65 * squash, 1.0 - squash
    if pose == "spin":
        turn = abs(math.cos(t * math.pi * 2.0 / 0.75))
        return 0.45 * math.sin(t * 8.4), 0.0, 0.0, 0.84 + 0.16 * turn, 1.0 + 0.012 * (1.0 - turn)
    if pose == "dance":
        s = math.sin(t * math.tau / 1.2)
        dip = abs(s)
        return 1.45 * s, 0.90 * s, 0.0, 1.0 + 0.006 * dip, 1.0 - 0.010 * dip
    if pose == "wiggle":
        s = math.sin(t * math.tau / 0.36)
        dip = abs(s)
        return 1.65 * s, 0.80 * s, 0.0, 1.0 + 0.004 * dip, 1.0 - 0.007 * dip
    if pose == "kick":
        k = max(0.0, math.sin(t * 6.98))
        return -1.4 * k, -0.7 * k, 0.0, 1.0 + 0.004 * k, 1.0 - 0.008 * k
    if pose == "ball":
        s = math.sin(t * math.tau / 1.1)
        return 0.75 * s, 0.40 * s, 0.0, 1.0, 1.0 - 0.006 * abs(s)
    if pose in {"stretch", "yawn"}:
        u = min(1.0, max(0.0, t / 2.4))
        rise = math.sin(math.pi * u)
        lift = 1.2 if pose == "stretch" else 0.7
        sy = 0.030 if pose == "stretch" else 0.020
        return 0.35 * rise, 0.0, -lift * rise, 1.0 - sy * 0.4 * rise, 1.0 + sy * rise
    if pose == "think":
        return -0.50 + 0.20 * math.sin(t * 2.0), 0.0, 0.0, 1.0 - 0.002 * breath, 1.0 + 0.004 * breath
    if pose == "listen":
        return 0.65 + 0.20 * math.sin(t * 2.1), 0.25, 0.0, 1.0, 1.0 + 0.004 * math.sin(t * 2.4)
    if pose == "read":
        return 0.30 * math.sin(t * 1.4), 0.0, 0.0, 1.0 - 0.002 * breath, 1.0 + 0.004 * breath
    if pose == "shy":
        s = math.sin(t * 2.2)
        dip = abs(s)
        return 0.65 * s, 0.25 * s, 0.0, 1.0 + 0.003 * dip, 1.0 - 0.005 * dip
    if pose in {"eat", "icecream"}:
        s = math.sin(t * math.tau / (1.2 if pose == "icecream" else 1.05))
        dip = abs(s)
        return 0.35 * s, 0.0, -0.35 * dip, 1.0 + 0.004 * dip, 1.0 - 0.006 * dip
    if pose in {"sleep", "sleep_alt"}:
        s = math.sin(t * 1.8)
        return 0.45 + 0.20 * s, 0.0, 0.0, 1.0 - 0.003 * s, 1.0 + 0.005 * s
    if pose == "surprised":
        s = math.sin(t * 10.0)
        return 0.25 * s, 0.0, 0.0, 1.0, 1.0 + 0.005 * abs(s)
    if pose == "pout":
        s = math.sin(t * math.tau / 0.55)
        dip = abs(s)
        return 0.75 * s, 0.25 * s, 0.0, 1.0 + 0.005 * dip, 1.0 - 0.008 * dip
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
    """Return (arm_left, arm_right, skirt, leg_left, leg_right) in degrees.

    Only a tiny breathing drift remains: large arm rotations on the cut sleeves
    exposed hard seams, and raised-arm actions now use whole pose sprites.
    """
    arm_l = 0.75 + 0.45 * math.sin(t * 1.55 + 0.3)
    arm_r = 0.75 + 0.45 * math.sin(t * 1.55 + 1.1)
    skirt = 0.45 * math.sin(t * 1.45 + 0.4)
    return arm_l, arm_r, skirt, 0.0, 0.0


def resolve_rig_visual(
    frame: PoseFrame,
    available_poses: dict[str, QPixmap] | None = None,
    available_clips: dict[str, dict] | None = None,
) -> RigVisual:
    pose = _POSE_ALIAS.get(frame.pose, frame.pose)
    if pose not in _EXPR_BY_POSE:
        pose = "idle"
    expression = _EXPR_BY_POSE[pose]
    t = float(frame.phase)
    action = frame.action_key or ""
    clip_name = _CLIP_FOR_ACTION.get(action, "")
    clip_meta = available_clips.get(clip_name) if available_clips and clip_name else None
    if clip_meta:
        fps = float(clip_meta.get("fps", 24.0))
        frames = int(clip_meta.get("frames", 1))
        duration = float(clip_meta.get("duration", frames / max(1.0, fps)))
        idx = min(frames - 1, max(0, int(t * fps)))
        t_in = min(1.0, max(0.0, t / CLIP_FADE_IN)) if CLIP_FADE_IN > 0 else 1.0
        t_out = min(1.0, max(0.0, (duration - t) / CLIP_FADE_OUT)) if CLIP_FADE_OUT > 0 else 1.0
        k = max(0.0, min(t_in, t_out))
        opacity = k * k * (3.0 - 2.0 * k)
        return RigVisual(
            expression="neutral",
            blink=0.0,
            gaze=_gaze_key(_clamp(frame.look_x), _clamp(frame.look_y)),
            head_tilt=0.0,
            head_dy=0.0,
            head_sx=1.0,
            head_sy=1.0,
            ribbon_left=0.0,
            ribbon_right=0.0,
            tilt=0.0,
            dx=0.0,
            dy=0.0,
            scale_x=1.0,
            scale_y=1.0,
            fx=_FX_BY_POSE.get(pose, ""),
            clip=clip_name,
            clip_frame=idx,
            clip_opacity=opacity,
        )
    tilt, dx, dy, sx, sy = _pose_motion(pose, t, action)
    arm_l, arm_r, skirt, leg_l, leg_r = _limb_motion(pose, t)
    lx, ly = _clamp(frame.look_x), _clamp(frame.look_y)
    wind = _clamp(frame.wind)
    # The rig owns its own grounded motion; legacy 2.5D yaw/pitch are ignored.
    yaw = 0.0
    pitch = 0.0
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
    seq = _FRAME_SEQUENCE.get(pose)
    if sprite and seq is not None and available_poses is not None:
        seq_name, interval = seq
        if f"{seq_name}_0" in available_poses:
            sprite = f"{seq_name}_{int(t / interval) % 4}"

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
        tilt=_clamp(tilt + lx * 1.6 + wind * -1.4 + yaw * 0.8, -4.5, 4.5),
        dx=_clamp(dx + lx * 1.5 + wind * -1.0 + yaw * 1.4, -3.5, 3.5),
        dy=_clamp(dy + ly * 0.8 + pitch * 0.7, -24.0, 1.0),
        scale_x=_clamp(sx, 0.78, 1.04),
        scale_y=_clamp(sy, 0.94, 1.06),
        fx=_FX_BY_POSE.get(pose, ""),
        arm_left=_clamp(arm_l, -3.0, 3.0),
        arm_right=_clamp(arm_r, -3.0, 3.0),
        skirt=_clamp(skirt, -3.0, 3.0),
        leg_left=_clamp(leg_l, -2.0, 2.0),
        leg_right=_clamp(leg_r, -2.0, 2.0),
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
    base = assets.head if visual.expression != "neutral" else assets.head_pixmap(visual.gaze)
    p.drawPixmap(0, 0, base)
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


def _draw_layered(p: QPainter, assets: RigAssets, visual: RigVisual) -> None:
    _draw_ribbons(p, assets, visual)
    _draw_body(p, assets, visual)
    _draw_head(p, assets, visual)
    if assets.arms:
        _draw_arms(p, assets, visual)


def _paint_rig_canvas(
    p: QPainter, w: float, h: float, frame: PoseFrame, assets: RigAssets, visual: RigVisual | None = None
) -> None:
    if visual is None:
        visual = resolve_rig_visual(frame, assets.poses if assets.poses else None, assets.clips if assets.clips else None)
    p.save()
    p.translate(-w * 0.5, -h * 0.5)
    p.scale(w / CANVAS, h / CANVAS)
    clip_meta = assets.clips.get(visual.clip) if visual.clip else None
    sheet = assets.clip_pixmap(visual.clip) if clip_meta else None
    if sheet is not None and clip_meta is not None:
        opacity = max(0.0, min(1.0, float(visual.clip_opacity)))
        if opacity < 0.995:
            idle_visual = resolve_rig_visual(
                PoseFrame(pose="idle", phase=float(frame.phase), look_x=frame.look_x, look_y=frame.look_y),
                assets.poses if assets.poses else None,
                None,
            )
            p.save()
            _apply_character_pose(p, assets, idle_visual)
            _draw_layered(p, assets, idle_visual)
            p.restore()
        tile = float(clip_meta["tile"])
        cols = int(clip_meta["cols"])
        idx = max(0, int(visual.clip_frame))
        col, row = idx % cols, idx // cols
        src = QRectF(col * tile, row * tile, tile, tile)
        side = float(clip_meta.get("canvas", CANVAS))
        dst = QRectF(0.0, 0.0, side, side)
        p.save()
        p.setOpacity(opacity)
        p.drawPixmap(dst, sheet, src)
        p.restore()
        _draw_fx(p, visual, float(frame.phase))
        p.restore()
        return
    p.save()
    _apply_character_pose(p, assets, visual)
    sprite = assets.poses.get(visual.pose_sprite) if visual.pose_sprite else None
    if sprite is not None:
        p.drawPixmap(0, 0, sprite)
    else:
        _draw_layered(p, assets, visual)
    p.restore()
    _draw_fx(p, visual, float(frame.phase))
    p.restore()


def draw_rig_character(
    p: QPainter, w: float, h: float, frame: PoseFrame, assets: RigAssets, visual: RigVisual | None = None
) -> None:
    """Paint a rig-equipped pet; called by ``pet_render.draw_character``.

    The rig computes its own grounded motion inside the 512 canvas, so the
    legacy 2.5D ``frame.dx/dy/scale`` offsets and projective yaw/pitch are not
    applied here; only a small clamped lean from ``frame.rotation`` is kept.
    """
    if visual is None:
        visual = resolve_rig_visual(frame, assets.poses if assets.poses else None, assets.clips if assets.clips else None)
    p.save()
    p.translate(w * 0.5, h * 0.5)
    foot_y = h * (FOOT_ANCHOR_Y - 0.5)
    p.translate(0.0, foot_y)
    if frame.mirror:
        p.scale(-1.0, 1.0)
    lean = _clamp(frame.rotation * 0.22, -5.0, 5.0)
    if abs(lean) > 0.01:
        p.rotate(lean)
    p.translate(0.0, -foot_y)
    _paint_rig_canvas(p, w, h, frame, assets, visual)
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
    action_key: str | None = None,
) -> QImage:
    """Render a clean full-canvas rig frame for avatars, tests and previews."""
    image = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent if background is None else background)
    resolved_action = action_key if action_key is not None else (pose if pose in _CLIP_FOR_ACTION else "")
    frame = PoseFrame(pose=pose, phase=phase, look_x=look_x, look_y=look_y, action_key=resolved_action)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
    painter.translate(size * 0.5, size * 0.5)
    _paint_rig_canvas(painter, float(size), float(size), frame, assets)
    painter.end()
    return image