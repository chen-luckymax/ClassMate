"""Pet liveliness upgrades (wind/phase/cross-fade/glow) and skin-pack contract."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

from classmate import pet_render
from classmate.pet_animations import (
    IMAGE_FILES,
    PoseFrame,
    can_crossfade_frames,
    compute_pose,
)
from classmate.pet_render import SpriteBank, configure_shared_bank, draw_character, draw_ground_glow
from classmate.pet_skins import (
    DEFAULT_SKIN_ID,
    baseline_skin,
    discover_skins,
    discover_skins_with_issues,
    resolve_skin,
    validate_skin_dir,
)
from classmate.pet_window import ASSET_DIR


@pytest.fixture(scope="module", autouse=True)
def _qapp():
    app = QApplication.instance() or QApplication(["pytest-pet-skins"])
    yield app


def test_actions_carry_wind_and_phase_signal():
    for action in ("wave", "eat", "dance", "happy", "sleep", "read", "think"):
        winds = [compute_pose(action, t / 12.0).wind for t in range(12)]
        assert max(abs(value) for value in winds) > 0.05, action
    frame = compute_pose("eat", 0.25)
    assert frame.phase == pytest.approx(0.25)
    dragged = compute_pose("idle", 0.3, dragging=True, drag_vx=180.0)
    assert dragged.phase == pytest.approx(0.3) and abs(dragged.wind) > 0.01


def test_new_keyframe_pairs_can_crossfade_without_ghosting_others():
    for pair in (("idle", "idle_blink"), ("wave", "wave_alt"), ("eat", "eat_alt"),
                 ("sleep", "sleep_alt"), ("happy", "jump_alt")):
        assert can_crossfade_frames(*pair) and can_crossfade_frames(pair[1], pair[0])
    assert not can_crossfade_frames("think", "listen")
    assert not can_crossfade_frames("idle", "dance")


def _render(frame: PoseFrame, size: int = 256) -> QImage:
    image = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    draw_character(painter, float(size), float(size), frame, pet_render.shared_bank())
    painter.end()
    return image


def _opaque_pixels(image: QImage) -> int:
    return sum(
        1 for y in range(image.height()) for x in range(image.width())
        if (image.pixel(x, y) >> 24) & 0xFF > 32
    )


def test_ground_glow_and_dynamic_sheen_render_visible_pixels():
    glow = QImage(200, 200, QImage.Format_ARGB32_Premultiplied)
    glow.fill(Qt.transparent)
    painter = QPainter(glow)
    draw_ground_glow(painter, 200.0, 200.0, 0.85, 0.4)
    painter.end()
    assert _opaque_pixels(glow) > 200

    still = _render(PoseFrame(pose="happy", glow=0.9, phase=0.0))
    moving = _render(PoseFrame(pose="happy", glow=0.9, phase=1.1))
    assert _opaque_pixels(still) > 1000
    assert still != moving, "phase must move the specular sweep, not freeze the sprite"


def _make_skin(root: Path, skin_id: str = "demo") -> Path:
    folder = root / "skins" / skin_id
    folder.mkdir(parents=True, exist_ok=True)
    for filename in set(IMAGE_FILES.values()):
        shutil.copyfile(Path(ASSET_DIR) / filename, folder / filename)
    manifest = {
        "id": skin_id, "name": "演示皮肤", "version": "1.0", "author": "tester",
        "license": "MIT", "description": "test pack", "poses": dict(IMAGE_FILES),
    }
    (folder / "skin.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    return folder


def test_baseline_and_missing_or_invalid_skin_fall_back(tmp_path: Path):
    baseline = baseline_skin(tmp_path)
    assert baseline.id == DEFAULT_SKIN_ID and baseline.baseline
    info, fell_back, reason = resolve_skin(tmp_path, None)
    assert info.id == DEFAULT_SKIN_ID and not fell_back and reason == ""
    info, fell_back, reason = resolve_skin(tmp_path, "not-there")
    assert info.id == DEFAULT_SKIN_ID and fell_back and reason == "skin_not_found"
    info, fell_back, reason = resolve_skin(tmp_path, "BAD ID!")
    assert info.id == DEFAULT_SKIN_ID and fell_back and reason == "invalid_skin_id"
    assert [skin.id for skin in discover_skins(tmp_path)] == [DEFAULT_SKIN_ID]


def test_valid_skin_pack_is_discovered_and_can_be_activated(tmp_path: Path):
    folder = _make_skin(tmp_path)
    info, errors = validate_skin_dir(tmp_path, folder)
    assert info is not None and not errors
    assert info.id == "demo" and len(info.images) == len(IMAGE_FILES)
    assert [skin.id for skin in discover_skins(tmp_path)] == [DEFAULT_SKIN_ID, "demo"]

    old_shared = pet_render._SHARED
    try:
        active, fell_back, reason = configure_shared_bank(tmp_path, "demo")
        assert active.id == "demo" and not fell_back and reason == ""
        assert pet_render.shared_bank().pixmap("idle").isNull() is False
        fallback, fell_back, reason = configure_shared_bank(tmp_path, "missing")
        assert fallback.id == DEFAULT_SKIN_ID and fell_back and reason == "skin_not_found"
    finally:
        pet_render._SHARED = old_shared


def test_invalid_skin_pack_is_rejected_with_specific_errors(tmp_path: Path):
    folder = _make_skin(tmp_path, "broken")
    manifest_path = folder / "skin.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["id"] = "baseline"
    manifest["poses"].pop("idle")
    manifest["poses"]["wave"] = "../outside.png"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    info, errors = validate_skin_dir(tmp_path, folder)
    assert info is None
    joined = " ".join(errors)
    assert "baseline" in joined and "目录名必须与 id 一致" in joined and "缺少画面" in joined

    wrong_dir = tmp_path / "skins" / "other"
    wrong_dir.mkdir(parents=True)
    (wrong_dir / "skin.json").write_text("{not json", encoding="utf-8")
    info, errors = validate_skin_dir(tmp_path, wrong_dir)
    assert info is None and "解析失败" in errors[0]

    skins, issues = discover_skins_with_issues(tmp_path)
    assert [skin.id for skin in skins] == [DEFAULT_SKIN_ID]
    by_folder = {issue.folder: issue.errors for issue in issues}
    assert set(by_folder) == {"broken", "other"}
    assert by_folder["broken"][0] == "目录名必须与 id 一致"
    assert "解析失败" in by_folder["other"][0]


def test_sway_keeps_face_center_column_rigid():
    from classmate.pet_render import _paint_sliced_body

    src = QImage(128, 128, QImage.Format_ARGB32_Premultiplied)
    src.fill(Qt.transparent)
    painter = QPainter(src)
    painter.fillRect(63, 0, 2, 128, Qt.red)
    painter.end()
    pix = QPixmap.fromImage(src)

    def centroid(wind: float) -> float:
        out = QImage(128, 128, QImage.Format_ARGB32_Premultiplied)
        out.fill(Qt.transparent)
        painter = QPainter(out)
        painter.translate(64.0, 64.0)
        _paint_sliced_body(painter, 128.0, 128.0, pix, wind)
        painter.end()
        total = weighted = 0.0
        for x in range(128):
            alpha = (out.pixel(x, 64) >> 24) & 0xFF
            total += alpha
            weighted += alpha * x
        assert total > 0
        return weighted / total

    assert abs(centroid(0.0) - 64.0) < 0.6
    assert abs(centroid(10.0) - centroid(0.0)) < 0.05


def test_sprite_bank_accepts_custom_image_mapping(tmp_path: Path):
    custom = dict(IMAGE_FILES)
    custom["idle"] = Path(ASSET_DIR).name + "/" + custom["idle"]
    bank = SpriteBank(tmp_path, image_files=custom)
    assert bank._key("idle") == "idle" and bank._key("unknown") == "idle"
    assert bank.images["idle"].startswith(Path(ASSET_DIR).name + "/")
    default_bank = SpriteBank(ASSET_DIR)
    assert not default_bank.pixmap("idle").isNull()