"""Layered rig skin pack: validation, discovery, rendering and gaze wiring."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from classmate import pet_render
from classmate.pet_animations import PoseFrame
from classmate.pet_render import SpriteBank, configure_shared_bank, draw_character
from classmate.pet_rig import RigAssets, render_rig_preview, resolve_rig_visual
from classmate.pet_skins import (
    RIG_SKIN_ID,
    default_skin_id,
    discover_skins,
    discover_skins_with_issues,
    validate_skin_dir,
)
from classmate.pet_window import ASSET_DIR


@pytest.fixture(scope="module", autouse=True)
def _qapp():
    app = QApplication.instance() or QApplication(["pytest-pet-rig"])
    yield app
    pet_render.reset_shared_bank()


def _rig_root() -> Path:
    return Path(ASSET_DIR) / "skins" / RIG_SKIN_ID


def _pixel_diff(a: QImage, b: QImage) -> int:
    assert a.size() == b.size()
    changed = 0
    for y in range(0, a.height(), 2):
        for x in range(0, a.width(), 2):
            if a.pixel(x, y) != b.pixel(x, y):
                changed += 1
    return changed


def test_bundled_rig_pack_is_discovered_and_chosen_by_default(tmp_path):
    assert default_skin_id(tmp_path) == "baseline"
    assert default_skin_id(ASSET_DIR) == RIG_SKIN_ID
    skins = discover_skins(ASSET_DIR)
    rig = next(skin for skin in skins if skin.id == RIG_SKIN_ID)
    assert rig.kind == "rig" and rig.rig_manifest == "rig.json"
    try:
        info, fell_back, reason = configure_shared_bank(ASSET_DIR, RIG_SKIN_ID)
        assert info.id == RIG_SKIN_ID and not fell_back and reason == ""
        bank = pet_render.shared_bank()
        assert bank.rig is not None
        assert not bank.pixmap("happy").isNull(), "card/tray avatars need rig previews"
        assert bank.pixmap("happy").width() == 512
    finally:
        pet_render.reset_shared_bank()


def test_rig_validation_reports_broken_pack_instead_of_hiding(tmp_path):
    folder = tmp_path / "skins" / "broken-rig"
    folder.mkdir(parents=True)
    manifest = {
        "id": "broken-rig", "name": "坏包", "version": "1", "author": "t",
        "license": "MIT", "kind": "rig", "rig": "rig.json",
    }
    (folder / "skin.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    shutil.copyfile(_rig_root() / "rig.json", folder / "rig.json")
    shutil.copyfile(_rig_root() / "body.png", folder / "body.png")
    info, errors = validate_skin_dir(tmp_path, folder)
    assert info is None and any("head" in err for err in errors)
    skins, issues = discover_skins_with_issues(tmp_path)
    assert [skin.id for skin in skins] == ["baseline"]
    assert issues and issues[0].folder == "broken-rig"
    fallback, fell_back, _reason = configure_shared_bank(tmp_path, "broken-rig")
    assert fallback.id == "baseline" and fell_back
    pet_render.reset_shared_bank()


def test_rig_face_changes_with_blink_gaze_and_expression():
    assets = RigAssets.load(_rig_root())
    bg = QColor("#fbf3e8")
    idle = render_rig_preview(assets, size=256, pose="idle", phase=0.0, background=bg)
    blink = render_rig_preview(assets, size=256, pose="idle", phase=1.72, background=bg)
    happy = render_rig_preview(assets, size=256, pose="happy", phase=0.32, background=bg)
    sleep = render_rig_preview(assets, size=256, pose="sleep", phase=0.6, background=bg)
    look_left = render_rig_preview(assets, size=256, pose="idle", phase=0.0, look_x=-1.0, background=bg)
    look_right = render_rig_preview(assets, size=256, pose="idle", phase=0.0, look_x=1.0, background=bg)
    assert _pixel_diff(idle, blink) > 8
    blank = QImage(256, 256, QImage.Format_ARGB32_Premultiplied)
    blank.fill(bg)
    assert _pixel_diff(idle, blank) > 2000, "preview must draw the character inside the canvas"
    assert idle.pixelColor(2, 2).rgb() == bg.rgb()
    assert _pixel_diff(idle, happy) > 20
    assert _pixel_diff(idle, sleep) > 20
    assert _pixel_diff(look_left, look_right) > 8
    visual = resolve_rig_visual(PoseFrame(pose="idle", phase=1.72))
    assert visual.blink > 0.7 and visual.expression == "neutral"
    assert assets.blink_patch is not None
    assert resolve_rig_visual(PoseFrame(pose="sleep")).expression == "sleep"
    assert resolve_rig_visual(PoseFrame(pose="sleep")).fx == "zzz"
    assert resolve_rig_visual(PoseFrame(pose="stretch")).expression == "yawn"
    assert resolve_rig_visual(PoseFrame(pose="read")).expression == "think"
    assert resolve_rig_visual(PoseFrame(pose="kick")).expression == "happy"
    assert resolve_rig_visual(PoseFrame(pose="ball")).expression == "happy"
    assert set(assets.patches) >= {
        "happy", "surprised", "wink", "sleep", "think",
        "eat", "shy", "pout", "listen", "yawn",
    }
    assert set(assets.ribbons) == {"left", "right"}
    assert set(assets.arms) == {"left", "right"}
    assert set(assets.legs) == {"left", "right"}
    assert set(assets.poses) >= {"surprised", "wink", "yawn"}
    assert assets.skirt is not None and assets.torso is not None
    assert assets.torso is not assets.body
    assert set(assets.gaze) >= {"n", "ne", "e", "se", "s", "sw", "w", "nw"}
    assert assets.head_pivot[0] == pytest.approx(assets.body_pivot[0]), "head/body must share vertical axis"
    assert assets.head_pivot[1] < assets.body_pivot[1]
    assert assets.head_pivot[1] < assets.arm_pivots["left"][1] < assets.skirt_pivot[1] < assets.body_pivot[1]
    assert assets.full_pixmap("neutral").size().width() == 512
    assert assets.ribbon_pivots["left"][1] < assets.body_pivot[1]
    look = resolve_rig_visual(PoseFrame(pose="idle", look_x=1.0))
    assert look.dx > 1.0 and look.tilt > 1.0
    assert resolve_rig_visual(PoseFrame(pose="idle", look_x=-1.0)).gaze == "w"
    assert resolve_rig_visual(PoseFrame(pose="idle", look_x=1.0)).gaze == "e"
    tilted = resolve_rig_visual(PoseFrame(pose="idle", phase=0.7))
    assert abs(tilted.head_tilt) > 0.05 and abs(tilted.ribbon_left) > 0.05

    # Whole-body trial pose sprites and same-character wave/dance flipbooks.
    assert set(assets.poses) >= {
        "surprised", "wink", "yawn", "wave", "dance", "kick", "read", "stretch",
        "cheer", "eat", "ball", "icecream", "think", "listen", "shy",
        "wave_0", "wave_1", "wave_2", "wave_3", "dance_0", "dance_1", "dance_2", "dance_3",
    }
    wave = resolve_rig_visual(PoseFrame(pose="wave", phase=0.0), assets.poses)
    assert wave.pose_sprite == "wave_0" and wave.fx == "sparkle"
    assert resolve_rig_visual(PoseFrame(pose="wave", phase=0.2), assets.poses).pose_sprite == "wave_1"
    assert resolve_rig_visual(PoseFrame(pose="wave", phase=0.4), assets.poses).pose_sprite == "wave_2"
    assert resolve_rig_visual(PoseFrame(pose="wave", phase=0.6), assets.poses).pose_sprite == "wave_3"
    assert resolve_rig_visual(PoseFrame(pose="wave")).pose_sprite == "wave"
    assert resolve_rig_visual(PoseFrame(pose="surprised"), assets.poses).pose_sprite == "surprised"
    assert resolve_rig_visual(PoseFrame(pose="yawn"), assets.poses).pose_sprite == "yawn"
    assert resolve_rig_visual(PoseFrame(pose="happy"), assets.poses).pose_sprite == "cheer"
    assert resolve_rig_visual(PoseFrame(pose="kick"), assets.poses).pose_sprite == "kick"
    assert resolve_rig_visual(PoseFrame(pose="read"), assets.poses).pose_sprite == "read"
    assert resolve_rig_visual(PoseFrame(pose="stretch"), assets.poses).pose_sprite == "stretch"
    assert resolve_rig_visual(PoseFrame(pose="eat"), assets.poses).pose_sprite == "eat"
    # Cut sleeves never rotate far enough to expose a seam again.
    dance = resolve_rig_visual(PoseFrame(pose="dance", phase=0.3), assets.poses)
    assert abs(dance.arm_left - dance.arm_right) < 3.0
    assert max(abs(dance.arm_left), abs(dance.arm_right), abs(dance.leg_left), abs(dance.leg_right)) <= 3.0
    kick = resolve_rig_visual(PoseFrame(pose="kick", phase=0.225), assets.poses)
    assert max(abs(kick.arm_left), abs(kick.leg_right), abs(kick.skirt)) <= 3.0
    stretch = resolve_rig_visual(PoseFrame(pose="stretch", phase=1.2), assets.poses)
    assert stretch.pose_sprite == "stretch" and stretch.scale_y > 1.02 and stretch.dy > -3.0
    # Grounded hop: only happy/jump leave the floor, with a crouch/land squash.
    grounded = resolve_rig_visual(PoseFrame(pose="happy", phase=0.0), assets.poses)
    airborne = resolve_rig_visual(PoseFrame(pose="happy", phase=0.48), assets.poses)
    landing = resolve_rig_visual(PoseFrame(pose="happy", phase=0.85), assets.poses)
    assert grounded.dy == pytest.approx(0.0) and grounded.scale_y == pytest.approx(1.0, abs=0.01)
    assert airborne.dy < -10.0
    assert landing.dy == pytest.approx(0.0) and landing.scale_y < 0.97
    # Legacy 2.5D dx/dy/scale/yaw/pitch must not move the rig a second time.
    from dataclasses import replace

    bank = SpriteBank(_rig_root(), image_files={}, rig=assets)
    calm = QImage(192, 192, QImage.Format_ARGB32_Premultiplied)
    legacy = QImage(192, 192, QImage.Format_ARGB32_Premultiplied)
    for img, extra in (
        (calm, {}),
        (legacy, {"dx": 0.12, "dy": -0.2, "scale_x": 0.82, "scale_y": 1.12, "yaw": 24.0, "pitch": -14.0}),
    ):
        img.fill(bg)
        painter = QPainter(img)
        draw_character(painter, 192.0, 192.0, replace(PoseFrame(pose="idle", phase=0.4), **extra), bank)
        painter.end()
    assert _pixel_diff(calm, legacy) == 0
    hit_wave_a = render_rig_preview(assets, size=192, pose="wave", phase=0.05, background=bg)
    hit_wave_b = render_rig_preview(assets, size=192, pose="wave", phase=0.45, background=bg)
    assert _pixel_diff(hit_wave_a, hit_wave_b) > 120
    hit_dance_a = render_rig_preview(assets, size=192, pose="dance", phase=0.12, background=bg)
    hit_dance_b = render_rig_preview(assets, size=192, pose="dance", phase=0.36, background=bg)
    assert _pixel_diff(hit_dance_a, hit_dance_b) > 120
    # Expression patches stop above the trial chin contour (no double chin).
    for name in ("happy", "surprised", "yawn", "pout"):
        patch = assets.patches[name].toImage().convertToFormat(QImage.Format_ARGB32)
        chin_y = int(assets.face.mouth[1] + 23)
        assert all(((patch.pixel(x, y) >> 24) & 0xFF) <= 8 for y in range(chin_y, 512, 4) for x in range(0, 512, 4)), name


def test_rig_renderer_integrates_with_sprite_bank_and_window_look():
    assets = RigAssets.load(_rig_root())
    bank = SpriteBank(_rig_root(), image_files={}, rig=assets)
    image = QImage(192, 192, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    draw_character(painter, 192.0, 192.0, PoseFrame(pose="wave", phase=0.25, look_x=0.5), bank)
    painter.end()
    opaque = sum(
        1 for y in range(0, 192, 3) for x in range(0, 192, 3)
        if (image.pixel(x, y) >> 24) & 0xFF > 32
    )
    assert opaque > 500

    from classmate.pet_window import PetWindow

    window = PetWindow(size=136)
    window._gaze_x, window._gaze_y = 0.6, -0.4
    frame = window.sample()[3]
    assert frame.look_x == pytest.approx(0.6) and frame.look_y == pytest.approx(-0.4)
    window.set_reduced_motion(True)
    frozen = window.sample()[3]
    assert frozen.look_x == 0.0 and frozen.look_y == 0.0 and frozen.phase == 0.0
    window.close()


def test_clip_atlases_play_24fps_and_fade_in_out():
    from classmate.pet_rig import _CLIP_FOR_ACTION

    assets = RigAssets.load(_rig_root())
    expected = {"wave", "happy", "dance", "wiggle", "kick", "ball",
                "stretch", "eat", "read", "icecream", "think", "shy"}
    assert expected <= set(assets.clips)
    for name in expected:
        meta = assets.clips[name]
        assert (meta["frames"], meta["fps"], meta["cols"], meta["rows"]) == (96, 24, 10, 10), name
        assert (meta["tile"], meta["canvas"], meta["duration"]) == (256, 512, 4.0), name
    # Aliases reuse neighbouring clips instead of falling back to a still pose.
    assert _CLIP_FOR_ACTION["jump"] == "happy" and _CLIP_FOR_ACTION["spin"] == "dance"
    assert assets.has_clip("jump") and assets.has_clip("spin") and not assets.has_clip("sleep")
    sheet = assets.clip_pixmap("kick")
    assert sheet is not None and sheet.width() == 2560 and sheet.height() == 2560

    def frame_of(action, pose, phase):
        return resolve_rig_visual(
            PoseFrame(pose=pose, phase=phase, action_key=action), assets.poses, assets.clips
        )

    start = frame_of("kick", "kick", 0.0)
    mid = frame_of("kick", "kick", 1.0)
    tail = frame_of("kick", "kick", 3.95)
    assert start.clip == "kick" and start.clip_frame == 0 and start.clip_opacity == 0.0
    assert mid.clip_frame == 24 and mid.clip_opacity == pytest.approx(1.0)
    assert tail.clip_frame == 94 and 0.0 < tail.clip_opacity < 0.2
    assert frame_of("wiggle", "dance", 1.0).clip == "wiggle"
    assert frame_of("dance", "dance", 1.0).clip == "dance"
    # Without available_clips the old pose-sprite fallback is untouched.
    legacy = resolve_rig_visual(PoseFrame(pose="kick", phase=1.0, action_key="kick"), assets.poses)
    assert legacy.clip == ""

    bg = QColor(251, 243, 232)
    before = render_rig_preview(assets, size=192, pose="kick", phase=0.2, background=bg, action_key="kick")
    after = render_rig_preview(assets, size=192, pose="kick", phase=1.05, background=bg, action_key="kick")
    assert _pixel_diff(before, after) > 300