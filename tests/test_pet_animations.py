"""Pure animation-library tests (no Qt widgets needed)."""

from __future__ import annotations

import random

from classmate.pet_animations import (
    ACTIONS,
    ALL_MENU_KEYS,
    IDLE_ACTION_KEYS,
    POSES,
    SPRITE_FILES,
    choose_idle_action,
    compute_pose,
    pick_line,
)


def test_action_library_is_rich_and_not_only_sway():
    assert len(POSES) >= 17
    assert len(ACTIONS) >= 19
    assert len(ALL_MENU_KEYS) >= 15
    labels = [ACTIONS[key].label for key in ALL_MENU_KEYS]
    assert len(labels) == len(set(labels)), "menu labels should be unique"
    required = {
        "挥挥手", "蹦蹦跳跳", "转个圈圈", "跳个舞", "扭一扭", "踢毽子", "抛接小球",
        "伸懒腰", "打哈欠", "干饭", "吃冰激凌", "看书", "摸摸头", "思考", "倾听", "生气", "睡一会儿",
    }
    assert required <= set(labels)
    assert len(IDLE_ACTION_KEYS) >= 12
    motions = {ACTIONS[key].motion for key in ALL_MENU_KEYS}
    assert len(motions) >= 12
    effects = {ACTIONS[key].effect for key in ALL_MENU_KEYS if ACTIONS[key].effect}
    assert len(effects) >= 9
    poses = {ACTIONS[key].pose for key in ALL_MENU_KEYS}
    assert len(poses) >= 14, "actions must switch between many full-body poses"
    for key in ALL_MENU_KEYS:
        assert ACTIONS[key].pose in SPRITE_FILES
        assert ACTIONS[key].lines, f"{key} needs a friendly speech bubble line"


def test_every_action_visibly_moves_beyond_sway():
    moving = 0
    for key in (k for k in ACTIONS if k not in {"idle", "drag"}):
        spec = ACTIONS[key]
        frames = [compute_pose(key, spec.duration * f) for f in (0.0, 0.2, 0.4, 0.6, 0.8, 0.95)]
        rotations = [f.rotation for f in frames]
        offsets = [max(abs(f.dx), abs(f.dy)) * 100 for f in frames]
        scales = [max(abs(f.scale_x - 1.0), abs(f.scale_y - 1.0)) * 100 for f in frames]
        mirrored = len({f.mirror for f in frames}) > 1
        delta = max(max(rotations) - min(rotations), max(offsets), max(scales))
        assert delta > 1.0 or mirrored, f"{key} is visually static"
        if delta >= 5.0 or mirrored:
            moving += 1
    assert moving >= 15, f"only {moving} actions have strong full-body motion"

    spin = [compute_pose("spin", 1.5 * f) for f in (0.0, 0.25, 0.5, 0.75)]
    assert not any(f.mirror for f in spin), "turning must not flip the whole sprite (star clip / ribbon stay put)"
    assert max(f.scale_x for f in spin) - min(f.scale_x for f in spin) >= 0.15, "spin should show side-turn squeeze instead of mirroring"
    assert min(f.scale_x for f in spin) >= 0.70, "2.5D spin should turn in perspective, not collapse to a paper sliver"
    assert max(abs(f.yaw) for f in spin) >= 25.0
    jump = [compute_pose("jump", 1.8 * f) for f in (0.0, 0.25, 0.5)]
    assert min(f.dy for f in jump) < -0.1
    right = compute_pose("drag", 0.2, dragging=True, drag_vx=600.0)
    left = compute_pose("drag", 0.2, dragging=True, drag_vx=-600.0)
    assert right.pose == "surprised" and left.pose == "surprised"
    assert right.rotation > 5.0 and left.rotation < -5.0
    assert abs(right.rotation) <= 21.0
    assert right.yaw > 5.0 and left.yaw < -5.0
    assert right.glow > 0.4 and left.glow > 0.4


def test_action_library_has_depth_fields_and_rich_dialogue():
    from classmate.pet_animations import PET_SIZES

    assert [px for _label, px in PET_SIZES] == [96, 112, 136, 168]
    assert "bounce" in ACTIONS and not ACTIONS["bounce"].menu
    assert ACTIONS["bounce"].effect == "burst"
    for key in ALL_MENU_KEYS:
        spec = ACTIONS[key]
        assert spec.emoji, f"{key} needs a menu emoji"
        assert len(spec.lines) >= 4, f"{key} should have at least 4 rotating lines"
    depths: set[float] = set()
    for key in (k for k in ACTIONS if k not in {"idle", "drag"}):
        spec = ACTIONS[key]
        frames = [compute_pose(key, spec.duration * f) for f in (0.05, 0.25, 0.45, 0.65, 0.85)]
        depths.add(round(frames[2].glow - frames[0].glow, 2))
        assert max(abs(f.yaw) for f in frames) + max(abs(f.pitch) for f in frames) > 0.5, f"{key} lacks perspective depth"
    bounce = [compute_pose("bounce", ACTIONS["bounce"].duration * f) for f in (0.0, 0.12, 0.58, 0.92)]
    assert any(f.scale_x > 1.05 and f.scale_y < 0.95 for f in bounce), "click bounce must squash"
    assert any(f.scale_y > 1.05 and f.dy < -0.03 for f in bounce), "click bounce must stretch upward"


def test_idle_picker_is_weighted_without_repeating_current():
    rng = random.Random(7)
    picks = {choose_idle_action(rng, exclude="wave") for _ in range(40)}
    assert picks <= set(IDLE_ACTION_KEYS)
    assert "wave" not in picks
    assert len(picks) >= 6
    for key in IDLE_ACTION_KEYS:
        line = pick_line(ACTIONS[key], rng)
        assert line and line in ACTIONS[key].lines


def test_blink_scheduler_survives_a_long_runtime():
    """Guards the randomised blink path: it must never raise on a live clock."""
    from classmate.pet_window import PetWindow

    class _Fake:
        _blink_next = 0.0
        _blink_until = 0.0

    fake = _Fake()
    closed = sum(1 for step in range(4000) if PetWindow._blink_active(fake, step * 0.01))
    assert 0 < closed < 400, f"blink ratio out of range: {closed}/4000"