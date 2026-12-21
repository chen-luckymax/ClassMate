"""Floating desktop pet window plus compatibility re-exports.

Painting is delegated to :mod:`pet_animations`, :mod:`pet_render` and
:mod:`pet_effects`; the ask card lives in :mod:`pet_card`.
"""

from __future__ import annotations

import random
import time
from dataclasses import replace

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QGuiApplication, QPainter
from PySide6.QtWidgets import QWidget

from .pet_animations import (
    ACTIONS,
    IDLE_ACTION_KEYS,
    MENU_GROUPS,
    PET_SIZES,
    POSES,
    POSE_FADE_SECONDS,
    SPRITE_FILES,
    can_crossfade_frames,
    choose_idle_action,
    compute_pose,
    get_action,
    is_reactive_state,
    pick_line,
    resolve_state_action,
)
from .pet_bubble import SpeechBubble
from .pet_card import AskCard, build_chat_html
from .pet_controller import PetController
from .pet_director import INITIAL_IDLE_DELAY, IdleDirector
from .pet_effects import draw_effects
from . import pet_motion
from .pet_physics import (
    ThrowBody,
    is_settled,
    launch as launch_throw,
    settle_immediately,
    step_throw,
)
from .pet_render import ASSET_DIR, SpriteBank, draw_character, load_sprite, shared_bank
from .pet_sound import cue_for_action, play_sound
from .pet_stage import stage_rect, window_size_for_sprite
from .pet_tempo import IDLE_INTERVAL_MS, should_run_timer, timer_interval_ms


def _audio_platform_ready() -> bool:
    """Offscreen test/headless sessions have no audio output to play into."""
    return QGuiApplication.platformName() != "offscreen"


__all__ = [
    "ASSET_DIR",
    "ACTIONS",
    "AskCard",
    "IDLE_ACTION_KEYS",
    "MENU_GROUPS",
    "PET_SIZES",
    "POSES",
    "PetWindow",
    "SPRITE_FILES",
    "build_chat_html",
    "load_sprite",
]


class PetWindow(QWidget):
    clicked = Signal()
    menuRequested = Signal(QPoint)
    moved = Signal(QPoint)
    hovered = Signal()
    actionStarted = Signal(str)

    def __init__(self, controller: PetController | None = None, *, size: int = 136) -> None:
        super().__init__()
        self.controller = controller
        self._bank: SpriteBank = shared_bank()
        initial_state = controller.pet_state if controller is not None else "idle"
        self._state = initial_state
        self._state_action = resolve_state_action(initial_state)
        self._reactive = is_reactive_state(initial_state)
        self._state_started = time.monotonic()
        self._size = int(size)
        self.bubble_enabled = True
        self.reduced_motion = False
        self.quiet = False
        self._hover = False
        self._pointer_x = 0.0
        self._pointer_y = 0.0
        self._sway_x = 0.0
        self._sway_y = 0.0
        self._gaze_x = 0.0
        self._gaze_y = 0.0
        self._drag_active = False
        self._press_global: QPoint | None = None
        self._grab_offset = QPoint()
        self._drag_started = 0.0
        self._drag_last_x = 0
        self._drag_last_y = 0
        self._drag_last_t = 0.0
        self._drag_last_dir = 0
        self._drag_vx = 0.0
        self._drag_vy = 0.0
        self._drag_flips = 0
        self._throw: ThrowBody | None = None
        self._throw_last_t = 0.0
        self._throw_bounces = 0
        self._active_key: str | None = None
        self._active_start = 0.0
        self._active_duration = 0.0
        self._shown_pose = ""
        self._fade_from = ""
        self._fade_start = 0.0
        self._rng = random.Random()
        self._director = IdleDirector(self._rng, now=time.monotonic())
        self.sound_enabled = True
        self._last_sound_at = -999.0
        self.setWindowTitle("课伴")
        # NoDropShadowWindowHint removes the faint DWM edge Windows otherwise
        # paints around a frameless translucent window.
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setMouseTracking(True)
        self.setCursor(Qt.OpenHandCursor)
        # No native QToolTip: its separate shadowed window popped over the
        # artwork whenever the pointer hovered the pet.
        window_px = window_size_for_sprite(self._size)
        self.setFixedSize(window_px, window_px)
        self.bubble = SpeechBubble(self)
        self._timer = QTimer(self)
        self._timer.setInterval(IDLE_INTERVAL_MS)
        self._timer.timeout.connect(self._on_tick)
        # Started/stopped by _sync_timer(): hidden or reduced-motion pets keep no
        # timer at all; normal idle runs slower than active interaction.
        if controller is not None:
            controller.stateChanged.connect(self.set_state)

    # -- state / actions ------------------------------------------------

    def set_state(self, state: str) -> None:
        text = str(state or "idle")
        self._state = text
        self._state_action = resolve_state_action(text)
        self._reactive = is_reactive_state(text)
        self._state_started = time.monotonic()
        self._active_key = None
        self.update()

    def _begin_action(self, key: str, now: float) -> None:
        spec = ACTIONS[key]
        self._active_key = key
        self._active_start = now
        self._active_duration = spec.duration

    def action_phase(self, now: float | None = None) -> str:
        """Start / loop / end phase of the active phased action (A4)."""
        if self._active_key is None:
            return pet_motion.PHASE_LOOP
        moment = time.monotonic() if now is None else float(now)
        t = max(0.0, moment - self._active_start)
        return pet_motion.phase_at(self._active_key, t, self._active_duration)

    def play_action(self, key: str, *, announce: bool = True, line: str | None = None) -> bool:
        if key not in ACTIONS or key in {"idle", "drag"}:
            return False
        spec = ACTIONS[key]
        now = time.monotonic()
        self._begin_action(key, now)
        self._director.note_action(key, now)
        cue = cue_for_action(key)
        if cue:
            self.play_cue(cue)
        if announce:
            text = line or pick_line(spec, self._rng) or spec.label
            self.say(text)
        self.actionStarted.emit(key)
        self.update()
        return True

    def play_random_action(self, *, announce: bool = True) -> str:
        exclude = self._active_key or self._director.last_action
        key = choose_idle_action(self._rng, exclude=exclude or None)
        self.play_action(key, announce=announce)
        return key

    def set_sound_enabled(self, enabled: bool) -> None:
        self.sound_enabled = bool(enabled)

    def play_cue(self, cue: str) -> bool:
        """Short optional cue; silent when muted, in quiet mode, or hidden."""
        if not cue or not self.sound_enabled or self.quiet or not self.isVisible():
            return False
        if not _audio_platform_ready():
            return False
        now = time.monotonic()
        if now - self._last_sound_at < 0.18:
            return False
        if not play_sound(cue, enabled=True):
            return False
        self._last_sound_at = now
        return True

    def set_bubble_enabled(self, enabled: bool) -> None:
        self.bubble_enabled = bool(enabled)
        if not self.bubble_enabled:
            self.bubble.hide_bubble()

    def set_reduced_motion(self, enabled: bool) -> None:
        """Freeze body motion but keep pose, state, bubbles and buttons working."""
        enabled = bool(enabled)
        if enabled == self.reduced_motion:
            return
        self.reduced_motion = enabled
        self._sway_x = 0.0
        self._sway_y = 0.0
        self._gaze_x = 0.0
        self._gaze_y = 0.0
        if enabled:
            self._active_key = None
            self._hover = False
            self._fade_from = ""
            self._shown_pose = ""
            if self._throw is not None:
                body = settle_immediately(self._throw, self._throw_bounds(), float(self.width()), float(self.height()))
                self.move(round(body.x), round(body.y))
                self._throw = None
                self._drag_vx = 0.0
                self._drag_vy = 0.0
                self.moved.emit(self.pos())
        else:
            self._director.defer(time.monotonic(), INITIAL_IDLE_DELAY)
        self._sync_timer(restart=not enabled)
        self.update()

    def _desired_interval(self) -> int:
        return timer_interval_ms(
            reduced_motion=self.reduced_motion,
            hover=self._hover,
            # Sleep is a resting loop: keep it on the slow idle cadence.
            reactive=self._reactive and self._state_action != "sleep",
            active_action=self._active_key is not None,
            dragging=self._drag_active,
            throwing=self._throw is not None,
        )

    def _sync_timer(self, *, restart: bool = False) -> None:
        if not should_run_timer(visible=self.isVisible(), reduced_motion=self.reduced_motion):
            self._timer.stop()
            return
        interval = self._desired_interval()
        if self._timer.interval() != interval:
            self._timer.setInterval(interval)
        if restart or not self._timer.isActive():
            self._timer.start()

    def set_quiet(self, enabled: bool) -> None:
        """Quiet mode stops proactive idle actions and hides the bubble."""
        enabled = bool(enabled)
        if enabled == self.quiet:
            return
        self.quiet = enabled
        if enabled:
            self._active_key = None
            self.bubble.hide_bubble()
        else:
            self._director.defer(time.monotonic(), INITIAL_IDLE_DELAY)
        self.update()

    def is_pinned(self) -> bool:
        return bool(self.windowFlags() & Qt.WindowStaysOnTopHint)

    def set_pinned(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if self.is_pinned() == enabled:
            return
        was_visible = self.isVisible()
        self.setWindowFlag(Qt.WindowStaysOnTopHint, enabled)
        if was_visible:
            self.show()
            if enabled:
                self.raise_()

    def say(self, text: str, duration_ms: int = 2200) -> None:
        if self.bubble_enabled and str(text or "").strip() and self.isVisible():
            self.bubble.show_for(text, self.bubble_anchor(), duration_ms)

    def _stage_rect(self) -> QRectF:
        left, top, width, height = stage_rect(float(self.width()), float(self.height()))
        return QRectF(left, top, width, height)

    def bubble_anchor(self) -> QRect:
        """Global rect of the visible character, not the transparent padding."""
        stage = self._stage_rect()
        # The artwork sits in the top ~2% of its 512 canvas; ignore that padding
        # so the bubble tail stays close to the head.
        top = stage.top() + stage.height() * 0.02
        left_global = self.mapToGlobal(QPoint(int(stage.left()), int(top))).x()
        top_global = self.mapToGlobal(QPoint(int(stage.left()), int(top))).y()
        return QRect(
            left_global,
            top_global,
            max(1, int(stage.width())),
            max(1, int(stage.bottom() - top)),
        )

    def active_action(self) -> str:
        if self._drag_active or self._throw is not None:
            return "drag"
        if self._active_key is not None:
            if time.monotonic() - self._active_start < self._active_duration:
                return self._active_key
            self._active_key = None
        return self._state_action

    def current_action(self) -> str:
        return self.active_action()

    def _on_tick(self) -> None:
        if not should_run_timer(visible=self.isVisible(), reduced_motion=self.reduced_motion):
            self._timer.stop()
            return
        interval = self._desired_interval()
        if self._timer.interval() != interval:
            self._timer.setInterval(interval)
        # critically-damped-ish easing toward the cursor for haptic hover tilt
        target_x = self._pointer_x if self._hover and not self._drag_active else 0.0
        target_y = self._pointer_y if self._hover and not self._drag_active else 0.0
        self._sway_x += (target_x - self._sway_x) * 0.24
        self._sway_y += (target_y - self._sway_y) * 0.24
        self._update_gaze()
        if self._throw is not None and not self._drag_active:
            now = time.monotonic()
            dt = max(0.0, now - self._throw_last_t)
            self._throw_last_t = now
            self._step_throw(dt)
        self._maybe_trigger_idle()
        self.update()

    def _update_gaze(self) -> None:
        """Aim the rig's eyes/head toward the desktop cursor with soft easing."""
        if self._drag_active or self._throw is not None or self.reduced_motion:
            tx, ty = 0.0, 0.0
        else:
            cursor = QCursor.pos()
            center = self.mapToGlobal(QPoint(self.width() // 2, self.height() // 2))
            span = max(150.0, float(self.width()) * 1.1)
            tx = max(-1.0, min(1.0, (cursor.x() - center.x()) / span))
            ty = max(-1.0, min(1.0, (cursor.y() - center.y()) / span))
        self._gaze_x += (tx - self._gaze_x) * 0.22
        self._gaze_y += (ty - self._gaze_y) * 0.22

    # -- throw physics --------------------------------------------------

    def _throw_bounds(self) -> tuple[float, float, float, float]:
        probe = self.pos() + QPoint(self.width() // 2, self.height() // 2)
        screen = QGuiApplication.screenAt(probe) or QGuiApplication.primaryScreen()
        if screen is None:
            return (0.0, 0.0, float(max(self.width(), 1920)), float(max(self.height(), 1080)))
        area = screen.availableGeometry()
        return (
            float(area.x()),
            float(area.y()),
            float(area.x() + area.width()),
            float(area.y() + area.height()),
        )

    def start_throw(self, vx: float, vy: float) -> bool:
        """Fling the pet from its current position with release velocity."""
        body = launch_throw(self.x(), self.y(), vx, vy)
        if body is None:
            return False
        self._throw = body
        self._throw_last_t = time.monotonic()
        self._throw_bounces = 0
        self._active_key = None
        self._drag_vx = body.vx
        self._drag_vy = body.vy
        self.bubble.hide_bubble()
        self.update()
        return True

    def _step_throw(self, dt: float) -> None:
        if self._throw is None:
            return
        body = step_throw(
            self._throw,
            dt,
            self._throw_bounds(),
            float(self.width()),
            float(self.height()),
        )
        self._throw = body
        self._drag_vx = body.vx
        self._drag_vy = body.vy
        self.move(round(body.x), round(body.y))
        if is_settled(body):
            self._throw_bounces = body.bounces
            self._finish_throw()

    def _finish_throw(self) -> None:
        bounces = self._throw_bounces
        self._throw = None
        self._drag_vx = 0.0
        self._drag_vy = 0.0
        self.moved.emit(self.pos())
        self.play_action("bounce", announce=False)
        if bounces >= 1 and not self.quiet:
            self.say("嘿咻——安全落地！")

    def throw_active(self) -> bool:
        return self._throw is not None

    def _maybe_trigger_idle(self, now: float | None = None) -> str | None:
        moment = time.monotonic() if now is None else float(now)
        if self._active_key is not None and moment - self._active_start >= self._active_duration:
            self._active_key = None
        key = self._director.take(
            moment,
            blocked=self.quiet or self.reduced_motion,
            busy=self._drag_active or self._throw is not None or self._active_key is not None,
            interactive=self._state_action != "idle",
            reactive=self._reactive,
        )
        if key is None:
            return None
        self._begin_action(key, moment)
        if self._rng.random() < 0.65:
            line = pick_line(ACTIONS[key], self._rng)
            if line:
                self.say(line)
        self.actionStarted.emit(key)
        self.update()
        return key

    def set_size(self, px: int) -> None:
        center = self.geometry().center()
        self._size = int(px)
        window_px = window_size_for_sprite(self._size)
        self.setFixedSize(window_px, window_px)
        self.move(center.x() - window_px // 2, center.y() - window_px // 2)
        if self.bubble.isVisible():
            self.bubble.reposition(self.bubble_anchor())
        self.update()
        self.moved.emit(self.pos())

    def sprite_size(self) -> int:
        return self._size

    # -- sampling / painting -------------------------------------------

    def sample(self, now: float | None = None):
        moment = time.monotonic() if now is None else float(now)
        if self._drag_active or self._throw is not None:
            if self._throw is not None:
                t = self._throw.elapsed
            else:
                t = max(0.0, moment - self._drag_started)
            frame = compute_pose("drag", t, dragging=True, drag_vx=self._drag_vx)
            return "drag", t, 1.0, frame
        if self._active_key is not None and moment - self._active_start < self._active_duration:
            spec = get_action(self._active_key)
            t = max(0.0, moment - self._active_start)
            frame = compute_pose(spec.key, t, loop=False)
            key = spec.key
            duration = spec.duration
        else:
            if self._active_key is not None:
                self._active_key = None
            key = self._state_action
            spec = get_action(key)
            t = max(0.0, moment - self._state_started)
            loop = self._reactive or spec.loop
            frame = compute_pose(key, t, loop=loop)
            duration = spec.duration
        if self.reduced_motion:
            static_pose = frame.pose if frame.pose in SPRITE_FILES else get_action(key).pose
            frame = replace(
                frame,
                pose=static_pose,
                scale_x=1.0,
                scale_y=1.0,
                rotation=0.0,
                dx=0.0,
                dy=0.0,
                mirror=False,
                shadow=1.0,
                yaw=0.0,
                pitch=0.0,
                glow=0.35,
                prev_pose="",
                blend=1.0,
                wind=0.0,
                phase=0.0,
                look_x=0.0,
                look_y=0.0,
            )
            self._shown_pose = static_pose
            self._fade_from = ""
        else:
            frame = replace(
                frame,
                look_x=self._gaze_x if not self._drag_active else 0.0,
                look_y=self._gaze_y if not self._drag_active else 0.0,
            )
        if self.reduced_motion:
            pass
        elif self._hover and not self._drag_active:
            frame = replace(
                frame,
                scale_x=frame.scale_x * 1.035,
                scale_y=frame.scale_y * 1.035,
                rotation=frame.rotation + self._sway_x * 2.5,
                dy=frame.dy - 0.012,
                yaw=frame.yaw + self._sway_x * 8.5,
                pitch=frame.pitch - self._sway_y * 5.5,
                glow=min(1.0, frame.glow + 0.16),
            )
        if not self.reduced_motion:
            frame = self._apply_pose_fade(frame, moment)
        return key, t, duration, frame

    def _apply_pose_fade(self, frame, moment: float):
        """Short cross-fade whenever the artwork pose changes (<=100 ms)."""
        if frame.pose != self._shown_pose:
            if self._shown_pose:
                self._fade_from = self._shown_pose
                self._fade_start = moment
            self._shown_pose = frame.pose
        if self._fade_from and self._fade_from != frame.pose:
            # Same-family artist beat frames (blink / wave / eat / sleep / jump)
            # share a silhouette, so a short additive cross-fade reads as motion.
            # Unrelated action-to-action cuts still switch cleanly without ghosting.
            if can_crossfade_frames(self._fade_from, frame.pose):
                dt = max(0.0, moment - self._fade_start)
                if dt < POSE_FADE_SECONDS:
                    alpha = pet_motion.envelope(pet_motion.PHASE_START, dt, POSE_FADE_SECONDS)
                    return replace(frame, prev_pose=self._fade_from, blend=alpha)
            self._fade_from = ""
        return frame

    def current_frame(self, now: float | None = None):
        return self.sample(now)[3]

    def set_bank(self, bank: SpriteBank) -> None:
        self._bank = bank
        self.update()

    def paintEvent(self, _event) -> None:
        key, t, duration, frame = self.sample()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        stage = self._stage_rect()
        painter.save()
        painter.translate(stage.left(), stage.top())
        w = float(stage.width())
        h = float(stage.height())
        draw_character(painter, w, h, frame, self._bank)
        # Kicked shuttlecock / tossed ball are now animated inside the clip
        # itself; suppress the legacy vector props so they never double up.
        spec = get_action(key)
        legacy_prop = spec.effect in {"shuttle", "ball"}
        if not (legacy_prop and self._bank.rig is not None and self._bank.rig.has_clip(key)):
            draw_effects(painter, w, h, key, t, duration)
        painter.restore()
        painter.end()

    # -- interaction ----------------------------------------------------

    def enterEvent(self, event) -> None:
        self._hover = True
        self.hovered.emit()
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover = False
        self._pointer_x = 0.0
        self._pointer_y = 0.0
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            if self._throw is not None:
                body = settle_immediately(self._throw, self._throw_bounds(), float(self.width()), float(self.height()))
                self._throw = None
                self.move(round(body.x), round(body.y))
                self._drag_vx = 0.0
                self._drag_vy = 0.0
                self.moved.emit(self.pos())
            self._press_global = event.globalPosition().toPoint()
            self._grab_offset = event.position().toPoint()
            self._drag_active = False
            self._drag_vx = 0.0
            self._drag_vy = 0.0
            self._drag_flips = 0
            self._drag_last_dir = 0
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._press_global is not None and event.buttons() & Qt.LeftButton:
            pass
        elif self._hover:
            w = max(1.0, float(self.width()))
            h = max(1.0, float(self.height()))
            self._pointer_x = max(-1.0, min(1.0, (event.position().x() / w - 0.5) * 2.0))
            self._pointer_y = max(-1.0, min(1.0, (event.position().y() / h - 0.5) * 2.0))
        if self._press_global is not None and event.buttons() & Qt.LeftButton:
            global_pos = event.globalPosition().toPoint()
            if not self._drag_active and (global_pos - self._press_global).manhattanLength() >= 6:
                self._drag_active = True
                self._drag_started = time.monotonic()
                self._drag_last_t = self._drag_started
                self._drag_last_x = global_pos.x()
                self._drag_last_y = global_pos.y()
                self._drag_last_dir = 0
                self._drag_vx = 0.0
                self._drag_vy = 0.0
                self._drag_flips = 0
                self.bubble.hide_bubble()
            if self._drag_active:
                now = time.monotonic()
                step_x = global_pos.x() - self._drag_last_x
                step_y = global_pos.y() - self._drag_last_y
                dt = now - self._drag_last_t
                # Count raw direction reversals, not smoothed velocity: fast shakes
                # (and synthetic tests under load) can batch or skip frames and
                # smoothed velocity would otherwise miss the flips.
                if abs(step_x) >= 6.0:
                    direction = 1 if step_x > 0 else -1
                    if self._drag_last_dir and direction * self._drag_last_dir < 0:
                        self._drag_flips += 1
                    self._drag_last_dir = direction
                if (abs(step_x) >= 6.0 or abs(step_y) >= 6.0) and dt >= 0.001:
                    vx = max(-2400.0, min(2400.0, step_x / dt))
                    vy = max(-2400.0, min(2400.0, step_y / dt))
                    self._drag_vx = 0.55 * self._drag_vx + 0.45 * vx
                    self._drag_vy = 0.55 * self._drag_vy + 0.45 * vy
                    self._drag_last_t = now
                    self._drag_last_x = global_pos.x()
                    self._drag_last_y = global_pos.y()
                target = global_pos - self._grab_offset
                self.move(self._clamp_to_screen(target))
                self.moved.emit(self.pos())
                self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._press_global is not None:
            was_drag = self._drag_active
            flips = self._drag_flips
            release_vx = self._drag_vx
            release_vy = self._drag_vy
            if time.monotonic() - self._drag_last_t > 0.12:
                release_vx = 0.0
                release_vy = 0.0
            self._press_global = None
            self._drag_active = False
            self.setCursor(Qt.OpenHandCursor)
            if was_drag:
                self._director.defer(time.monotonic(), INITIAL_IDLE_DELAY)
                if flips >= 3:
                    self._drag_vx = 0.0
                    self._drag_vy = 0.0
                    self.moved.emit(self.pos())
                    self.play_action("pout", announce=True, line="别摇啦，晕乎乎…")
                elif self.start_throw(release_vx, release_vy):
                    pass  # physics ticks will emit ``moved`` once it lands
                else:
                    self._drag_vx = 0.0
                    self._drag_vy = 0.0
                    self.moved.emit(self.pos())
            else:
                self._drag_vx = 0.0
                self._drag_vy = 0.0
                self.play_action("bounce", announce=False)
                self.clicked.emit()
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event) -> None:
        event.accept()
        self.menuRequested.emit(event.globalPos())

    def _clamp_to_screen(self, pos: QPoint) -> QPoint:
        probe = pos + QPoint(self.width() // 2, self.height() // 2)
        screen = QGuiApplication.screenAt(probe) or QGuiApplication.primaryScreen()
        if screen is None:
            return pos
        area = screen.availableGeometry()
        x = min(max(pos.x(), area.left()), max(area.left(), area.right() - self.width() + 1))
        y = min(max(pos.y(), area.top()), max(area.top(), area.bottom() - self.height() + 1))
        return QPoint(x, y)

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        if self.bubble.isVisible():
            self.bubble.reposition(self.bubble_anchor())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.bubble.isVisible():
            self.bubble.reposition(self.bubble_anchor())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if should_run_timer(visible=self.isVisible(), reduced_motion=self.reduced_motion):
            self._director.defer(time.monotonic(), INITIAL_IDLE_DELAY)
        self._sync_timer(restart=True)
        self.update()

    def hideEvent(self, event) -> None:
        self._timer.stop()
        self.bubble.hide_bubble()
        super().hideEvent(event)