"""Offscreen tests for the PySide6 desktop pet ("小页").

Everything runs with ``QT_QPA_PLATFORM=offscreen`` so no window flashes on the
user's desktop and no microphone, network or real tutor call is touched.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, QUrl
from PySide6.QtGui import QImage, QMouseEvent, QPainter, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu

from classmate import desktop_theme, pet_controller, pet_tempo, pet_window, tutor
from classmate import segment_help
from classmate.config import Settings
from classmate.desktop_runs import desktop_command_path
from classmate.pet_animations import (
    ACTIONS,
    ALL_MENU_KEYS,
    IDLE_ACTION_KEYS,
    POSES,
    choose_idle_action,
    compute_pose,
    get_action,
)
from classmate.pet_app import PetApp
from classmate.pet_window import SPRITE_FILES, build_chat_html


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication(["pytest-pet"])
    yield app


def _make_run(settings: Settings, run_id: str, title: str, mtime: float | None = None) -> Path:
    folder = settings.data_dir / "videos" / run_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "timeline.json").write_text(
        json.dumps({"title": title, "duration": 600, "source_url": ""}, ensure_ascii=False),
        encoding="utf-8",
    )
    (folder / "run.json").write_text(
        json.dumps({"status": "done", "source": run_id}, ensure_ascii=False), encoding="utf-8"
    )
    (folder / "note.md").write_text("# 笔记\n结构体是自定义类型。\n", encoding="utf-8")
    if mtime is not None:
        os.utime(folder, (mtime, mtime))
    return folder


class FakeTutor:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.answer = "这一段在讲结构体：**把字段打包成一个新类型** [00:12]。\n\n比如：\n`type User struct`"
        self.delay = 0.0
        self.error: Exception | None = None

    def answer_question(self, settings, **kwargs):
        self.calls.append(kwargs)
        if self.delay:
            time.sleep(self.delay)
        if self.error is not None:
            raise self.error
        return self.answer


class FakeAudio:
    size = 1234


class FakeRecorder:
    instances: list["FakeRecorder"] = []
    start_error: Exception | None = None
    stop_error = ""

    def __init__(self) -> None:
        self.error = ""
        self.started = False
        self.stopped = False
        FakeRecorder.instances.append(self)

    def start(self) -> None:
        if FakeRecorder.start_error is not None:
            raise FakeRecorder.start_error
        self.started = True

    def busy(self) -> bool:
        return False

    def stop(self):
        self.stopped = True
        if FakeRecorder.stop_error:
            return None, FakeRecorder.stop_error
        return FakeAudio(), ""


@pytest.fixture
def fake_tutor(monkeypatch):
    fake = FakeTutor()
    monkeypatch.setattr(tutor, "answer_question", fake.answer_question)
    monkeypatch.setattr(tutor, "note_markdown", lambda work_dir: "# 笔记\n结构体是自定义类型。")
    monkeypatch.setattr(
        segment_help,
        "segment_window",
        lambda work_dir, t: {"ok": True, "start": 60.0, "end": 120.0, "title": "结构体"},
    )
    monkeypatch.setattr(pet_controller, "capture_foreground", lambda: {})
    return fake


@pytest.fixture
def settings(tmp_path, fake_tutor):
    data = Settings(data_dir=tmp_path / "data")
    _make_run(data, "demo", "8小时带你快速入门Go语言 · 结构体", mtime=time.time())
    return data


@pytest.fixture
def pa(qapp, settings):
    app = PetApp(settings, hotkey_spec="", hidden=True)
    app.controller.refresh()
    yield app
    app.shutdown()
    qapp.processEvents()


def wait_until(predicate, timeout_ms: int = 4000) -> bool:
    deadline = time.time() + timeout_ms / 1000.0
    while time.time() < deadline:
        QApplication.processEvents()
        if predicate():
            return True
        QTest.qWait(20)
    return bool(predicate())


def _rgba_bytes(widget) -> tuple[bytes, QImage]:
    image = widget.grab().toImage().convertToFormat(QImage.Format_RGBA8888)
    return bytes(image.constBits()), image


# -- boot / assets / animation ------------------------------------------


def test_boot_shows_pet_and_recent_course(pa):
    state = pa.controller
    assert state.run is not None
    assert state.run["run_id"] == "demo"
    assert state._match_source == "recent"
    assert state.pet_state == "idle"
    assert state.status
    # --hidden 只收起问答卡，桌宠本体必须可见
    assert pa.pet.isVisible()
    assert not pa.card.isVisible()
    assert pa.pet.windowTitle() == "课伴"
    assert pa.card.windowTitle() == "课伴"
    payload = json.loads((pa.settings.data_dir / "desktop_state.json").read_text(encoding="utf-8"))
    assert payload["engine"] == "pyside6"
    assert payload["orb"] is True
    assert payload["panel_open"] is False
    assert payload["run_id"] == "demo"
    assert payload["orb_pos"] == {"x": pa.pet.x(), "y": pa.pet.y()}
    assert payload["pet_bounds"]["w"] == pa.pet.width()
    for key in ("status", "match_source", "manual_run_id", "t", "playhead", "pid", "ts", "hotkey"):
        assert key in payload


def test_all_sprite_states_are_transparent_and_crisp(qapp):
    base = Path(pet_window.ASSET_DIR)
    assert set(SPRITE_FILES) == set(POSES)
    assert len(SPRITE_FILES) >= 17
    hashes: set[str] = set()
    total_bytes = 0
    for state, filename in SPRITE_FILES.items():
        path = base / filename
        assert path.exists(), f"missing sprite {filename}"
        total_bytes += path.stat().st_size
        hashes.add(hashlib.md5(path.read_bytes()).hexdigest())
        pix = QPixmap(str(path))
        assert not pix.isNull()
        assert pix.width() == 512 and pix.height() == 512
        image = pix.toImage().convertToFormat(QImage.Format_RGBA8888)
        alpha = bytes(image.constBits())[3::4]
        assert alpha[0] == 0, f"{state} corner should be transparent"
        assert max(alpha) > 200, f"{state} sprite looks empty"
        assert sum(1 for a in alpha if a > 180) > image.width() * image.height() * 0.12
    assert len(hashes) == len(SPRITE_FILES), "every pose must have distinct artwork"
    assert total_bytes < 5 * 1024 * 1024, "sprite pack should stay small"


def _render_pet_frame(frame, size: int = 160) -> QImage:
    from classmate.pet_render import SpriteBank, draw_character

    img = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    painter = QPainter(img)
    draw_character(painter, size, size, frame, SpriteBank())
    painter.end()
    return img


def test_2p5d_renderer_has_volume_light_and_perspective(qapp):
    from classmate.pet_animations import PoseFrame
    from classmate.pet_render import SpriteBank, perspective_transform

    bank = SpriteBank()
    base = bank.pixmap("idle").toImage().convertToFormat(QImage.Format_RGBA8888)
    lit = bank.lit("idle").toImage().convertToFormat(QImage.Format_RGBA8888)
    assert bytes(base.constBits()) != bytes(lit.constBits()), "baked warm/cool light pass should change the sprite"
    assert bytes(base.constBits())[3::4] == bytes(lit.constBits())[3::4], "lighting must not alter the alpha silhouette"
    for layer in (bank.rim("idle"), bank.sheen("idle")):
        assert not layer.isNull()
        img = layer.toImage().convertToFormat(QImage.Format_RGBA8888)
        assert max(bytes(img.constBits())[3::4]) > 0

    ident = perspective_transform(0.0, 0.0, 160.0)
    pt = ident.map(QPointF(12.0, -18.0))
    assert abs(pt.x() - 12.0) < 1e-4 and abs(pt.y() + 18.0) < 1e-4
    yaw_t = perspective_transform(30.0, 0.0, 160.0)
    right = yaw_t.map(QPointF(80.0, 0.0))
    left = yaw_t.map(QPointF(-80.0, 0.0))
    assert right.x() < 80.0 and left.x() > -80.0, "perspective must foreshorten the receding side asymmetrically"
    assert abs(right.x()) < abs(left.x())

    flat = _render_pet_frame(PoseFrame("idle"))
    turned = _render_pet_frame(PoseFrame("idle", yaw=28.0, pitch=-6.0, glow=0.75))
    assert bytes(flat.constBits()) != bytes(turned.constBits()), "yaw/pitch/glow must change rendered pixels"
    alpha = bytes(turned.constBits())[3::4]
    assert sum(1 for a in alpha if a > 180) > 500


def test_pet_paints_every_pose_and_idle_animates(pa):
    pa.pet.show()
    first_bytes, first_image = _rgba_bytes(pa.pet)
    QTest.qWait(140)
    second_bytes, _ = _rgba_bytes(pa.pet)
    assert first_bytes != second_bytes, "idle animation should visibly move"
    differing = sum(1 for a, b in zip(first_bytes, second_bytes) if a != b)
    assert differing > 400
    for pose in POSES:
        pa.pet.set_state(pose)
        QApplication.processEvents()
        data, image = _rgba_bytes(pa.pet)
        assert data != b""
        alpha = bytes(image.constBits())[3::4]
        assert sum(1 for a in alpha if a > 180) > 500
    pa.pet.set_state("idle")


def test_idle_scheduler_plays_varied_actions(pa):
    pa.pet.show()
    pa.pet._rng = random.Random(42)
    seen: list[str] = []
    for _ in range(14):
        pa.pet._active_key = None
        pa.pet._director.defer(time.monotonic(), 0.0)
        key = pa.pet._maybe_trigger_idle()
        assert key in IDLE_ACTION_KEYS
        assert pa.pet.current_action() == key
        # Sample at a fixed instant inside the action: reacting keyframes
        # (e.g. jump_alt/eat_alt) start as early as 0.10s, so a wall-clock
        # sample can flake on a slow machine.
        assert pa.pet.current_frame(pa.pet._active_start + 0.01).pose == ACTIONS[key].pose
        seen.append(key)
    assert len(set(seen)) >= 5, f"idle rotation too repetitive: {seen}"
    pa.pet._active_key = None
    pa.pet._director.defer(time.monotonic(), 999.0)


def test_action_menu_and_bubble_are_real(pa):
    pa.pet.show()
    pa.pet._director.defer(time.monotonic(), 999.0)
    QApplication.processEvents()
    menu = QMenu()
    actions = pa._populate_action_menu(menu)
    assert len(actions) == len(ALL_MENU_KEYS)
    labels = [action.text() for action in actions]
    for label in ("挥挥手", "蹦蹦跳跳", "转个圈圈", "跳个舞", "踢毽子", "抛接小球", "干饭", "看书", "摸摸头"):
        assert any(label in text for text in labels), f"动作菜单缺少 {label}"
    wave_action = next(action for action in actions if action.data() == "wave")
    wave_action.trigger()
    QApplication.processEvents()
    assert pa.pet.current_action() == "wave"
    assert pa.pet.bubble.isVisible()
    assert pa.pet.bubble.text() in ACTIONS["wave"].lines
    spin_action = next(action for action in actions if action.data() == "spin")
    spin_action.trigger()
    QApplication.processEvents()
    assert pa.pet.current_action() == "spin"
    assert pa.pet.play_action("idle") is False
    assert pa.pet.play_action("not-a-real-action") is False
    assert pa.pet.play_random_action(announce=False) in IDLE_ACTION_KEYS
    assert make_tray_icon_is_valid()


def make_tray_icon_is_valid() -> bool:
    from classmate.pet_app import make_tray_icon

    icon = make_tray_icon()
    return not icon.isNull() and not icon.pixmap(32, 32).isNull()


def test_action_frames_are_visibly_different(pa):
    pa.pet.show()
    pa.pet._director.defer(time.monotonic(), 999.0)
    assert pa.pet.play_action("spin", announce=False)
    pa.pet._active_start = time.monotonic()
    img_a = _rgba_bytes(pa.pet)[1]
    # Repaint at a fixed offset from the action start instead of trusting the
    # wall clock: a slow machine could otherwise drift past the action window
    # (or into a keyframe such as jump_alt) and flake.
    pa.pet._active_start = time.monotonic() - 0.45
    QApplication.processEvents()
    img_b = _rgba_bytes(pa.pet)[1]
    diff = sum(1 for a, b in zip(img_a.constBits(), img_b.constBits()) if a != b)
    assert diff > 600, "spin should rotate into a clearly different silhouette"
    assert pa.pet.play_action("jump", announce=False)
    jump_start = pa.pet._active_start
    assert pa.pet.current_frame(jump_start + 0.01).pose == "happy"
    assert pa.pet.current_frame(jump_start + 0.54).pose == "jump_alt"
    pa.pet._active_start = time.monotonic() - 0.54
    QApplication.processEvents()
    img_jump = _rgba_bytes(pa.pet)[1]
    assert bytes(img_jump.constBits()) != bytes(img_a.constBits())
    for key in ALL_MENU_KEYS:
        assert pa.pet.play_action(key, announce=False)
        spec = ACTIONS[key]
        start = pa.pet._active_start
        assert pa.pet.current_frame(start + 0.01).pose == spec.pose, key
        for kf in spec.keyframes:
            middle = (kf.start + kf.end) / 2.0
            assert pa.pet.current_frame(start + middle).pose == kf.pose, (key, kf)
        pa.pet._active_start = time.monotonic()
        QApplication.processEvents()
        data, image = _rgba_bytes(pa.pet)
        assert data != b""
        alpha = bytes(image.constBits())[3::4]
        assert sum(1 for a in alpha if a > 180) > 500, f"{key} rendered blank"
    pa.pet._active_key = None
    pa.pet.set_state("idle")


def test_bubble_is_click_through_and_auto_hides(pa):
    pa.pet.show()
    pa.pet.say("测试气泡", 300)
    QApplication.processEvents()
    bubble = pa.pet.bubble
    assert bubble.isVisible() and bubble.text() == "测试气泡"
    flags = bubble.windowFlags()
    assert bool(flags & Qt.WindowTransparentForInput)
    assert bubble.testAttribute(Qt.WA_TransparentForMouseEvents)
    assert wait_until(lambda: not bubble.isVisible(), 1800)


def test_bubble_text_has_padding_and_never_clips(pa):
    pa.pet.show()
    bubble = pa.pet.bubble
    samples = [
        "别摇啦，晕乎乎…",
        "伸个懒腰~",
        "Go 里的 struct tag 就是给字段加备注的小纸条，考试别写错～",
        "这一步没听懂没关系，可以点「语音」直接问我。",
    ]
    for text in samples:
        bubble.show_for(text, pa.pet.frameGeometry(), 5000)
        QApplication.processEvents()
        lines = bubble.layout_lines()
        assert "".join(lines) == text
        img = QImage(bubble.size(), QImage.Format_RGB32)
        img.fill(0xFFFFFFFF)
        bubble.render(img)
        xs, ys = [], []
        for y in range(img.height()):
            for x in range(img.width()):
                px = img.pixelColor(x, y)
                if px.red() < 130 and px.green() < 110 and px.blue() < 100:
                    xs.append(x)
                    ys.append(y)
        assert len(xs) > 30, f"文字没有画出来：{text}"
        assert min(xs) >= 7 and max(xs) <= bubble.width() - 8, f"文字碰到左右边框：{text}"
        assert min(ys) >= 5 and max(ys) <= bubble.height() - 9, f"文字顶到边框/尾巴：{text} {min(ys)}..{max(ys)}/{bubble.height()}"
    bubble.hide_bubble()


def test_drag_uses_surprised_pose_and_shaking_pouts(pa):
    pa.pet.show()
    pa.pet._director.defer(time.monotonic(), 999.0)
    start = QPoint(68, 68)
    global_point = QPointF(pa.pet.mapToGlobal(start))
    press = QMouseEvent(QEvent.MouseButtonPress, QPointF(start), global_point, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    QApplication.sendEvent(pa.pet, press)
    offsets = [-46, 46, -46, 46, -30]
    current = global_point
    for dx in offsets:
        QTest.qWait(14)
        current = current + QPointF(dx, 0)
        move = QMouseEvent(QEvent.MouseMove, QPointF(start), current, Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
        QApplication.sendEvent(pa.pet, move)
    assert pa.pet.active_action() == "drag"
    # Drag has a single pose; sample it explicitly instead of reading the wall clock.
    assert pa.pet.current_frame(pa.pet._drag_started + 0.05).pose == "surprised"
    release = QMouseEvent(QEvent.MouseButtonRelease, QPointF(start), current, Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
    QApplication.sendEvent(pa.pet, release)
    QApplication.processEvents()
    assert not pa.card.isVisible()
    assert pa.pet.current_action() == "pout"
    assert "别摇" in pa.pet.bubble.text()


# -- input / drag / click / size ---------------------------------------


def test_real_qt_click_toggles_card(pa):
    pa.pet.show()
    pa.pet._director.defer(time.monotonic(), 999.0)
    QTest.mouseClick(pa.pet, Qt.LeftButton, pos=QPoint(68, 68))
    QApplication.processEvents()
    assert pa.card.isVisible()
    assert pa.pet.current_action() == "bounce", "clicking should play an immediate squash-bounce reaction"
    # `bounce` switches to jump_alt from 0.10s to 0.32s; sample at a fixed
    # instant so a loaded machine cannot push the assertion into that window.
    assert pa.pet.current_frame(pa.pet._active_start + 0.01).pose == "happy"
    assert pa.pet.current_frame(pa.pet._active_start + 0.20).pose == "jump_alt"
    payload = json.loads((pa.settings.data_dir / "desktop_state.json").read_text(encoding="utf-8"))
    assert payload["panel_open"] is True
    QTest.mouseClick(pa.pet, Qt.LeftButton, pos=QPoint(68, 68))
    QApplication.processEvents()
    assert not pa.card.isVisible()


def test_hover_pointer_creates_tilt_parallax_without_losing_depth_fields(pa):
    from classmate.pet_animations import PET_SIZES

    pa.pet.show()
    pa.pet._director.defer(time.monotonic(), 999.0)
    pa.pet.set_state("idle")
    QApplication.processEvents()
    base = pa.pet.current_frame()
    pa.pet._hover = True
    pa.pet._pointer_x = 1.0
    pa.pet._pointer_y = -0.8
    for _ in range(12):
        pa.pet._on_tick()
    frame = pa.pet.current_frame()
    assert frame.yaw > base.yaw + 3.0, "hovering on the right should turn the pet toward the pointer"
    assert frame.pitch > base.pitch + 1.0
    assert frame.scale_x > base.scale_x and frame.glow > base.glow
    pa.pet._hover = False
    pa.pet._pointer_x = 0.0
    pa.pet._pointer_y = 0.0
    for _ in range(45):
        pa.pet._on_tick()
    assert abs(pa.pet._sway_x) < 0.05 and abs(pa.pet._sway_y) < 0.05
    assert [px for _label, px in PET_SIZES] == [96, 112, 136, 168]
    for _label, px in PET_SIZES:
        pa._set_pet_size(px)
        QApplication.processEvents()
        assert pa.pet.sprite_size() == px
        from classmate.pet_stage import window_size_for_sprite
        expected = window_size_for_sprite(px)
        assert pa.pet.width() == expected and pa.pet.height() == expected
        saved = json.loads((pa.settings.data_dir / "pet_ui.json").read_text(encoding="utf-8"))
        assert saved["size"] == px
    pa._set_pet_size(136)


def test_action_menu_has_group_headers_and_emoji(pa):
    menu = QMenu()
    actions = pa._populate_action_menu(menu)
    headers = [a for a in menu.actions() if not a.isSeparator() and not a.isEnabled()]
    assert len(headers) == 3
    assert [h.text() for h in headers] == ["✨ 活力", "🍊 陪伴", "💭 小情绪"]
    assert len(actions) == len(ALL_MENU_KEYS)
    for action in actions:
        key = action.data()
        assert ACTIONS[key].emoji in action.text()
        assert ACTIONS[key].label in action.text()


def test_menu_toggles_bubble_pin_and_hide(pa):
    pa.pet.show()
    pa.pet._director.defer(time.monotonic(), 999.0)
    QApplication.processEvents()
    menu = pa._build_pet_menu()
    by_text = {action.text(): action for action in menu.actions() if not action.isSeparator()}
    for label in ("💭 说话气泡", "📌 置顶显示", "🙈 隐藏小页"):
        assert label in by_text
    bubble_action = by_text["💭 说话气泡"]
    pin_action = by_text["📌 置顶显示"]
    assert bubble_action.isCheckable() and bubble_action.isChecked()
    assert pin_action.isCheckable() and pin_action.isChecked()

    pa.pet.say("气泡开关测试", 1000)
    QApplication.processEvents()
    assert pa.pet.bubble.isVisible()
    bubble_action.trigger()
    QApplication.processEvents()
    assert not pa.pet.bubble_enabled and not pa.pet.bubble.isVisible()
    pa.pet.say("不应该出现", 1000)
    assert not pa.pet.bubble.isVisible()
    saved = json.loads((pa.settings.data_dir / "pet_ui.json").read_text(encoding="utf-8"))
    assert saved["bubble"] is False and saved["pinned"] is True
    bubble_action.trigger()
    QApplication.processEvents()
    assert pa.pet.bubble_enabled

    pin_action.trigger()
    QApplication.processEvents()
    assert not pa.pet.is_pinned()
    saved = json.loads((pa.settings.data_dir / "pet_ui.json").read_text(encoding="utf-8"))
    assert saved["pinned"] is False
    pin_action.trigger()
    QApplication.processEvents()
    assert pa.pet.is_pinned()

    by_text["🙈 隐藏小页"].trigger()
    QApplication.processEvents()
    assert not pa.pet.isVisible()
    pa.show_pet()
    QApplication.processEvents()
    assert pa.pet.isVisible()


def test_drag_moves_pet_saves_position_without_opening_card(pa):
    pa.pet.show()
    start = pa.pet.pos()
    local = QPointF(68, 68)
    global_point = QPointF(pa.pet.mapToGlobal(QPoint(68, 68)))
    press = QMouseEvent(
        QEvent.MouseButtonPress, local, global_point, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier
    )
    QApplication.sendEvent(pa.pet, press)
    moved_global = global_point + QPointF(-42, -30)
    move = QMouseEvent(
        QEvent.MouseMove,
        local + QPointF(-42, -30),
        moved_global,
        Qt.NoButton,
        Qt.LeftButton,
        Qt.NoModifier,
    )
    QApplication.sendEvent(pa.pet, move)
    release = QMouseEvent(
        QEvent.MouseButtonRelease,
        local + QPointF(-42, -30),
        moved_global,
        Qt.LeftButton,
        Qt.NoButton,
        Qt.NoModifier,
    )
    QApplication.sendEvent(pa.pet, release)
    QApplication.processEvents()
    assert pa.pet.pos() != start
    assert not pa.card.isVisible(), "dragging must not be mistaken for a click"
    saved = json.loads((pa.settings.data_dir / "pet_ui.json").read_text(encoding="utf-8"))
    assert saved["pos"] == {"x": pa.pet.x(), "y": pa.pet.y()}


def test_escape_hides_card_and_size_persists(pa):
    pa.show_card()
    QApplication.processEvents()
    assert pa.card.isVisible()
    QTest.keyClick(pa.card, Qt.Key_Escape)
    QApplication.processEvents()
    assert not pa.card.isVisible()

    pa._set_pet_size(168)
    QApplication.processEvents()
    assert pa.pet.sprite_size() == 168
    from classmate.pet_stage import window_size_for_sprite
    expected = window_size_for_sprite(168)
    assert pa.pet.width() == expected and pa.pet.height() == expected
    saved = json.loads((pa.settings.data_dir / "pet_ui.json").read_text(encoding="utf-8"))
    assert saved["size"] == 168
    pa.show_card()
    QApplication.processEvents()
    assert pa.card.isVisible()
    pa._set_pet_size(136)
    assert pa.pet.width() == window_size_for_sprite(136)


def test_card_clamps_inside_screen(pa):
    pa.show_card()
    QApplication.processEvents()
    screen = QApplication.primaryScreen().availableGeometry()
    geo = pa.card.frameGeometry()
    assert screen.left() <= geo.left() and geo.right() <= screen.right()
    assert screen.top() <= geo.top() and geo.bottom() <= screen.bottom()


# -- ask flow / text / rendering ---------------------------------------


def test_quick_question_answers_and_updates_ui(pa, fake_tutor):
    pa.show_card()
    QApplication.processEvents()
    QTest.mouseClick(pa.card.quick_btns[2], Qt.LeftButton)
    QApplication.processEvents()
    assert pa.controller.busy is True
    assert pa.controller.pet_state == "think"
    assert all(not button.isEnabled() for button in pa.card.quick_btns)
    assert pa.controller.current_chat()[0]["role"] == "user"
    assert "总结" in pa.controller.current_chat()[0]["content"]

    assert wait_until(lambda: not pa.controller.busy, 3000)
    QTest.qWait(30)
    chat = pa.controller.current_chat()
    assert [m["role"] for m in chat] == ["user", "assistant"]
    assert chat[1]["content"] == fake_tutor.answer
    assert pa.controller.pet_state == "happy"
    assert all(button.isEnabled() for button in pa.card.quick_btns)
    assert pa.card.send_btn.isEnabled()
    plain = pa.card.chat.toPlainText()
    assert "把字段打包成一个新类型" in plain
    assert "小页" in plain or "你" in plain
    payload = json.loads((pa.settings.data_dir / "desktop_state.json").read_text(encoding="utf-8"))
    assert payload["last_answer"]
    assert len(fake_tutor.calls) == 1
    assert fake_tutor.calls[0]["playhead"] == pa.controller.t
    assert fake_tutor.calls[0]["question"]


def test_typing_send_clears_input_and_empty_guides(pa, fake_tutor):
    pa.show_card()
    QApplication.processEvents()
    QTest.mouseClick(pa.card.send_btn, Qt.LeftButton)
    QApplication.processEvents()
    assert "先写一句" in pa.card.status_label.text()
    assert len(pa.controller.current_chat()) == 0

    pa.card.input.setText("结构体 tag 是干嘛的")
    QTest.mouseClick(pa.card.send_btn, Qt.LeftButton)
    QApplication.processEvents()
    assert pa.card.input.text() == ""
    assert wait_until(lambda: not pa.controller.busy, 3000)
    assert pa.controller.current_chat()[0]["content"] == "结构体 tag 是干嘛的"


def test_enter_key_sends_question(pa, fake_tutor):
    pa.show_card()
    QApplication.processEvents()
    pa.card.input.setText("回车发送测试")
    QTest.keyClick(pa.card.input, Qt.Key_Return)
    QApplication.processEvents()
    assert pa.controller.busy is True
    assert wait_until(lambda: len(pa.controller.current_chat()) >= 2, 3000)
    assert pa.controller.current_chat()[0]["content"] == "回车发送测试"


def test_no_course_keeps_typed_question_and_guides(qapp, tmp_path, fake_tutor):
    settings = Settings(data_dir=tmp_path / "empty")
    app = PetApp(settings, hotkey_spec="", hidden=True)
    try:
        app.controller.refresh()
        assert app.controller.run is None
        assert "还没有课程笔记" in app.controller.status
        app.show_card()
        QApplication.processEvents()
        assert app.controller.ask("hello") is False
        app.card.input.setText("先别丢")
        app.card._submit()
        QApplication.processEvents()
        assert app.card.input.text() == "先别丢"
        assert "还没有可用的课程笔记" in app.card.status_label.text()
    finally:
        app.shutdown()


def test_tutor_error_becomes_friendly_message(pa, fake_tutor):
    fake_tutor.error = RuntimeError("模型超时")
    pa.show_card()
    pa.card.input.setText("会失败的问题")
    pa.card._submit()
    assert wait_until(lambda: not pa.controller.busy, 3000)
    QTest.qWait(30)
    last = pa.controller.current_chat()[-1]
    assert last["role"] == "assistant" and last.get("error") is True
    assert "暂时没回应" in last["content"]
    assert "模型超时" in last["content"]
    assert "没解释成" in pa.controller.status
    assert pa.controller.pet_state == "idle"


def test_long_answer_scrolls_inside_fixed_card(pa, fake_tutor):
    fake_tutor.answer = "\n".join(f"第 {i} 条：这是很长的解释内容，用来确认卡片不会被撑破。" for i in range(50))
    pa.show_card()
    QApplication.processEvents()
    pa.card.input.setText("给我一个很长的回答")
    pa.card._submit()
    assert wait_until(lambda: not pa.controller.busy, 3000)
    QTest.qWait(120)
    QApplication.processEvents()
    assert pa.card.width() == 432 and pa.card.height() == 620
    bar = pa.card.chat.verticalScrollBar()
    assert bar.maximum() > 0
    assert bar.value() >= bar.maximum() - 2
    assert pa.card.input.isVisible() and pa.card.voice_btn.isVisible()


def test_timestamp_links_are_clickable_and_html_is_escaped(pa, fake_tutor):
    opened: list[float | None] = []
    pa.controller.open_site = lambda seconds=None: opened.append(seconds)
    pa.show_card()
    QApplication.processEvents()
    pa.controller._chat("demo").append(
        {"role": "assistant", "content": "看 <b>这里</b> [00:12] 和 [跳到 01:02] [bad](javascript:alert(1))"}
    )
    html = build_chat_html(pa.controller)
    assert "<b>这里</b>" not in html  # user/model angle brackets must be escaped
    assert "&lt;b&gt;这里&lt;/b&gt;" in html
    assert "classmate-ts:12.0" in html
    assert "classmate-ts:62.0" in html
    pa.card.refresh_conversation()
    QApplication.processEvents()
    pa.card.timestampClicked.emit(12.0)
    assert opened[-1] == 12.0
    pa.card._on_anchor(QUrl("classmate-ts:62.0"))
    assert opened[-1] == 62.0


def test_markdown_bold_and_code_render_in_chat(pa, fake_tutor):
    pa.show_card()
    QApplication.processEvents()
    pa.card.input.setText("看看格式")
    pa.card._submit()
    assert wait_until(lambda: not pa.controller.busy, 3000)
    QTest.qWait(30)
    html = pa.card.chat.toHtml()
    assert "font-weight:700" in html or "font-weight:600" in html or "<b" in html
    assert "把字段打包成一个新类型" in pa.card.chat.toPlainText()
    assert "type User struct" in pa.card.chat.toPlainText()


# -- voice ---------------------------------------------------------------


def test_voice_toggle_records_transcribes_and_asks(pa, fake_tutor, monkeypatch):
    from classmate import desktop_voice

    FakeRecorder.instances = []
    FakeRecorder.start_error = None
    FakeRecorder.stop_error = ""
    calls: list[object] = []

    def fake_transcribe(audio, settings):
        calls.append(audio)
        assert settings is pa.settings
        return "语音里问的问题"

    monkeypatch.setattr(desktop_voice, "MicRecorder", FakeRecorder)
    monkeypatch.setattr(desktop_voice, "transcribe_recording", fake_transcribe)
    pa.show_card()
    QApplication.processEvents()

    QTest.mouseClick(pa.card.voice_btn, Qt.LeftButton)
    QApplication.processEvents()
    assert pa.controller.recording is True
    assert pa.controller.pet_state == "listen"
    assert pa.card.voice_btn.text() == "停止"
    assert FakeRecorder.instances and FakeRecorder.instances[-1].started

    QTest.mouseClick(pa.card.voice_btn, Qt.LeftButton)
    QApplication.processEvents()
    assert wait_until(lambda: FakeRecorder.instances[-1].stopped is True, 2000)
    assert wait_until(lambda: not pa.controller.busy and not pa.controller.voice_busy, 3000)
    assert calls, "transcribe_recording should have been called"
    assert pa.controller.current_chat()[0]["content"] == "语音里问的问题"
    assert pa.controller.current_chat()[-1]["role"] == "assistant"
    assert pa.card.voice_btn.text() == "语音"
    assert pa.controller.recording is False


def test_voice_start_failure_is_reported(pa, monkeypatch):
    from classmate import desktop_voice

    FakeRecorder.start_error = RuntimeError("没有麦克风")
    FakeRecorder.stop_error = ""
    monkeypatch.setattr(desktop_voice, "MicRecorder", FakeRecorder)
    pa.show_card()
    QApplication.processEvents()
    QTest.mouseClick(pa.card.voice_btn, Qt.LeftButton)
    QApplication.processEvents()
    assert "语音打不开" in pa.controller.status
    assert "没有麦克风" in pa.controller.status
    assert pa.controller.recording is False
    assert pa.controller.pet_state == "idle"
    assert pa.card.voice_btn.text() == "语音"


def test_voice_stop_error_and_transcribe_error(pa, monkeypatch):
    from classmate import desktop_voice

    FakeRecorder.start_error = None
    FakeRecorder.stop_error = "麦克风被占用"
    monkeypatch.setattr(desktop_voice, "MicRecorder", FakeRecorder)
    pa.show_card()
    QTest.mouseClick(pa.card.voice_btn, Qt.LeftButton)
    QApplication.processEvents()
    QTest.mouseClick(pa.card.voice_btn, Qt.LeftButton)
    QApplication.processEvents()
    assert wait_until(lambda: "没录上音" in pa.controller.status, 2000)
    assert "麦克风被占用" in pa.controller.status
    assert pa.controller.recording is False and pa.controller.voice_busy is False

    FakeRecorder.stop_error = ""
    monkeypatch.setattr(
        desktop_voice, "transcribe_recording", lambda audio, settings: (_ for _ in ()).throw(RuntimeError("ASR 挂了"))
    )
    QTest.mouseClick(pa.card.voice_btn, Qt.LeftButton)
    QApplication.processEvents()
    QTest.mouseClick(pa.card.voice_btn, Qt.LeftButton)
    assert wait_until(lambda: not pa.controller.voice_busy and not pa.controller.busy, 3000)
    assert "语音转文字失败" in pa.controller.status
    assert "ASR 挂了" in pa.controller.status
    assert pa.controller.recording is False
    assert pa.controller.pet_state == "idle"


def test_voice_ignores_empty_transcript(pa, fake_tutor, monkeypatch):
    from classmate import desktop_voice

    FakeRecorder.start_error = None
    FakeRecorder.stop_error = ""
    monkeypatch.setattr(desktop_voice, "MicRecorder", FakeRecorder)
    monkeypatch.setattr(desktop_voice, "transcribe_recording", lambda audio, settings: "   ")
    pa.show_card()
    QApplication.processEvents()
    QTest.mouseClick(pa.card.voice_btn, Qt.LeftButton)
    QTest.mouseClick(pa.card.voice_btn, Qt.LeftButton)
    assert wait_until(lambda: not pa.controller.voice_busy and not pa.controller.recording, 3000)
    assert "没听清" in pa.controller.status
    assert pa.controller.pet_state == "idle"
    assert pa.controller.current_chat() == []


# -- course switching / commands / context ------------------------------


def test_manual_switch_and_auto_recover(pa):
    other = {"run_id": "other", "title": "另一节课", "work_dir": str(pa.settings.data_dir / "videos" / "other")}
    pa.controller.select_manual(other)
    assert pa.controller.run["run_id"] == "other"
    assert pa.controller._match_source == "manual"
    assert pa.controller._manual_run_id == "other"
    assert "已换到" in pa.controller.context_payload()["eyebrow"]
    pa.controller.use_auto_match()
    assert pa.controller._manual_run_id == ""
    assert pa.controller.run["run_id"] == "demo"
    assert pa.controller._match_source == "recent"


def test_context_payload_reflects_live_playhead(pa):
    pa.controller.t = 75.0
    pa.controller._live = True
    payload = pa.controller.context_payload()
    assert payload["time"] == "01:15"
    assert payload["has_run"] is True
    assert payload["course"]
    assert "01:15" in payload["meta"]


def test_command_file_show_toggle_hide(pa):
    path = desktop_command_path(pa.settings)
    base = time.time()
    path.write_text(json.dumps({"action": "show", "ts": base}), encoding="utf-8")
    pa._check_command()
    QApplication.processEvents()
    assert pa.pet.isVisible() and not pa.card.isVisible()

    path.write_text(json.dumps({"action": "show", "ts": base + 1, "open_card": True}), encoding="utf-8")
    pa._check_command()
    QApplication.processEvents()
    assert pa.card.isVisible()

    path.write_text(json.dumps({"action": "toggle", "ts": base + 2}), encoding="utf-8")
    pa._check_command()
    QApplication.processEvents()
    assert not pa.card.isVisible()

    path.write_text(json.dumps({"action": "hide", "ts": base + 3}), encoding="utf-8")
    pa._check_command()
    QApplication.processEvents()
    assert not pa.card.isVisible()


def test_state_file_contains_card_bounds_when_open(pa):
    pa.show_card()
    QApplication.processEvents()
    payload = json.loads((pa.settings.data_dir / "desktop_state.json").read_text(encoding="utf-8"))
    assert payload["panel_open"] is True
    assert payload["ask_bounds"]["w"] == 432
    assert payload["ask_bounds"]["h"] == 620
    pa.hide_card()
    payload = json.loads((pa.settings.data_dir / "desktop_state.json").read_text(encoding="utf-8"))
    assert payload["panel_open"] is False
    assert payload["ask_bounds"] == {}


def test_chat_history_is_kept_per_run(pa, fake_tutor):
    pa.show_card()
    pa.card.input.setText("第一节课的问题")
    pa.card._submit()
    assert wait_until(lambda: not pa.controller.busy, 3000)
    pa.controller.select_manual({"run_id": "other", "title": "另一节", "work_dir": str(pa.settings.data_dir / "videos" / "other")})
    assert pa.controller.current_chat() == []
    pa.controller.select_manual({"run_id": "demo", "title": "Go 课", "work_dir": str(pa.settings.data_dir / "videos" / "demo")})
    assert len(pa.controller.current_chat()) == 2


def test_rest_state_after_inactivity(pa):
    pa.controller._last_activity = time.monotonic() - 1000
    pa.controller._maybe_rest()
    assert pa.controller.pet_state == "sleep"
    pa.controller.touch()
    assert pa.controller.pet_state == "idle"
    assert pet_controller.QUICK_PROMPTS["这段没懂"]


def test_tooltips_and_window_flags(pa):
    flags = pa.pet.windowFlags()
    assert bool(flags & Qt.FramelessWindowHint)
    assert bool(flags & Qt.WindowStaysOnTopHint)
    assert pa.pet.testAttribute(Qt.WA_TranslucentBackground)
    assert pa.card.testAttribute(Qt.WA_TranslucentBackground)
    assert pa.card.quick_btns[0].cursor().shape() == Qt.PointingHandCursor
    assert desktop_theme.brief("a" * 100, 10).endswith("…")
    assert pa.pet.toolTip() == ""
    assert pa.card.close_btn.text() == "×"
    assert "关闭" in pa.card.close_btn.toolTip()


def test_popup_close_button_and_outside_click(pa, monkeypatch):
    pa.show_card()
    QApplication.processEvents()
    assert pa.card.isVisible()
    monkeypatch.setattr(type(pa.card), "isActiveWindow", lambda self: False)
    monkeypatch.setattr(type(pa.pet), "isActiveWindow", lambda self: False)

    class OutsideCursor:
        @staticmethod
        def pos():
            return QPoint(-9999, -9999)

    monkeypatch.setattr("classmate.pet_app.QCursor", OutsideCursor)
    pa._on_card_focus_lost()
    QApplication.processEvents()
    assert not pa.card.isVisible(), "点击外部/切走窗口后应自动收起问答卡"

    pa.show_card()
    QApplication.processEvents()

    class InsideCursor:
        @staticmethod
        def pos():
            return pa.pet.frameGeometry().center()

    monkeypatch.setattr("classmate.pet_app.QCursor", InsideCursor)
    pa._on_card_focus_lost()
    QApplication.processEvents()
    assert pa.card.isVisible(), "鼠标落在小页上时应让小页点击自己切换，而不是先自动收起"

    pa.card.close_btn.click()
    QApplication.processEvents()
    assert not pa.card.isVisible(), "点 × 应关闭问答卡"


def test_hotkey_parser_module():
    from classmate import desktop_hotkey

    mods, vk = desktop_hotkey.parse_hotkey("ctrl+alt+c")
    assert mods == desktop_hotkey.MOD_CONTROL | desktop_hotkey.MOD_ALT
    assert vk == ord("C")
    for bad in ("", "c", "ctrl+", "ctrl+alt+spacebar"):
        with pytest.raises(ValueError):
            desktop_hotkey.parse_hotkey(bad)


# -- foundation: timers, focus, quiet, practice tab ----------------------


def test_hidden_pet_stops_timer_and_resumes_on_show(pa):
    QApplication.processEvents()
    assert pa.pet.isVisible() and pa.pet._timer.isActive()
    pa.pet.hide()
    QApplication.processEvents()
    assert not pa.pet._timer.isActive(), "hidden pet must stop its 20ms paint timer"
    pa.show_pet()
    QApplication.processEvents()
    assert pa.pet.isVisible() and pa.pet._timer.isActive()


def test_reduced_motion_stops_timer_and_resumes_when_disabled(pa):
    QApplication.processEvents()
    assert pa.pet.isVisible() and pa.pet._timer.isActive()
    assert pa.pet._timer.interval() == pet_tempo.IDLE_INTERVAL_MS
    pa.pet.set_reduced_motion(True)
    QApplication.processEvents()
    assert not pa.pet._timer.isActive(), "reduced-motion pet must not run a repaint timer"
    pa.pet.set_reduced_motion(False)
    QApplication.processEvents()
    assert pa.pet.isVisible() and pa.pet._timer.isActive()
    assert pa.pet._timer.interval() == pet_tempo.IDLE_INTERVAL_MS


def test_timer_switches_to_active_interval_during_action(pa):
    QApplication.processEvents()
    pa.pet.play_action("wave", announce=False)
    pa.pet._on_tick()
    assert pa.pet._timer.interval() == pet_tempo.ACTIVE_INTERVAL_MS
    pa.pet._active_key = None
    pa.pet._on_tick()
    assert pa.pet._timer.interval() == pet_tempo.IDLE_INTERVAL_MS
    pa.pet.set_state("sleep")
    pa.pet._on_tick()
    assert pa.pet._timer.interval() == pet_tempo.IDLE_INTERVAL_MS
    pa.pet.set_state("listen")
    pa.pet._on_tick()
    assert pa.pet._timer.interval() == pet_tempo.ACTIVE_INTERVAL_MS
    pa.pet.set_state("idle")


def test_conversation_history_is_capped():
    from classmate.pet_controller import MAX_HISTORY_MESSAGES

    settings = Settings(data_dir=Path("unused"))
    controller = pet_controller.PetController(settings, hotkey_spec="")
    for index in range(MAX_HISTORY_MESSAGES + 15):
        controller._append_chat("demo", {"role": "user", "content": f"m{index}"})
    history = controller.conversations["demo"]
    assert len(history) == MAX_HISTORY_MESSAGES
    assert history[0]["content"] == "m15"
    assert history[-1]["content"] == f"m{MAX_HISTORY_MESSAGES + 14}"


def test_focus_session_shows_chip_finishes_and_respects_quiet(pa):
    finished: list[str] = []
    pa.controller.focusFinished.connect(finished.append)
    assert not pa.controller.focus.active()
    pa._start_focus("focus")
    QApplication.processEvents()
    assert pa.controller.focus.active() and pa.controller.focus.kind == "focus"
    assert pa.pet.quiet is True
    assert pa.card.focus_chip.text().startswith("🍅 专注中")
    assert not pa.card.focus_chip.isHidden()
    payload = json.loads((pa.settings.data_dir / "desktop_state.json").read_text(encoding="utf-8"))
    assert payload["focus"]["active"] is True and payload["focus"]["kind"] == "focus"
    # While focusing, the pet stays awake instead of sleeping after idle time.
    pa.controller._last_activity = time.monotonic() - 1000
    pa.controller._maybe_rest()
    assert pa.controller.pet_state != "sleep"

    pa.controller.tick_focus(now=pa.controller.focus.ends_at + 0.2)
    QApplication.processEvents()
    assert finished == ["focus"]
    assert not pa.controller.focus.active()
    assert pa.pet.quiet is False, "finishing focus restores normal idle behaviour"
    assert not pa.card.focus_chip.isHidden()
    assert "今日专注 1 次 · 25 分钟" in pa.card.focus_chip.text()
    assert "专注完成" in pa.controller.status
    assert pa.controller.focus.rounds_completed == 1

    pa._start_focus("break")
    QApplication.processEvents()
    assert pa.controller.focus.kind == "break" and pa.pet.quiet is True
    pa._stop_focus()
    QApplication.processEvents()
    assert not pa.controller.focus.active() and pa.pet.quiet is False
    assert "计时结束" in pa.controller.status


def test_dnd_and_reduced_motion_persist_and_gate_proactive_behaviour(pa):
    pa.show_card()
    QApplication.processEvents()
    menu = pa._build_pet_menu()
    by_text = {action.text(): action for action in menu.actions() if not action.isSeparator()}
    for label in ("📝 做一题", "⏱️ 专注陪伴", "🤫 勿扰模式", "🌀 减少动态"):
        assert label in by_text
    dnd_action = by_text["🤫 勿扰模式"]
    reduced_action = by_text["🌀 减少动态"]
    assert dnd_action.isCheckable() and not dnd_action.isChecked()
    assert reduced_action.isCheckable() and not reduced_action.isChecked()

    pa.pet._director.defer(time.monotonic(), 0.0)
    dnd_action.trigger()
    QApplication.processEvents()
    assert pa.controller.dnd is True and pa.pet.quiet is True
    assert pa.pet._maybe_trigger_idle() is None
    pa.pet._director.defer(time.monotonic(), 0.0)
    assert pa.pet._maybe_trigger_idle() is None
    assert not pa.pet.bubble.isVisible()
    # DND suppresses proactive bubbles/tray pings, including hidden-card answers.
    pa.hide_card()
    pa.pet.bubble.hide_bubble()
    pa._on_answer_ready({"ok": True})
    assert not pa.pet.bubble.isVisible()
    saved = json.loads((pa.settings.data_dir / "pet_ui.json").read_text(encoding="utf-8"))
    assert saved["dnd"] is True
    # A focus timer finishing during DND stays silent (status only, no bubble/action).
    finished: list[str] = []
    pa.controller.focusFinished.connect(finished.append)
    pa.controller.start_focus("focus")
    QApplication.processEvents()
    pa.pet.bubble.hide_bubble()
    state_before = pa.controller.pet_state
    pa.controller.tick_focus(now=pa.controller.focus.ends_at + 0.1)
    QApplication.processEvents()
    assert finished == ["focus"]
    assert not pa.pet.bubble.isVisible()
    assert pa.controller.pet_state == state_before
    assert pa.pet.quiet is True

    reduced_action.trigger()
    QApplication.processEvents()
    assert pa.pet.reduced_motion is True
    assert pa.pet._maybe_trigger_idle() is None
    pa.pet.play_action("wave", announce=False)
    frame = pa.pet.sample(now=time.monotonic() + 0.2)[3]
    assert frame.rotation == 0 and frame.dy == 0 and frame.scale_x == 1.0 and frame.scale_y == 1.0
    assert frame.yaw == 0 and frame.pitch == 0
    saved = json.loads((pa.settings.data_dir / "pet_ui.json").read_text(encoding="utf-8"))
    assert saved["reduced_motion"] is True

    # Build a fresh menu from controller state so the toggles reflect reality.
    menu2 = pa._build_pet_menu()
    by_text2 = {action.text(): action for action in menu2.actions() if not action.isSeparator()}
    assert by_text2["🤫 勿扰模式"].isChecked()
    assert by_text2["🌀 减少动态"].isChecked()
    by_text2["🤫 勿扰模式"].trigger()
    by_text2["🌀 减少动态"].trigger()
    QApplication.processEvents()
    assert pa.controller.dnd is False and pa.pet.quiet is False
    assert pa.pet.reduced_motion is False
    saved = json.loads((pa.settings.data_dir / "pet_ui.json").read_text(encoding="utf-8"))
    assert saved["dnd"] is False and saved["reduced_motion"] is False


def test_ui_prefs_survive_restart(qapp, settings):
    first = PetApp(settings, hotkey_spec="", hidden=True)
    first._set_reduced_motion(True)
    first.controller.set_dnd(True)
    first.shutdown()
    qapp.processEvents()
    second = PetApp(settings, hotkey_spec="", hidden=True)
    try:
        assert second.pet.reduced_motion is True
        assert second.controller.dnd is True
        assert second.pet.quiet is True
    finally:
        second.shutdown()
        qapp.processEvents()


def test_card_practice_tab_loads_note_and_submits_real_helper(pa, monkeypatch):
    note = """# Go 结构体

## 练习

- 改这里：把输出改成 `ok`。

```go
package main

func main() {}
```
"""
    (pa.settings.data_dir / "videos" / "demo" / "note.md").write_text(note, encoding="utf-8")
    calls: list[dict] = []

    def fake_submit(settings, *, run_id, exercise, code, progress=None):
        calls.append({"settings": settings, "run_id": run_id, "exercise": exercise, "code": code})
        return {
            "ok": True,
            "verdict": "correct",
            "correct": True,
            "feedback": "改对了。",
            "stdout": "ok",
        }

    from classmate import pet_card, pet_practice_mixin

    review_calls: list[tuple] = []
    monkeypatch.setattr(pet_practice_mixin, "submit_exercise", fake_submit)
    monkeypatch.setattr(pet_practice_mixin, "record_review_pass", lambda *a, **k: review_calls.append((a, k)))
    results: list[dict] = []
    pa.card.practiceFinished.connect(results.append)

    pa.show_card()
    QApplication.processEvents()
    QTest.mouseClick(pa.card.practice_tab_btn, Qt.LeftButton)
    QApplication.processEvents()
    assert pa.card._tab_index == 1
    assert pa.card.stack.currentIndex() == 1
    assert pa.card.width() == 560 and pa.card.height() == 760
    assert pa.card.practice_count.text() == f"第 1 / {len(pa.card._practice_exercises)} 题"
    assert pa.card.practice_prev_btn.isEnabled() is False
    assert pa.card.practice_next_btn.isEnabled() is False
    assert pa.card.practice_submit_btn.isEnabled()
    assert "把输出改成" in pa.card.practice_statement.toPlainText()
    assert "func main" in pa.card.practice_code.toPlainText()
    assert pa.card.practice_result.isVisible()
    assert pa.card.practice_result.height() >= 28
    assert pa.card.practice_result.verticalScrollBar().maximum() == 0
    assert pa.card.practice_code.height() >= 120
    assert pa.card.status_label.geometry().bottom() <= pa.card.height()

    pa.card.practice_code.setPlainText("package main\n// edited")
    QTest.mouseClick(pa.card.practice_submit_btn, Qt.LeftButton)
    assert wait_until(lambda: not pa.card._practice_busy and "做对了" in pa.card.status_label.text(), 4000)
    assert calls and calls[0]["run_id"] == "demo"
    assert "// edited" in calls[0]["code"]
    assert "改对了" in pa.card.practice_result.toPlainText()
    assert results and results[0]["verdict"] == "correct"
    # The passing submit records review progress on a background thread; this
    # test stubs that hook so it never touches the real learner profile.
    assert wait_until(lambda: bool(review_calls), 1000)
    # Reset restores starter code; empty code is rejected without a request.
    pa.card._reset_practice_code()
    assert pa.card.practice_code.toPlainText().strip().startswith("package main")
    before = len(calls)
    pa.card.practice_code.setPlainText("   ")
    pa.card._submit_practice()
    assert "空" in pa.card.status_label.text() and len(calls) == before

    # Stale worker results (from an earlier run / submission) are ignored.
    saved_status = pa.card._status_text
    pa.card._on_practice_result(pa.card._practice_token + 50, {"ok": False, "error": "stale"})
    assert pa.card._status_text == saved_status


def test_card_practice_tab_empty_state_and_enter_shortcut(pa):
    pa.show_practice()
    QApplication.processEvents()
    assert pa.card.isVisible() and pa.card._tab_index == 1
    # The long question dropdown was removed; navigation uses a bounded count.
    assert not hasattr(pa.card, "practice_pick")
    # Fixture note has no exercise: controls disabled and clear copy shown.
    assert pa.card.practice_count.text() == ""
    assert not pa.card.practice_prev_btn.isEnabled()
    assert not pa.card.practice_next_btn.isEnabled()
    assert not pa.card.practice_submit_btn.isEnabled()
    assert not pa.card.practice_code.isEnabled()
    assert "还没有可提交的练习题" in pa.card.practice_statement.toPlainText()
    # Empty-state result stays a compact hint line, not a stretched blank block.
    assert pa.card.practice_result.height() >= 28
    assert pa.card.practice_result.verticalScrollBar().maximum() == 0
    pa.card.ask_tab_btn.click()
    QApplication.processEvents()
    assert pa.card._tab_index == 0
    assert pa.card.chat.isVisible() and pa.card.input.isVisible()
    assert not pa.card.practice_code.isVisible()
    pa.card.practice_tab_btn.click()
    QApplication.processEvents()
    assert pa.card._tab_index == 1 and pa.card.practice_code.isVisible()