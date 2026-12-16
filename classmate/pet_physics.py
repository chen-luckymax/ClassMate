"""Pure throw / gravity / bounce physics for the desktop pet.

The widget only feeds screen bounds and a release velocity; everything here is
deterministic and Qt-free so it can be unit-tested and fuzzed headlessly.
Coordinates use the pet window's top-left corner in pixels.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

GRAVITY = 2500.0          # px / s^2
WALL_RESTITUTION = 0.58
GROUND_RESTITUTION = 0.42
GROUND_DRAG = 4.4         # exponential horizontal damping on the ground (1/s)
AIR_DRAG = 0.16
MIN_THROW_SPEED = 280.0
MAX_LAUNCH_SPEED = 2200.0
STOP_SPEED = 16.0
BOUNCE_MIN_SPEED = 135.0
MAX_DT = 0.05


@dataclass(frozen=True)
class ThrowBody:
    x: float
    y: float
    vx: float = 0.0
    vy: float = 0.0
    grounded: bool = False
    bounces: int = 0
    elapsed: float = 0.0


def launch_velocity(vx: float, vy: float) -> tuple[float, float] | None:
    """Clamp a drag-release velocity; return None for a gentle placement."""
    if not (math.isfinite(vx) and math.isfinite(vy)):
        return None
    speed = math.hypot(vx, vy)
    if speed < MIN_THROW_SPEED:
        return None
    if speed > MAX_LAUNCH_SPEED:
        scale = MAX_LAUNCH_SPEED / speed
        vx *= scale
        vy *= scale
    return float(vx), float(vy)


def launch(x: float, y: float, vx: float, vy: float) -> ThrowBody | None:
    vel = launch_velocity(vx, vy)
    if vel is None:
        return None
    launch_vx, launch_vy = vel
    return ThrowBody(x=float(x), y=float(y), vx=launch_vx, vy=launch_vy)


def _clamp(value: float, low: float, high: float) -> float:
    if high < low:
        return low
    return max(low, min(high, value))


def step_throw(
    body: ThrowBody,
    dt: float,
    bounds: tuple[float, float, float, float],
    width: float,
    height: float,
) -> ThrowBody:
    """Advance the body by ``dt`` seconds inside ``bounds`` (left, top, right, bottom)."""
    if not math.isfinite(dt) or dt <= 0.0:
        return body
    dt = min(MAX_DT, dt)
    left, top, right, bottom = bounds
    max_x = max(left, right - width)
    ground = max(top, bottom - height)

    vx = body.vx
    vy = body.vy + GRAVITY * dt
    x = body.x + vx * dt
    y = body.y + vy * dt
    bounces = body.bounces

    if x < left:
        x = left
        vx = abs(vx) * WALL_RESTITUTION
    elif x > max_x:
        x = max_x
        vx = -abs(vx) * WALL_RESTITUTION
    if y < top:
        y = top
        vy = abs(vy) * 0.35

    grounded = False
    if y >= ground:
        y = ground
        impact = vy
        if impact > BOUNCE_MIN_SPEED:
            vy = -impact * GROUND_RESTITUTION
            bounces += 1
        else:
            vy = 0.0
            grounded = True
    if grounded:
        vx *= math.exp(-GROUND_DRAG * dt)
        if abs(vx) < STOP_SPEED:
            vx = 0.0
    else:
        vx *= math.exp(-AIR_DRAG * dt)

    return replace(
        body,
        x=x,
        y=y,
        vx=vx,
        vy=vy,
        grounded=grounded,
        bounces=bounces,
        elapsed=body.elapsed + dt,
    )


def is_settled(body: ThrowBody) -> bool:
    return bool(body.grounded and abs(body.vx) < STOP_SPEED and abs(body.vy) < 1e-6)


def settle_immediately(
    body: ThrowBody,
    bounds: tuple[float, float, float, float],
    width: float,
    height: float,
) -> ThrowBody:
    """Snap a settled or near-settled body safely inside the work area."""
    left, top, right, bottom = bounds
    max_x = max(left, right - width)
    ground = max(top, bottom - height)
    return replace(
        body,
        x=_clamp(body.x, left, max_x),
        y=_clamp(body.y, top, ground),
        vx=0.0,
        vy=0.0,
        grounded=True,
    )


def predict_bbox(
    body: ThrowBody,
    bounds: tuple[float, float, float, float],
    width: float,
    height: float,
) -> tuple[float, float, float, float]:
    """Current occupied rectangle, clamped to bounds (useful for assertions)."""
    left, top, right, bottom = bounds
    x = _clamp(body.x, left, max(left, right - width))
    y = _clamp(body.y, top, max(top, bottom - height))
    return x, y, x + width, y + height