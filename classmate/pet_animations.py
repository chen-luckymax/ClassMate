"""Data-driven animation library for the ClassMate desktop pet (no Qt imports).

Each action pins one artwork pose plus a procedural motion curve and an optional
particle effect. Keeping the numbers here makes the action set easy to audit,
test headlessly, and extend without touching widget code.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

POSES: tuple[str, ...] = (
    "idle",
    "wave",
    "happy",
    "think",
    "listen",
    "sleep",
    "yawn",
    "stretch",
    "eat",
    "read",
    "dance",
    "kick",
    "ball",
    "shy",
    "pout",
    "surprised",
    "icecream",
)
SPRITE_FILES: dict[str, str] = {pose: f"xiaoye_{pose}.png" for pose in POSES}
# Extra expression / action-beat frames that are not standalone poses but
# participate in keyframe timelines (idle blink + mid-action frames).
FRAME_FILES: dict[str, str] = {
    "idle_blink": "xiaoye_idle_blink.png",
    "wave_alt": "xiaoye_wave_alt.png",
    "eat_alt": "xiaoye_eat_alt.png",
    "sleep_alt": "xiaoye_sleep_alt.png",
    "jump_alt": "xiaoye_jump_alt.png",
}
IMAGE_FILES: dict[str, str] = {**SPRITE_FILES, **FRAME_FILES}
CANVAS_SIZE = 512
# Normalised foot anchor shared by every original artwork so squash, stretch
# and rotation pivot around the ground contact instead of the sprite centre.
FOOT_ANCHOR_X = 0.5
FOOT_ANCHOR_Y = 0.955
POSE_FADE_SECONDS = 0.10
PET_SIZES: list[tuple[str, int]] = [
    ("迷你", 96),
    ("小", 112),
    ("标准", 136),
    ("大", 168),
]


@dataclass(frozen=True)
class Keyframe:
    """A timed alternate artwork frame inside a loop (relative seconds)."""

    pose: str
    start: float
    end: float
    fade: float = 0.07


@dataclass(frozen=True)
class PoseFrame:
    pose: str
    scale_x: float = 1.0
    scale_y: float = 1.0
    rotation: float = 0.0
    dx: float = 0.0
    dy: float = 0.0
    mirror: bool = False
    shadow: float = 1.0
    yaw: float = 0.0       # degrees around vertical axis (2.5D perspective turn)
    pitch: float = 0.0     # degrees around horizontal axis (subtle 2.5D nod)
    glow: float = 0.0      # 0..1 rim-light / specular highlight pulse
    prev_pose: str = ""    # optional outgoing pose for a short cross-fade
    blend: float = 1.0     # 0..1 weight of ``pose`` during a cross-fade
    wind: float = 0.0      # -1..1 layered hair / ribbon follow-through amount
    phase: float = 0.0     # local action seconds; drives moving specular sheen


# Artist-drawn beat frames that share a silhouette with their base pose, so a
# short additive cross-fade reads as motion rather than a ghosted double body.
FADEABLE_FRAME_PAIRS: frozenset[frozenset[str]] = frozenset(
    {
        frozenset(("idle", "idle_blink")),
        frozenset(("wave", "wave_alt")),
        frozenset(("eat", "eat_alt")),
        frozenset(("sleep", "sleep_alt")),
        frozenset(("happy", "jump_alt")),
    }
)


def can_crossfade_frames(from_pose: str, to_pose: str) -> bool:
    return frozenset((from_pose, to_pose)) in FADEABLE_FRAME_PAIRS


@dataclass(frozen=True)
class ActionSpec:
    key: str
    label: str
    pose: str
    duration: float
    motion: str
    effect: str = ""
    lines: tuple[str, ...] = ()
    in_idle: bool = False
    weight: float = 1.0
    loop: bool = False
    menu: bool = True
    emoji: str = ""
    keyframes: tuple[Keyframe, ...] = ()


_DEFAULT = {
    "scale_x": 1.0,
    "scale_y": 1.0,
    "rotation": 0.0,
    "dx": 0.0,
    "dy": 0.0,
    "mirror": False,
    "shadow": 1.0,
    "yaw": 0.0,
    "pitch": 0.0,
    "glow": 0.35,
    "wind": 0.0,
}


def _p(**overrides) -> dict:
    out = dict(_DEFAULT)
    out.update(overrides)
    return out


# --------------------------------------------------------------------------
# Animator kit: easing, damped follow-through and secondary-motion lag.
# Every helper stays a pure function of time so poses remain testable.
# --------------------------------------------------------------------------

ENABLE_PRINCIPLES = True   # module switch; the preview tool flips it for A/B
ANTICIPATION = 0.12        # share of a one-shot action spent dipping first
FOLLOW_LAG = 0.07          # seconds the hair / ribbon trail behind the body
SETTLE_START = 0.55        # share of the action after which the pose settles
SETTLE_FREQ = 2.4          # Hz of the follow-through wobble
SETTLE_DECAY = 5.5         # 1/s damping of the follow-through wobble


def _clamp(value: float, low: float, high: float) -> float:
    return low if value < low else (high if value > high else value)


def ease_out_cubic(x: float) -> float:
    x = _clamp(x, 0.0, 1.0)
    return 1.0 - (1.0 - x) ** 3


def ease_in_out(x: float) -> float:
    x = _clamp(x, 0.0, 1.0)
    return x * x * (3.0 - 2.0 * x)


def damped_osc(t: float, freq: float = SETTLE_FREQ, decay: float = SETTLE_DECAY) -> float:
    """Damped cosine: 1.0 at t=0, overshoots, then settles to 0."""
    if t < 0.0:
        return 0.0
    return math.exp(-decay * t) * math.cos(math.tau * freq * t)


def _micro(seed: int, index: int) -> float:
    """Deterministic pseudo-random in [-1, 1]; seed 0 keeps legacy behaviour."""
    if not seed:
        return 0.0
    return random.Random(seed * 7919 + index * 104729).uniform(-1.0, 1.0)


def apply_principles(
    spec: ActionSpec,
    t: float,
    p: float,
    params: dict,
    prev_params: dict | None,
    *,
    one_shot: bool,
    seed: int = 0,
) -> dict:
    """Layer anticipation, follow-through, lag and volume on a builder result."""
    out = dict(params)

    # 1) anticipation: a small counter-move before the action commits
    if one_shot and p < ANTICIPATION:
        k = math.sin(math.pi * p / ANTICIPATION)
        out["scale_y"] = out.get("scale_y", 1.0) - 0.030 * k
        out["scale_x"] = out.get("scale_x", 1.0) + 0.024 * k
        out["dy"] = out.get("dy", 0.0) + 0.016 * k

    # 2) follow-through: damped settle once the pose has landed
    if one_shot and p > SETTLE_START:
        wob = damped_osc(t - spec.duration * SETTLE_START)
        out["dy"] = out.get("dy", 0.0) + 0.010 * wob
        out["rotation"] = out.get("rotation", 0.0) + 1.6 * wob
        out["scale_y"] = out.get("scale_y", 1.0) + 0.012 * wob

    # 3) secondary motion: hair / ribbon trail the body by FOLLOW_LAG
    if prev_params is not None:
        vx = (out.get("dx", 0.0) - prev_params.get("dx", 0.0)) / FOLLOW_LAG
        vr = (out.get("rotation", 0.0) - prev_params.get("rotation", 0.0)) / FOLLOW_LAG
        trail = _clamp(-(vx * 1.4 + vr * 0.05), -1.0, 1.0)
        out["wind"] = _clamp(0.55 * out.get("wind", 0.0) + 0.85 * trail, -1.0, 1.0)

    # 4) volume preservation: stretching thins the body, squashing widens it
    sy = out.get("scale_y", 1.0)
    sx = out.get("scale_x", 1.0)
    out["scale_x"] = 1.0 + (sx - 1.0) - 0.45 * (sy - 1.0)

    # 5) idle micro-motion: irregular breathing and slow weight shifts
    if spec.key == "idle" and seed:
        a, b, c = _micro(seed, 1), _micro(seed, 2), _micro(seed, 3)
        out["rotation"] = out.get("rotation", 0.0) + 0.9 * a * math.sin(math.tau * t / (5.5 + 1.5 * b))
        out["dx"] = out.get("dx", 0.0) + 0.004 * c * math.sin(math.tau * t / 7.3)
        out["yaw"] = out.get("yaw", 0.0) + 1.6 * b * math.sin(math.tau * t / (6.1 + 1.2 * a))
        out["wind"] = _clamp(out.get("wind", 0.0) + 0.18 * a * math.sin(math.tau * t / 4.4), -1.0, 1.0)
    return out


def _breathe(spec: ActionSpec, t: float, p: float) -> dict:
    s = math.sin(math.tau * t / 3.2)
    s2 = math.sin(math.tau * t / 5.2)
    s3 = math.sin(math.tau * (t + 0.7) / 4.1)
    return _p(
        scale_x=1.0 + 0.012 * s - 0.004 * s3,
        scale_y=1.0 + 0.018 * s,
        rotation=1.2 * s2 + 0.35 * s3,
        dx=0.006 * s3,
        dy=0.006 * s,
        shadow=1.0 - 0.06 * s,
        yaw=2.0 * s3,
        pitch=0.9 * s2,
        glow=0.32 + 0.12 * s,
        wind=0.52 * s2 + 0.24 * s3,
    )


def _wave(spec: ActionSpec, t: float, p: float) -> dict:
    phase = math.tau * t / 1.1
    s = math.sin(phase)
    hop = abs(s)
    settle = math.sin(math.pi * min(1.0, p * 1.15))
    return _p(
        dx=0.018 * s,
        dy=-0.042 * hop * settle,
        rotation=4.8 * s,
        scale_x=1.0 + 0.016 * hop,
        scale_y=1.0 + 0.022 * hop,
        shadow=1.0 - 0.14 * hop,
        yaw=8.0 * s,
        pitch=2.6 * hop,
        glow=0.55 + 0.3 * hop,
        wind=0.42 * s + 0.18 * hop,
    )


def _bounce_motion(spec: ActionSpec, t: float, p: float, *, hops: int, amp: float, tilt: float, squash: bool) -> dict:
    hp = (t / spec.duration * hops) % 1.0
    h = math.sin(math.pi * hp)
    # ease the landing: slight anticipation squash and a follow-through overshoot
    eased = math.sin(math.pi * hp) ** 0.85
    idx = int(t / spec.duration * hops) % 2
    sq = 0.0
    if squash:
        if hp < 0.12:
            sq = max(0.0, 1.0 - hp / 0.12)
        elif hp > 0.88:
            sq = max(0.0, (hp - 0.88) / 0.12)
    return _p(
        dy=-amp * eased + 0.012 * sq,
        rotation=(tilt if idx == 0 else -tilt) * hp,
        scale_x=1.0 + 0.035 * h + (0.060 * sq if squash else 0.0),
        scale_y=1.0 + 0.052 * h - (0.075 * sq if squash else 0.0),
        shadow=1.0 - 0.38 * h,
        yaw=(7.0 if idx == 0 else -7.0) * math.sin(math.pi * hp),
        pitch=3.5 * h,
        glow=0.42 + 0.45 * h,
        wind=0.44 * h + 0.16 * math.sin(2.0 * math.pi * hp),
    )


def _cheer(spec: ActionSpec, t: float, p: float) -> dict:
    return _bounce_motion(spec, t, p, hops=2, amp=0.13, tilt=5.0, squash=False)


def _jump(spec: ActionSpec, t: float, p: float) -> dict:
    return _bounce_motion(spec, t, p, hops=2, amp=0.16, tilt=6.5, squash=True)


def _spin(spec: ActionSpec, t: float, p: float) -> dict:
    angle = math.tau * p
    sn = math.sin(angle)
    lift = math.sin(math.pi * p)
    side = abs(sn)
    # 2.5D turn in perspective: squeeze and swing with yaw instead of mirroring
    # the whole artwork (which would swap the star clip and ribbons L/R).
    return _p(
        dx=0.016 * sn,
        scale_x=1.0 - 0.22 * side,
        scale_y=1.0 + 0.040 * lift,
        rotation=4.5 * lift + 5.8 * sn,
        dy=-0.105 * lift,
        shadow=1.0 - 0.30 * lift,
        yaw=34.0 * sn,
        pitch=5.5 * lift,
        glow=0.62 + 0.34 * lift,
        wind=0.52 * sn + 0.22 * lift,
    )


def _dance(spec: ActionSpec, t: float, p: float) -> dict:
    phase = math.tau * (t / spec.duration) * 3.0
    s = math.sin(phase)
    bounce = abs(s)
    settle = math.sin(math.pi * p) ** 0.5
    return _p(
        dx=0.058 * s * settle,
        dy=-0.068 * bounce,
        rotation=9.5 * s,
        scale_x=1.0 + 0.018 * bounce,
        scale_y=1.0 - 0.024 * math.cos(2.0 * phase),
        shadow=1.0 - 0.28 * bounce,
        yaw=16.0 * s,
        pitch=4.0 * math.cos(2.0 * phase),
        glow=0.5 + 0.35 * bounce,
        wind=0.58 * s + 0.14 * math.sin(2.0 * phase),
    )


def _wiggle(spec: ActionSpec, t: float, p: float) -> dict:
    phase = math.tau * (t / spec.duration) * 4.0
    s = math.sin(phase)
    return _p(
        dx=0.040 * s,
        dy=-0.012 * abs(s),
        rotation=7.2 * s,
        scale_x=1.0 + 0.018 * math.sin(2.0 * phase),
        scale_y=1.0 - 0.014 * math.sin(2.0 * phase),
        shadow=1.0 - 0.07 * abs(s),
        yaw=12.0 * s,
        pitch=2.0 * math.sin(2.0 * phase),
        glow=0.48 + 0.16 * abs(s),
        wind=0.48 * s,
    )


def _kick(spec: ActionSpec, t: float, p: float) -> dict:
    cyc = t / (spec.duration / 2.0)
    idx = int(cyc) % 2
    hp = cyc % 1.0
    k = math.sin(math.pi * hp) ** 0.9
    sign = -1.0 if idx == 0 else 1.0
    return _p(
        dx=0.022 * sign * k,
        dy=-0.050 * k,
        rotation=5.2 * sign * k,
        scale_x=1.0 + 0.022 * k,
        scale_y=1.0 + 0.016 * k,
        shadow=1.0 - 0.16 * k,
        yaw=11.0 * sign * k,
        pitch=4.0 * k,
        glow=0.5 + 0.28 * k,
        wind=0.38 * sign * k,
    )


def _ball(spec: ActionSpec, t: float, p: float) -> dict:
    cyc = t / (spec.duration / 2.0)
    hp = cyc % 1.0
    up = math.sin(math.pi * hp)
    s = math.sin(math.tau * hp)
    catch = max(0.0, 1.0 - min(hp, 1.0 - hp) / 0.12)
    return _p(
        dx=0.028 * s,
        dy=-0.056 * up + 0.012 * catch,
        rotation=3.4 * s,
        scale_x=1.0 + 0.024 * up + 0.052 * catch,
        scale_y=1.0 + 0.024 * up - 0.062 * catch,
        shadow=1.0 - 0.24 * up,
        yaw=7.0 * s,
        pitch=6.0 * up,
        glow=0.5 + 0.3 * up,
        wind=0.36 * up + 0.16 * s,
    )


def _stretch(spec: ActionSpec, t: float, p: float) -> dict:
    s = math.sin(math.pi * p) ** 0.85
    return _p(
        scale_x=1.0 - 0.045 * s,
        scale_y=1.0 + 0.095 * s,
        dy=-0.034 * s,
        rotation=2.8 * math.sin(math.tau * p),
        shadow=1.0 - 0.11 * s,
        yaw=-4.0 * s,
        pitch=-5.0 * s,
        glow=0.45 + 0.35 * s,
        wind=0.26 * math.sin(math.tau * p + 0.5),
    )


def _yawn(spec: ActionSpec, t: float, p: float) -> dict:
    s = math.sin(math.pi * p) ** 0.85
    return _p(
        scale_x=1.0 + 0.016 * math.sin(math.tau * p),
        scale_y=1.0 + 0.062 * s,
        dx=0.018 * math.sin(math.tau * p),
        dy=-0.038 * s,
        rotation=4.2 * math.sin(math.tau * p),
        shadow=1.0 - 0.11 * s,
        yaw=5.0 * math.sin(math.tau * p),
        pitch=-4.0 * s,
        glow=0.38 + 0.22 * s,
        wind=0.24 * math.sin(math.tau * p + 0.8),
    )


def _sleep(spec: ActionSpec, t: float, p: float) -> dict:
    s = math.sin(math.tau * t / 3.4)
    s2 = math.sin(math.tau * t / 6.0)
    return _p(
        scale_x=1.0 + 0.018 * s,
        scale_y=1.0 + 0.040 * s,
        dy=0.015 * s,
        rotation=2.8 * s2,
        shadow=1.0 - 0.07 * s,
        yaw=3.0 * s2,
        pitch=1.8 * s,
        glow=0.25 + 0.08 * s,
        wind=0.20 * s2,
    )


def _eat(spec: ActionSpec, t: float, p: float) -> dict:
    chew = abs(math.sin(math.tau * (t / spec.duration) * 4.0))
    pulse = math.sin(math.tau * p)
    return _p(
        scale_x=1.0 + 0.020 * chew,
        scale_y=1.0 - 0.045 * chew,
        dy=0.012 * chew - 0.020 * abs(pulse),
        rotation=3.6 * pulse,
        shadow=1.0 - 0.045 * chew,
        yaw=5.0 * pulse,
        pitch=4.5 * chew,
        glow=0.46 + 0.2 * chew,
        wind=0.24 * pulse + 0.12 * chew,
    )


def _icecream(spec: ActionSpec, t: float, p: float) -> dict:
    phase = math.tau * t / 1.6
    pulse = 0.5 - 0.5 * math.cos(phase)
    s = math.sin(phase)
    return _p(
        dy=-0.028 * pulse,
        rotation=4.8 * s,
        scale_x=1.0 + 0.016 * pulse,
        scale_y=1.0 + 0.022 * pulse,
        shadow=1.0 - 0.09 * pulse,
        yaw=7.0 * s,
        pitch=2.5 * pulse,
        glow=0.52 + 0.25 * pulse,
        wind=0.42 * s + 0.14 * pulse,
    )


def _read(spec: ActionSpec, t: float, p: float) -> dict:
    s = math.sin(math.tau * t / 2.4)
    s2 = math.sin(math.tau * t / 3.8)
    return _p(
        rotation=4.2 * s,
        dx=0.012 * s,
        dy=0.012 * s2,
        scale_x=1.0 + 0.014 * s2,
        scale_y=1.0 + 0.018 * s2,
        shadow=1.0 - 0.05 * abs(s2),
        yaw=6.0 * s,
        pitch=-2.4 * s2,
        glow=0.35 + 0.15 * abs(s),
        wind=0.46 * math.sin(math.tau * t / 2.9 + 0.6) + 0.16 * s,
    )


def _shy(spec: ActionSpec, t: float, p: float) -> dict:
    s = math.sin(math.tau * t * 1.8)
    pulse = math.sin(math.pi * p)
    return _p(
        dx=0.038 * s * (1.0 - 0.5 * p),
        rotation=5.8 * math.sin(math.tau * t * 1.4),
        scale_x=1.0 + 0.016 * pulse,
        scale_y=1.0 - 0.040 * pulse,
        shadow=1.0 - 0.1 * pulse,
        yaw=10.0 * s * (1.0 - 0.4 * p),
        pitch=3.2 * pulse,
        glow=0.55 + 0.25 * pulse,
        wind=0.36 * s + 0.12 * pulse,
    )


def _pout(spec: ActionSpec, t: float, p: float) -> dict:
    hp = (t / (spec.duration / 2.0)) % 1.0
    k = abs(math.sin(math.pi * hp)) ** 0.85
    return _p(
        dx=0.02 * math.sin(math.tau * t * 1.4),
        dy=-0.045 * k,
        scale_x=1.0 + 0.055 * k,
        scale_y=1.0 - 0.038 * k,
        rotation=4.8 * math.sin(math.tau * t * 1.4),
        shadow=1.0 - 0.12 * k,
        yaw=7.0 * math.sin(math.tau * t * 1.4),
        pitch=2.8 * k,
        glow=0.35 + 0.15 * k,
        wind=0.34 * math.sin(math.tau * t * 1.4 + 0.4),
    )


def _think(spec: ActionSpec, t: float, p: float) -> dict:
    s = math.sin(math.tau * t / 1.8)
    s2 = math.sin(math.tau * t / 1.3)
    return _p(
        rotation=3.2 * s,
        dy=0.008 * s2,
        scale_x=1.0 + 0.008 * s2,
        scale_y=1.0 + 0.012 * s2,
        shadow=1.0 - 0.04 * abs(s2),
        yaw=-6.0 * s,
        pitch=2.5 * s2,
        glow=0.38 + 0.18 * abs(s),
        wind=0.30 * s,
    )


def _listen(spec: ActionSpec, t: float, p: float) -> dict:
    s = math.sin(math.tau * t / 1.5)
    return _p(
        dx=0.02 * s,
        dy=-0.016 * abs(s),
        rotation=3.2 * s,
        scale_y=1.0 + 0.012 * math.sin(math.tau * t / 1.2),
        shadow=1.0 - 0.05 * abs(s),
        yaw=5.0 * s,
        pitch=2.2 * math.sin(math.tau * t / 1.2),
        glow=0.42 + 0.15 * abs(s),
        wind=0.38 * s + 0.10 * math.sin(math.tau * t / 1.2),
    )


def _dangle(spec: ActionSpec, t: float, p: float) -> dict:
    s = math.sin(math.tau * t * 1.5)
    return _p(
        rotation=3.5 * s,
        dy=0.01 * s,
        scale_y=1.0 + 0.015 * s,
        shadow=0.7,
        yaw=7.0 * s,
        pitch=3.0 * math.sin(math.tau * t * 1.1),
        glow=0.55,
        wind=0.42 * s,
    )


def _click_bounce(spec: ActionSpec, t: float, p: float) -> dict:
    """Quick squash - stretch - settle reaction used when the pet is clicked."""
    squash = math.sin(math.pi * min(1.0, p / 0.30)) if p < 0.30 else 0.0
    stretch = math.sin(math.pi * (p - 0.30) / 0.55) if 0.30 <= p < 0.85 else 0.0
    settle = math.sin(math.pi * (p - 0.85) / 0.15) if p >= 0.85 else 0.0
    return _p(
        scale_x=1.0 + 0.110 * squash - 0.055 * stretch + 0.024 * settle,
        scale_y=1.0 - 0.095 * squash + 0.070 * stretch - 0.020 * settle,
        dy=0.035 * squash - 0.085 * stretch,
        rotation=2.0 * math.sin(math.tau * p),
        shadow=1.0 + 0.05 * squash - 0.22 * stretch,
        yaw=6.0 * math.sin(math.tau * p),
        pitch=3.0 * squash - 5.0 * stretch,
        glow=0.55 + 0.12 * squash + 0.30 * stretch,
        wind=0.50 * math.sin(math.pi * p),
    )


_MOTION_BUILDERS = {
    "breathe": _breathe,
    "wave": _wave,
    "cheer": _cheer,
    "jump": _jump,
    "spin": _spin,
    "dance": _dance,
    "wiggle": _wiggle,
    "kick": _kick,
    "ball": _ball,
    "stretch": _stretch,
    "yawn": _yawn,
    "sleep": _sleep,
    "eat": _eat,
    "icecream": _icecream,
    "read": _read,
    "shy": _shy,
    "pout": _pout,
    "think": _think,
    "listen": _listen,
    "dangle": _dangle,
    "click_bounce": _click_bounce,
}


def _spec(key: str, label: str, pose: str, duration: float, motion: str, **kwargs) -> ActionSpec:
    return ActionSpec(key=key, label=label, pose=pose, duration=duration, motion=motion, **kwargs)


_ACTION_LIST: tuple[ActionSpec, ...] = (
    _spec("idle", "待机", "idle", 4.0, "breathe", loop=True, menu=False, emoji="🌿",
          keyframes=(Keyframe("idle_blink", 1.55, 1.72, fade=0.07),)),
    _spec("wave", "挥挥手", "wave", 1.5, "wave", effect="sparkles", emoji="👋",
          lines=("嗨～我在呢", "有问题随时点我呀", "嗨嗨，看到你啦", "今天也一起加油吧", "挥挥～"), in_idle=True, weight=2.0,
          keyframes=(Keyframe("wave_alt", 0.30, 0.88, fade=0.07),)),
    _spec("happy", "开心", "happy", 2.0, "cheer", effect="sparkles", emoji="✨",
          lines=("太棒啦！", "好开心～", "嘿嘿，被夸啦", "今天状态满分！"), weight=1.0,
          keyframes=(Keyframe("jump_alt", 0.82, 1.42, fade=0.07),)),
    _spec("jump", "蹦蹦跳跳", "happy", 1.8, "jump", effect="stars", emoji="🐰",
          lines=("好耶！", "蹦跶一下～", "坐久了要活动活动", "跳一跳，精神好", "嘿咻嘿咻～"), in_idle=True, weight=1.5,
          keyframes=(Keyframe("jump_alt", 0.30, 0.78, fade=0.07), Keyframe("jump_alt", 1.20, 1.68, fade=0.07))),
    _spec("spin", "转个圈圈", "happy", 1.5, "spin", effect="sparkles", emoji="🌀",
          lines=("转个圈圈～", "看我的！", "小裙子转起来啦", "嗖——"), in_idle=True, weight=1.2),
    _spec("dance", "跳个舞", "dance", 2.4, "dance", effect="notes", emoji="💃",
          lines=("学习间隙，跳个舞！", "啦啦啦～", "来点音乐吧", "跟我一起晃晃～"), in_idle=True, weight=1.2),
    _spec("wiggle", "扭一扭", "dance", 1.4, "wiggle", effect="notes", emoji="🎵",
          lines=("扭一扭～", "活动一下！", "肩颈放松一下", "左扭扭，右扭扭"), in_idle=True, weight=1.4),
    _spec("kick", "踢毽子", "kick", 1.8, "kick", effect="shuttle", emoji="🪶",
          lines=("看我一脚！", "嘿咻！", "一、二、三……", "别让毽子掉啦", "我还能踢十个！"), in_idle=True, weight=0.9),
    _spec("ball", "抛接小球", "ball", 2.2, "ball", effect="ball", emoji="🏐",
          lines=("接住小球！", "抛高高～", "这次一定接得住", "看准啦！", "嘿，再来一次"), in_idle=True, weight=0.9),
    _spec("stretch", "伸懒腰", "stretch", 2.4, "stretch", effect="sparkles", emoji="🌤️",
          lines=("伸个懒腰～", "唔——舒服", "坐直，伸一伸", "呼吸一下新鲜空气", "咔哒，肩膀松啦"), in_idle=True, weight=1.8),
    _spec("yawn", "打哈欠", "yawn", 2.4, "yawn", effect="zzz", emoji="🥱",
          lines=("哈欠～有点困了", "困困…", "眼皮打架了", "再坚持一会儿…"), in_idle=True, weight=1.4),
    _spec("sleep", "睡一会儿", "sleep", 4.0, "sleep", effect="zzz", emoji="😴",
          lines=("眯一小会儿…", "晚安啦～", "充电中，请稍后", "梦里也要学习吗…"), weight=1.0,
          keyframes=(Keyframe("sleep_alt", 1.25, 2.05, fade=0.09),)),
    _spec("eat", "干饭", "eat", 2.4, "eat", effect="crumbs", emoji="🍚",
          lines=("干饭时间！", "白米饭最香啦～", "吃饱才有力气学习", "一大口！", "唔姆唔姆～"), in_idle=True, weight=1.0,
          keyframes=(Keyframe("eat_alt", 0.22, 0.78, fade=0.07),)),
    _spec("icecream", "吃冰激凌", "icecream", 2.4, "icecream", effect="hearts", emoji="🍦",
          lines=("冰激凌最好吃啦！", "甜甜的～", "夏天就要吃冰激凌", "舔一口，嘿嘿", "第二口留给你"), in_idle=True, weight=0.9),
    _spec("read", "看书", "read", 2.8, "read", effect="pages", emoji="📖",
          lines=("我陪你一起看书～", "这段我记下啦", "认真看书中的小页", "这个知识点有点意思", "一起读完这一节吧"), in_idle=True, weight=1.5),
    _spec("shy", "摸摸头", "shy", 1.6, "shy", effect="hearts", emoji="🌸",
          lines=("嘿嘿，别夸我啦…", "再摸一下也可以", "有点不好意思…", "头发要被你摸乱啦", "开心～"), in_idle=True, weight=1.3),
    _spec("think", "思考", "think", 2.0, "think", effect="dots", emoji="💭",
          lines=("让我想想…", "嗯…让我理一理", "这个问题有点意思", "等等，我快想通了", "再给我三秒钟…"), in_idle=True, weight=1.2),
    _spec("listen", "倾听", "listen", 2.0, "listen", effect="rings", emoji="👂",
          lines=("我在听～", "你说，我听着呢", "嗯嗯，然后呢？", "我认真听着呢", "继续说呀"), weight=1.0),
    _spec("pout", "生气", "pout", 1.8, "pout", effect="anger", emoji="😤",
          lines=("哼，不理你啦！", "别弄乱我头发啦", "再摇我真的生气啦", "哼！", "要道歉才理你"), in_idle=True, weight=0.4),
    _spec("drag", "被拎", "surprised", 1.0, "dangle", menu=False, emoji="🫧"),
    _spec("bounce", "点一下", "happy", 0.55, "click_bounce", effect="burst", menu=False, emoji="💫",
          keyframes=(Keyframe("jump_alt", 0.10, 0.32, fade=0.06),)),
)

ACTIONS: dict[str, ActionSpec] = {spec.key: spec for spec in _ACTION_LIST}

MENU_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("✨ 活力", ("wave", "jump", "spin", "dance", "wiggle", "kick", "ball")),
    ("🍊 陪伴", ("stretch", "yawn", "eat", "icecream", "read", "shy", "think", "listen")),
    ("💭 小情绪", ("pout", "sleep")),
)
ALL_MENU_KEYS: tuple[str, ...] = tuple(key for _, keys in MENU_GROUPS for key in keys)
IDLE_ACTION_KEYS: tuple[str, ...] = tuple(spec.key for spec in _ACTION_LIST if spec.in_idle)

CONTROLLER_ACTION_MAP: dict[str, str] = {
    "idle": "idle",
    "think": "think",
    "listen": "listen",
    "happy": "happy",
    "sleep": "sleep",
}
_REACTIVE_STATES = frozenset({"think", "listen", "happy", "sleep"})
POSE_ACTION_MAP: dict[str, str] = {
    "idle": "idle",
    "wave": "wave",
    "happy": "happy",
    "think": "think",
    "listen": "listen",
    "sleep": "sleep",
    "yawn": "yawn",
    "stretch": "stretch",
    "eat": "eat",
    "read": "read",
    "dance": "dance",
    "kick": "kick",
    "ball": "ball",
    "shy": "shy",
    "pout": "pout",
    "surprised": "drag",
    "icecream": "icecream",
}


def get_action(key: str) -> ActionSpec:
    return ACTIONS.get(key) or ACTIONS["idle"]


def resolve_state_action(state: str) -> str:
    """Map controller states and legacy pose names onto an action key."""
    text = str(state or "idle")
    if text in ACTIONS:
        return text
    if text in POSE_ACTION_MAP:
        return POSE_ACTION_MAP[text]
    return CONTROLLER_ACTION_MAP.get(text, "idle")


def is_reactive_state(state: str) -> bool:
    return str(state or "") in _REACTIVE_STATES


def choose_idle_action(
    rng: random.Random,
    *,
    exclude: str | None = None,
    allowed: set[str] | None = None,
) -> str:
    keys = [
        key
        for key in IDLE_ACTION_KEYS
        if key != exclude and (allowed is None or key in allowed)
    ]
    if not keys and allowed is not None:
        keys = [key for key in IDLE_ACTION_KEYS if key in allowed]
    if not keys:
        keys = [key for key in IDLE_ACTION_KEYS if key != exclude] or list(IDLE_ACTION_KEYS)
    candidates = [ACTIONS[key] for key in keys]
    weights = [max(0.01, spec.weight) for spec in candidates]
    picked = rng.choices(candidates, weights=weights, k=1)[0]
    return picked.key


def pick_line(spec: ActionSpec, rng: random.Random) -> str:
    if not spec.lines:
        return ""
    return rng.choice(spec.lines)


def compute_pose(
    action_key: str,
    t: float,
    *,
    loop: bool = False,
    dragging: bool = False,
    drag_vx: float = 0.0,
    seed: int = 0,
    blink: bool = False,
) -> PoseFrame:
    """Sample one pose at local time ``t`` (seconds).

    ``seed`` drives the irregular idle micro-motion (0 keeps legacy curves) and
    ``blink`` forces one blink frame on the idle pose for randomised blinking.
    """
    if dragging:
        tilt = max(-18.0, min(18.0, drag_vx * 0.02))
        sway = 3.0 * math.sin(t * 9.0)
        return PoseFrame(
            pose="surprised",
            rotation=tilt + sway,
            dy=0.012 * math.sin(t * 7.0),
            scale_y=1.0 + 0.02 * math.sin(t * 7.0),
            shadow=0.55,
            yaw=max(-24.0, min(24.0, drag_vx * 0.032)) + 4.0 * math.sin(t * 5.0),
            pitch=5.0 * math.sin(t * 7.0),
            glow=0.58,
            wind=0.36 * math.sin(t * 6.5),
            phase=t,
        )
    spec = get_action(action_key)
    local_t = t
    if (loop or spec.loop) and spec.duration > 0:
        local_t = t % spec.duration
    p = max(0.0, min(1.0, local_t / spec.duration)) if spec.duration > 0 else 0.0
    builder = _MOTION_BUILDERS.get(spec.motion, _breathe)
    params = builder(spec, local_t, p)
    if ENABLE_PRINCIPLES:
        lag_t = max(0.0, local_t - FOLLOW_LAG)
        lag_p = max(0.0, min(1.0, lag_t / spec.duration)) if spec.duration > 0 else 0.0
        prev = builder(spec, lag_t, lag_p)
        one_shot = (not loop) and (not spec.loop) and spec.key != "idle"
        params = apply_principles(spec, local_t, p, params, prev, one_shot=one_shot, seed=seed)
    pose = spec.pose
    for keyframe in spec.keyframes:
        if keyframe.pose in FRAME_FILES and keyframe.start <= local_t < keyframe.end:
            pose = keyframe.pose
            break
    if blink and spec.key == "idle" and pose == "idle":
        pose = "idle_blink"
    return PoseFrame(pose=pose, phase=local_t, **params)