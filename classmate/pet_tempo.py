"""Frame-pacing policy for the desktop pet (pure, no Qt imports).

The pet paints a translucent top-level window, so every timer wake-up costs CPU
even when nothing visible changes. Pacing is split into two deliberate speeds:

- active: drag/throw, a one-shot action, hover tilt, or a reactive state;
- idle: static "breathe" loop, enough to stay alive without burning a core.

Reduced-motion mode asks for no timer at all: the window paints one frame on
state/interaction changes and otherwise sleeps. Keeping this as a pure function
makes the policy testable without creating a real window.
"""

from __future__ import annotations

ACTIVE_INTERVAL_MS = 20
# Idle is a subtle breathe/blink loop: ~16 fps reads smoothly for slow motion
# and keeps one stationary pet well under a single core without stopping it.
IDLE_INTERVAL_MS = 60


def should_run_timer(*, visible: bool, reduced_motion: bool) -> bool:
    """Only a visible, motion-enabled pet owns a repaint timer."""
    return bool(visible and not reduced_motion)


def timer_interval_ms(
    *,
    reduced_motion: bool = False,
    hover: bool = False,
    reactive: bool = False,
    active_action: bool = False,
    dragging: bool = False,
    throwing: bool = False,
) -> int:
    """Return the repaint period in milliseconds; 0 means "do not run"."""
    if reduced_motion:
        return 0
    if hover or reactive or active_action or dragging or throwing:
        return ACTIVE_INTERVAL_MS
    return IDLE_INTERVAL_MS