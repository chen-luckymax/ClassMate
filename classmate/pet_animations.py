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
PET_SIZES: list[tuple[str, int]] = [("小", 112), ("中", 136), ("大", 168)]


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


_DEFAULT = {
    "scale_x": 1.0,
    "scale_y": 1.0,
    "rotation": 0.0,
    "dx": 0.0,
    "dy": 0.0,
    "mirror": False,
    "shadow": 1.0,
}


def _p(**overrides) -> dict:
    out = dict(_DEFAULT)
    out.update(overrides)
    return out


def _breathe(spec: ActionSpec, t: float, p: float) -> dict:
    s = math.sin(math.tau * t / 3.2)
    s2 = math.sin(math.tau * t / 5.2)
    return _p(
        scale_x=1.0 + 0.010 * s,
        scale_y=1.0 + 0.016 * s,
        rotation=1.1 * s2,
        dy=0.006 * s,
        shadow=1.0 - 0.06 * s,
    )


def _wave(spec: ActionSpec, t: float, p: float) -> dict:
    phase = math.tau * t / 1.1
    s = math.sin(phase)
    hop = abs(s)
    return _p(
        dx=0.015 * s,
        dy=-0.035 * hop,
        rotation=4.5 * s,
        scale_x=1.0 + 0.015 * hop,
        scale_y=1.0 + 0.02 * hop,
        shadow=1.0 - 0.12 * hop,
    )


def _bounce_motion(spec: ActionSpec, t: float, p: float, *, hops: int, amp: float, tilt: float, squash: bool) -> dict:
    hp = (t / spec.duration * hops) % 1.0
    h = math.sin(math.pi * hp)
    idx = int(t / spec.duration * hops) % 2
    sq = 0.0
    if squash:
        if hp < 0.12:
            sq = max(0.0, 1.0 - hp / 0.12)
        elif hp > 0.88:
            sq = max(0.0, (hp - 0.88) / 0.12)
    return _p(
        dy=-amp * h + 0.01 * sq,
        rotation=(tilt if idx == 0 else -tilt) * h,
        scale_x=1.0 + 0.03 * h + (0.05 * sq if squash else 0.0),
        scale_y=1.0 + 0.05 * h - (0.06 * sq if squash else 0.0),
        shadow=1.0 - 0.35 * h,
    )


def _cheer(spec: ActionSpec, t: float, p: float) -> dict:
    return _bounce_motion(spec, t, p, hops=2, amp=0.13, tilt=5.0, squash=False)


def _jump(spec: ActionSpec, t: float, p: float) -> dict:
    return _bounce_motion(spec, t, p, hops=2, amp=0.16, tilt=6.5, squash=True)


def _spin(spec: ActionSpec, t: float, p: float) -> dict:
    angle = math.tau * p
    cx = math.cos(angle)
    lift = math.sin(math.pi * p)
    return _p(
        mirror=cx < 0,
        scale_x=max(0.18, abs(cx)),
        scale_y=1.0 + 0.02 * lift,
        rotation=3.0 * lift,
        dy=-0.10 * lift,
        shadow=1.0 - 0.25 * lift,
    )


def _dance(spec: ActionSpec, t: float, p: float) -> dict:
    phase = math.tau * (t / spec.duration) * 3.0
    s = math.sin(phase)
    bounce = abs(s)
    return _p(
        dx=0.055 * s,
        dy=-0.06 * bounce,
        rotation=9.0 * s,
        mirror=s < 0,
        scale_x=1.0 + 0.015 * bounce,
        scale_y=1.0 - 0.02 * math.cos(2.0 * phase),
        shadow=1.0 - 0.25 * bounce,
    )


def _wiggle(spec: ActionSpec, t: float, p: float) -> dict:
    phase = math.tau * (t / spec.duration) * 4.0
    s = math.sin(phase)
    return _p(
        dx=0.038 * s,
        dy=-0.01 * abs(s),
        rotation=7.0 * s,
        mirror=s < 0,
        scale_x=1.0 + 0.015 * math.sin(2.0 * phase),
        scale_y=1.0 - 0.012 * math.sin(2.0 * phase),
        shadow=1.0 - 0.06 * abs(s),
    )


def _kick(spec: ActionSpec, t: float, p: float) -> dict:
    cyc = t / (spec.duration / 2.0)
    idx = int(cyc) % 2
    hp = cyc % 1.0
    k = math.sin(math.pi * hp)
    sign = -1.0 if idx == 0 else 1.0
    return _p(
        mirror=idx == 1,
        dx=0.02 * sign * k,
        dy=-0.045 * k,
        rotation=5.0 * sign * k,
        scale_x=1.0 + 0.02 * k,
        scale_y=1.0 + 0.015 * k,
        shadow=1.0 - 0.15 * k,
    )


def _ball(spec: ActionSpec, t: float, p: float) -> dict:
    cyc = t / (spec.duration / 2.0)
    hp = cyc % 1.0
    up = math.sin(math.pi * hp)
    s = math.sin(math.tau * hp)
    catch = max(0.0, 1.0 - min(hp, 1.0 - hp) / 0.12)
    return _p(
        dx=0.025 * s,
        dy=-0.05 * up + 0.01 * catch,
        rotation=3.0 * s,
        scale_x=1.0 + 0.02 * up + 0.04 * catch,
        scale_y=1.0 + 0.02 * up - 0.05 * catch,
        shadow=1.0 - 0.2 * up,
    )


def _stretch(spec: ActionSpec, t: float, p: float) -> dict:
    s = math.sin(math.pi * p)
    return _p(
        scale_x=1.0 - 0.04 * s,
        scale_y=1.0 + 0.085 * s,
        dy=-0.03 * s,
        rotation=2.5 * math.sin(math.tau * p),
        shadow=1.0 - 0.1 * s,
    )


def _yawn(spec: ActionSpec, t: float, p: float) -> dict:
    s = math.sin(math.pi * p)
    return _p(
        scale_x=1.0 + 0.015 * math.sin(math.tau * p),
        scale_y=1.0 + 0.055 * s,
        dx=0.018 * math.sin(math.tau * p),
        dy=-0.035 * s,
        rotation=4.0 * math.sin(math.tau * p),
        shadow=1.0 - 0.1 * s,
    )


def _sleep(spec: ActionSpec, t: float, p: float) -> dict:
    s = math.sin(math.tau * t / 3.4)
    return _p(
        scale_x=1.0 + 0.016 * s,
        scale_y=1.0 + 0.035 * s,
        dy=0.014 * s,
        rotation=2.8 * math.sin(math.tau * t / 6.0),
        shadow=1.0 - 0.06 * s,
    )


def _eat(spec: ActionSpec, t: float, p: float) -> dict:
    chew = abs(math.sin(math.tau * (t / spec.duration) * 4.0))
    pulse = math.sin(math.tau * p)
    return _p(
        scale_x=1.0 + 0.018 * chew,
        scale_y=1.0 - 0.04 * chew,
        dy=0.012 * chew - 0.018 * abs(pulse),
        rotation=3.5 * pulse,
        shadow=1.0 - 0.04 * chew,
    )


def _icecream(spec: ActionSpec, t: float, p: float) -> dict:
    phase = math.tau * t / 1.6
    pulse = 0.5 - 0.5 * math.cos(phase)
    s = math.sin(phase)
    return _p(
        dy=-0.025 * pulse,
        rotation=4.5 * s,
        scale_x=1.0 + 0.015 * pulse,
        scale_y=1.0 + 0.02 * pulse,
        shadow=1.0 - 0.08 * pulse,
    )


def _read(spec: ActionSpec, t: float, p: float) -> dict:
    s = math.sin(math.tau * t / 2.4)
    s2 = math.sin(math.tau * t / 3.8)
    return _p(
        rotation=4.0 * s,
        dx=0.012 * s,
        dy=0.012 * s2,
        scale_x=1.0 + 0.014 * s2,
        scale_y=1.0 + 0.018 * s2,
        shadow=1.0 - 0.05 * abs(s2),
    )


def _shy(spec: ActionSpec, t: float, p: float) -> dict:
    s = math.sin(math.tau * t * 1.8)
    pulse = math.sin(math.pi * p)
    return _p(
        dx=0.035 * s * (1.0 - 0.5 * p),
        rotation=5.5 * math.sin(math.tau * t * 1.4),
        scale_x=1.0 + 0.015 * pulse,
        scale_y=1.0 - 0.035 * pulse,
        shadow=1.0 - 0.1 * pulse,
    )


def _pout(spec: ActionSpec, t: float, p: float) -> dict:
    hp = (t / (spec.duration / 2.0)) % 1.0
    k = abs(math.sin(math.pi * hp))
    return _p(
        dx=0.02 * math.sin(math.tau * t * 1.4),
        dy=-0.04 * k,
        scale_x=1.0 + 0.05 * k,
        scale_y=1.0 - 0.035 * k,
        rotation=4.5 * math.sin(math.tau * t * 1.4),
        shadow=1.0 - 0.12 * k,
    )


def _think(spec: ActionSpec, t: float, p: float) -> dict:
    s = math.sin(math.tau * t / 1.8)
    s2 = math.sin(math.tau * t / 1.3)
    return _p(
        rotation=3.0 * s,
        dy=0.008 * s2,
        scale_x=1.0 + 0.008 * s2,
        scale_y=1.0 + 0.012 * s2,
        shadow=1.0 - 0.04 * abs(s2),
    )


def _listen(spec: ActionSpec, t: float, p: float) -> dict:
    s = math.sin(math.tau * t / 1.5)
    return _p(
        dx=0.02 * s,
        dy=-0.015 * abs(s),
        rotation=3.0 * s,
        scale_y=1.0 + 0.012 * math.sin(math.tau * t / 1.2),
        shadow=1.0 - 0.05 * abs(s),
    )


def _dangle(spec: ActionSpec, t: float, p: float) -> dict:
    s = math.sin(math.tau * t * 1.5)
    return _p(
        rotation=3.5 * s,
        dy=0.01 * s,
        scale_y=1.0 + 0.015 * s,
        shadow=0.7,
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
}


def _spec(key: str, label: str, pose: str, duration: float, motion: str, **kwargs) -> ActionSpec:
    return ActionSpec(key=key, label=label, pose=pose, duration=duration, motion=motion, **kwargs)


_ACTION_LIST: tuple[ActionSpec, ...] = (
    _spec("idle", "待机", "idle", 4.0, "breathe", loop=True, menu=False),
    _spec("wave", "挥挥手", "wave", 1.5, "wave", effect="sparkles", lines=("嗨～我在呢", "有问题随时点我呀"), in_idle=True, weight=2.0),
    _spec("happy", "开心", "happy", 2.0, "cheer", effect="sparkles", lines=("太棒啦！", "好开心～"), weight=1.0),
    _spec("jump", "蹦蹦跳跳", "happy", 1.8, "jump", effect="stars", lines=("好耶！", "蹦跶一下～"), in_idle=True, weight=1.5),
    _spec("spin", "转个圈圈", "happy", 1.5, "spin", effect="sparkles", lines=("转个圈圈～", "看我的！"), in_idle=True, weight=1.2),
    _spec("dance", "跳个舞", "dance", 2.4, "dance", effect="notes", lines=("学习间隙，跳个舞！", "啦啦啦～"), in_idle=True, weight=1.2),
    _spec("wiggle", "扭一扭", "dance", 1.4, "wiggle", effect="notes", lines=("扭一扭～", "活动一下！"), in_idle=True, weight=1.4),
    _spec("kick", "踢毽子", "kick", 1.8, "kick", effect="shuttle", lines=("看我一脚！", "嘿咻！"), in_idle=True, weight=0.9),
    _spec("ball", "抛接小球", "ball", 2.2, "ball", effect="ball", lines=("接住小球！", "抛高高～"), in_idle=True, weight=0.9),
    _spec("stretch", "伸懒腰", "stretch", 2.4, "stretch", effect="sparkles", lines=("伸个懒腰～", "唔——舒服"), in_idle=True, weight=1.8),
    _spec("yawn", "打哈欠", "yawn", 2.4, "yawn", effect="zzz", lines=("哈欠～有点困了", "困困…"), in_idle=True, weight=1.4),
    _spec("sleep", "睡一会儿", "sleep", 4.0, "sleep", effect="zzz", lines=("眯一小会儿…", "晚安啦～"), weight=1.0),
    _spec("eat", "干饭", "eat", 2.4, "eat", effect="crumbs", lines=("干饭时间！", "白米饭最香啦～"), in_idle=True, weight=1.0),
    _spec("icecream", "吃冰激凌", "icecream", 2.4, "icecream", effect="hearts", lines=("冰激凌最好吃啦！", "甜甜的～"), in_idle=True, weight=0.9),
    _spec("read", "看书", "read", 2.8, "read", effect="pages", lines=("我陪你一起看书～", "这段我记下啦"), in_idle=True, weight=1.5),
    _spec("shy", "摸摸头", "shy", 1.6, "shy", effect="hearts", lines=("嘿嘿，别夸我啦…", "再摸一下也可以"), in_idle=True, weight=1.3),
    _spec("think", "思考", "think", 2.0, "think", effect="dots", lines=("让我想想…", "嗯…让我理一理"), in_idle=True, weight=1.2),
    _spec("listen", "倾听", "listen", 2.0, "listen", effect="rings", lines=("我在听～", "你说，我听着呢"), weight=1.0),
    _spec("pout", "生气", "pout", 1.8, "pout", effect="anger", lines=("哼，不理你啦！", "别弄乱我头发啦"), in_idle=True, weight=0.4),
    _spec("drag", "被拎", "surprised", 1.0, "dangle", menu=False),
)

ACTIONS: dict[str, ActionSpec] = {spec.key: spec for spec in _ACTION_LIST}

MENU_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("活力", ("wave", "jump", "spin", "dance", "wiggle", "kick", "ball")),
    ("陪伴", ("stretch", "yawn", "eat", "icecream", "read", "shy", "think", "listen")),
    ("小情绪", ("pout", "sleep")),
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


def choose_idle_action(rng: random.Random, *, exclude: str | None = None) -> str:
    candidates = [ACTIONS[key] for key in IDLE_ACTION_KEYS if key != exclude]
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
) -> PoseFrame:
    """Sample one pose at local time ``t`` (seconds)."""
    if dragging:
        tilt = max(-18.0, min(18.0, drag_vx * 0.02))
        sway = 3.0 * math.sin(t * 9.0)
        return PoseFrame(
            pose="surprised",
            rotation=tilt + sway,
            dy=0.012 * math.sin(t * 7.0),
            scale_y=1.0 + 0.02 * math.sin(t * 7.0),
            shadow=0.55,
        )
    spec = get_action(action_key)
    local_t = t
    if (loop or spec.loop) and spec.duration > 0:
        local_t = t % spec.duration
    p = max(0.0, min(1.0, local_t / spec.duration)) if spec.duration > 0 else 0.0
    builder = _MOTION_BUILDERS.get(spec.motion, _breathe)
    params = builder(spec, local_t, p)
    return PoseFrame(pose=spec.pose, **params)