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
    blink = render_rig_preview(assets, size=256, pose="idle", phase=1.78, background=bg)
    happy = render_rig_preview(assets, size=256, pose="happy", phase=0.32, background=bg)
    sleep = render_rig_preview(assets, size=256, pose="sleep", phase=0.6, background=bg)
    look_left = render_rig_preview(assets, size=256, pose="idle", phase=0.0, look_x=-1.0, background=bg)
    look_right = render_rig_preview(assets, size=256, pose="idle", phase=0.0, look_x=1.0, background=bg)
    assert _pixel_diff(idle, blink) > 15
    assert _pixel_diff(idle, happy) > 20
    assert _pixel_diff(idle, sleep) > 20
    assert _pixel_diff(look_left, look_right) > 8
    visual = resolve_rig_visual(PoseFrame(pose="idle", phase=1.78))
    assert visual.blink > 0.7 and visual.blink_expression == "sleep"
    assert resolve_rig_visual(PoseFrame(pose="sleep")).expression == "sleep"
    assert resolve_rig_visual(PoseFrame(pose="sleep")).fx == "zzz"
    assert set(assets.heads) >= {
        "neutral", "happy", "surprised", "wink", "sleep",
        "think", "eat", "shy", "pout", "listen", "yawn",
    }
    assert assets.head_pivot[0] == pytest.approx(assets.body_pivot[0]), "head/body must share vertical axis"
    assert assets.full_pixmap("neutral").size().width() == 512
    look = resolve_rig_visual(PoseFrame(pose="idle", look_x=1.0))
    assert look.dx > 1.0 and look.tilt > 1.0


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