"""Entry point and window orchestration for the PySide6 desktop pet."""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QInputDialog, QMenu, QSystemTrayIcon

from . import desktop_theme
from .config import Settings
from .desktop_hotkey import HotkeyListener
from .desktop_runs import capture_foreground, desktop_command_path, read_desktop_state
from .pet_card import CARD_SIZES, clamp_card_position
from .pet_animations import ACTIONS, MENU_GROUPS
from .pet_controller import PetController
from .pet_journal import record_focus_event, summarize_focus, summary_line
from .pet_prefs import load_pet_ui, pet_ui_path, save_pet_ui
from .pet_review import load_review_queue, load_review_state, mark_reminder, pick_daily_reminder
from .pet_render import configure_shared_bank, shared_bank
from .pet_skins import default_skin_id, discover_skins_with_issues
from .pet_window import ASSET_DIR, PET_SIZES, AskCard, PetWindow
from .practice_text import result_view
from .utils import read_json

# One-click care shortcuts: (action key, menu label, spoken line).
QUICK_INTERACTS: tuple[tuple[str, str, str], ...] = (
    ("shy", "🌸 摸摸头", "嘿嘿，摸摸头最开心啦～"),
    ("eat", "🍚 喂饭", "啊——张嘴，今日份白米饭来啦！"),
    ("icecream", "🍦 吃冰激凌", "冰激凌时间！草莓和香草我都要～"),
    ("sleep", "😴 哄睡", "好啦，我去梦里充电，有事叫我～"),
)

# Focus durations offered by the desktop menus; the controller accepts the same
# 1–180 minute range for custom entries and spoken/chat actions.
FOCUS_PRESET_MINUTES: tuple[int, ...] = (15, 25, 45, 60)


def make_tray_icon() -> QIcon:
    """Circular portrait of 小页 (with a drawn fallback if art is missing)."""
    image = QImage(64, 64, QImage.Format_ARGB32)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
    pix = shared_bank().pixmap("happy")
    if not pix.isNull():
        circle = QPainterPath()
        circle.addEllipse(QRectF(2.5, 2.5, 59.0, 59.0))
        painter.save()
        painter.setClipPath(circle)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#FFF3E4"))
        painter.drawRect(0, 0, 64, 64)
        source = QRectF(pix.width() * 0.20, 0.0, pix.width() * 0.60, pix.height() * 0.62)
        painter.drawPixmap(QRectF(0, 0, 64, 64), pix, source)
        painter.restore()
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor("#CE5B35"), 2.6))
        painter.drawEllipse(2.5, 2.5, 59.0, 59.0)
        painter.end()
        return QIcon(QPixmap.fromImage(image))
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor("#CE5B35"))
    painter.drawEllipse(3, 3, 58, 58)
    painter.setBrush(QColor("#FFF7EC"))
    painter.drawEllipse(12, 12, 40, 40)
    painter.setBrush(QColor("#2E8B84"))
    painter.drawRoundedRect(28, 16, 10, 30, 4, 4)
    painter.setBrush(QColor("#E8A834"))
    painter.drawEllipse(18, 25, 7, 7)
    painter.end()
    return QIcon(QPixmap.fromImage(image))


class PetApp:
    def __init__(self, settings: Settings, *, hotkey_spec: str = "ctrl+alt+c", hidden: bool = False) -> None:
        self.settings = settings
        self._started_at = time.time()
        self.app = QApplication.instance() or QApplication(["classmate-pet"])
        self.app.setQuitOnLastWindowClosed(False)
        self.ui_path = pet_ui_path(settings)
        self.ui_state = load_pet_ui(settings)
        self._skin_info, self._skin_fallback, self._skin_reason = configure_shared_bank(
            ASSET_DIR, str(self.ui_state.get("skin") or default_skin_id(ASSET_DIR))
        )
        self._card_anchor: QPoint | None = self._saved_card_anchor()
        self._card_anchor_manual = self._card_anchor is not None
        self.controller = PetController(settings, hotkey_spec=hotkey_spec)
        self.pet = PetWindow(self.controller, size=self._saved_size())
        self.card = AskCard(self.controller)
        self._card_wide = bool(self.ui_state.get("card_wide", False))
        saved_dock = self.ui_state.get("card_dock")
        self._card_dock = saved_dock if saved_dock in ("left", "right") else None
        self.tray: QSystemTrayIcon | None = None
        self.tray_menu: QMenu | None = None
        self.hotkey: HotkeyListener | None = None
        self._hotkey_pending = False
        self._hotkey_reported = False
        self._ticks = 0
        self._last_cmd_key: tuple[Any, str] | None = None
        self._closed = False
        self._tray_dnd_action = None
        self._tray_sound_action = None
        self._tray_auto_focus_action = None
        self._focus_started_mono = 0.0
        self._focus_planned = 0
        self._focus_kind = ""
        self._screen_overlay = None
        self._status_before_pick = ""
        self._card_before_pick = False
        self._card_dismiss_timer = QTimer(self.app)
        self._card_dismiss_timer.setInterval(250)
        self._card_dismiss_timer.timeout.connect(self._dismiss_if_foreground_left)
        self.controller.geometry_provider = self._pet_geometry
        self.controller.card_geometry_provider = self._card_geometry
        self.controller.own_hwnds.update(
            {int(self.pet.winId()), int(self.card.winId()), int(self.pet.bubble.winId())}
        )
        self._connect()
        self.card.set_wide(self._card_wide, emit=False)
        self.card.set_dock(self._card_dock, emit=False)
        self.pet.set_bubble_enabled(self._saved_flag("bubble", True))
        self.pet.set_pinned(self._saved_flag("pinned", True))
        self.pet.set_reduced_motion(self._saved_flag("reduced_motion", False))
        self.pet.set_sound_enabled(self._saved_flag("sound", True))
        self._place_pet(self._saved_position())
        if self._saved_flag("dnd", False):
            self.controller.set_dnd(True)
        self._sync_quiet()
        self._build_tray()
        self._start_hotkey(hotkey_spec)
        self._pulse_timer = QTimer(self.app)
        self._pulse_timer.setInterval(120)
        self._pulse_timer.timeout.connect(self._pulse)
        self._pulse_timer.start()
        self.controller.refresh()
        self.controller.prewarm_voice()
        self.pet.show()
        self._restore_focus_summary()
        if not hidden and bool(read_desktop_state(settings).get("panel_open")):
            self.show_card()
        QTimer.singleShot(350, self._report_hotkey_error)
        QTimer.singleShot(900, self._maybe_review_reminder)

    # -- placement / persistence ---------------------------------------

    def _saved_size(self) -> int:
        allowed = {px for _, px in PET_SIZES}
        try:
            size = int(self.ui_state.get("size") or 136)
        except (TypeError, ValueError):
            size = 136
        return size if size in allowed else 136

    def _saved_flag(self, name: str, default: bool) -> bool:
        value = self.ui_state.get(name, default)
        return bool(value) if isinstance(value, bool) else default

    def _saved_position(self) -> QPoint | None:
        pos = self.ui_state.get("pos") or {}
        if isinstance(pos, dict) and pos.get("x") is not None and pos.get("y") is not None:
            try:
                return QPoint(int(pos["x"]), int(pos["y"]))
            except (TypeError, ValueError):
                pass
        state = read_desktop_state(self.settings)
        orb_pos = state.get("orb_pos") or {}
        if isinstance(orb_pos, dict) and orb_pos.get("x") is not None and orb_pos.get("y") is not None:
            try:
                return QPoint(int(orb_pos["x"]), int(orb_pos["y"]))
            except (TypeError, ValueError):
                pass
        return None

    def _place_pet(self, pos: QPoint | None) -> None:
        if pos is None:
            screen = QGuiApplication.primaryScreen()
            if screen is not None:
                area = screen.availableGeometry()
                pos = QPoint(area.right() - self.pet.width() - 24, area.bottom() - self.pet.height() - 24)
            else:
                pos = QPoint(60, 60)
        self.pet.move(self._clamp_pos(pos, self.pet.width(), self.pet.height()))

    def _clamp_pos(self, pos: QPoint, width: int, height: int) -> QPoint:
        probe = pos + QPoint(width // 2, height // 2)
        screen = QGuiApplication.screenAt(probe) or QGuiApplication.primaryScreen()
        if screen is None:
            return pos
        area = screen.availableGeometry()
        x = min(max(pos.x(), area.left()), max(area.left(), area.right() - width + 1))
        y = min(max(pos.y(), area.top()), max(area.top(), area.bottom() - height + 1))
        return QPoint(x, y)

    def _saved_card_anchor(self) -> QPoint | None:
        """Persisted card anchor (only stored after the user dragged the card)."""
        pos = self.ui_state.get("card_pos") or {}
        if isinstance(pos, dict) and pos.get("x") is not None and pos.get("y") is not None:
            try:
                return QPoint(int(pos["x"]), int(pos["y"]))
            except (TypeError, ValueError):
                pass
        return None

    def _default_card_anchor(self) -> QPoint | None:
        """Placement next to the pet: left of it, flipping right when no room."""
        pet_geo = self.pet.frameGeometry()
        screen = QGuiApplication.screenAt(pet_geo.center()) or QGuiApplication.primaryScreen()
        if screen is None:
            return None
        area = screen.availableGeometry()
        cw, _ch = self.card.width(), self.card.height()
        gap = 10
        x = pet_geo.left() - cw - gap
        if x < area.left() + 6:
            x = pet_geo.right() + gap
        y = pet_geo.center().y() - self.card.height() // 2
        # The default anchor must be a position the card can actually sit at
        # for its current size; otherwise the displayed (clamped) position and
        # the anchor diverge and tab switches look like drift.
        return clamp_card_position(QPoint(int(x), int(y)), self.card.width(), self.card.height(), area)

    def _anchor_avoids_pet(self, anchor: QPoint) -> QPoint:
        """Move a persisted anchor that would bury the pet's centre point.

        A saved ``card_pos`` can end up on top of the pet after the pet is moved,
        leaving no way to click the orb. Evaluate the anchor with the compact ask
        footprint (the anchor-space size); lightly overlapping a card edge stays
        untouched, and docked/wide edge placement is explicit and left alone.
        """
        if self.card.dock_side() is not None:
            return anchor
        pet = self.pet.frameGeometry()
        width, height = CARD_SIZES["ask"]
        center = pet.center()
        if not (anchor.x() <= center.x() < anchor.x() + width and anchor.y() <= center.y() < anchor.y() + height):
            return anchor
        pet_center_rect = QRectF(anchor.x(), anchor.y(), width, height)
        if not pet_center_rect.intersects(QRectF(pet)):
            return anchor
        screen = QGuiApplication.screenAt(pet.center()) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry() if screen is not None else None
        gap = 10
        candidates = [
            QPoint(pet.left() - width - gap, anchor.y()),
            QPoint(pet.right() + gap, anchor.y()),
            QPoint(anchor.x(), pet.top() - height - gap),
            QPoint(anchor.x(), pet.bottom() + gap),
        ]
        for cand in candidates:
            if area is not None:
                cand = clamp_card_position(cand, width, height, area)
            if not (cand.x() <= center.x() < cand.x() + width and cand.y() <= center.y() < cand.y() + height):
                return cand
        fallback = self._default_card_anchor()
        return fallback if fallback is not None else anchor

    def _place_card(self) -> None:
        """Apply the card anchor (defaulting to next to the pet on first show)."""
        if self._card_anchor is None:
            anchor = self._default_card_anchor()
            if anchor is None:
                return
            self._card_anchor = anchor
        self._card_anchor = self._anchor_avoids_pet(self._card_anchor)
        self.card.set_anchor(self._card_anchor, manual=self._card_anchor_manual)

    def _follow_pet_card(self) -> None:
        """Auto-placed cards follow the pet; user-dragged cards keep their anchor."""
        if not self.card.isVisible() or self._card_anchor_manual:
            return
        anchor = self._default_card_anchor()
        if anchor is None:
            return
        self._card_anchor = anchor
        if self.card.dock_side() is not None:
            self.card.set_dock(None, emit=False)
        self.card.set_anchor(anchor, manual=False)

    def _on_pet_moved(self, _pos: QPoint) -> None:
        self._follow_pet_card()
        self._save_ui_state()

    def _on_card_anchor_changed(self, pos: QPoint) -> None:
        """The user dragged the card header: remember and persist the new anchor."""
        self._card_anchor = QPoint(pos)
        self._card_anchor_manual = True
        self._save_ui_state()

    def _on_card_placement_changed(self) -> None:
        """Wide mode / dock edge changed: mirror the card state and persist it."""
        self._card_wide = self.card.is_wide()
        self._card_dock = self.card.dock_side()
        self._save_ui_state()

    def _save_ui_state(self) -> None:
        payload = {
            "size": self.pet.sprite_size(),
            "pos": {"x": self.pet.x(), "y": self.pet.y()},
            "bubble": bool(self.pet.bubble_enabled),
            "pinned": bool(self.pet.is_pinned()),
            "reduced_motion": bool(self.pet.reduced_motion),
            "sound": bool(self.pet.sound_enabled),
            "dnd": bool(self.controller.dnd),
            "card_wide": bool(self._card_wide),
        }
        if self._card_dock in ("left", "right"):
            payload["card_dock"] = self._card_dock
        if self._card_anchor_manual and self._card_anchor is not None:
            payload["card_pos"] = {"x": int(self._card_anchor.x()), "y": int(self._card_anchor.y())}
        merged = load_pet_ui(self.settings)
        merged.update(payload)
        if not self._card_dock:
            merged.pop("card_dock", None)
        self.ui_state = merged
        try:
            save_pet_ui(self.settings, merged)
        except Exception:
            pass

    def _pet_geometry(self) -> dict[str, int]:
        geo = self.pet.frameGeometry()
        return {"x": geo.x(), "y": geo.y(), "w": geo.width(), "h": geo.height()}

    def _card_geometry(self) -> dict[str, int]:
        if not self.card.isVisible():
            return {}
        geo = self.card.frameGeometry()
        return {"x": geo.x(), "y": geo.y(), "w": geo.width(), "h": geo.height()}

    # -- wiring ---------------------------------------------------------

    def _connect(self) -> None:
        self.pet.clicked.connect(self.toggle_card)
        self.pet.menuRequested.connect(self._show_pet_menu)
        self.pet.moved.connect(self._on_pet_moved)
        self.pet.hovered.connect(self.controller.touch)
        self.card.sendRequested.connect(self.controller.ask)
        self.card.quickRequested.connect(self.controller.ask)
        self.card.voiceToggled.connect(self.controller.toggle_voice)
        self.card.pointRequested.connect(lambda: self._start_screen_pick(mode="region"))
        self.card.focusTextEdited.connect(self.controller.update_pending_focus_text)
        self.card.focusRetryRequested.connect(
            lambda: self._start_screen_pick(
                mode=(
                    "text"
                    if str((self.controller.pending_focus or {}).get("source_kind") or "")
                    in {"text", "area_text"}
                    else "region"
                )
            )
        )
        self.card.openSiteRequested.connect(self.controller.open_site)
        # New card signals may land with the desktop UI worker; wire defensively
        # so a card that still lacks them does not raise at startup.
        self._wire_optional(self.card, "autoFocusRequested", self.controller.auto_focus_current)
        self._wire_optional(self.card, "areaFocusRequested", lambda: self._start_screen_pick(mode="text"))
        self._wire_optional(self.card, "focusCancelRequested", self._cancel_screen_pick)
        self.card.hideRequested.connect(self.hide_card)
        self.card.focusLost.connect(self._on_card_focus_lost)
        self.card.runMenuRequested.connect(self._show_switch_menu)
        self.card.timestampClicked.connect(self.controller.open_site)
        self.card.practiceFinished.connect(self._on_practice_finished)
        self.card.quizFinished.connect(self._on_quiz_finished)
        self.card.feedbackRequested.connect(self.controller.record_feedback)
        self.card.strategyRequested.connect(self.controller.ask_strategy)
        self.card.levelActionRequested.connect(self.controller.focus_action)
        self.card.actionConfirmRequested.connect(self.controller.confirm_action)
        self.card.actionCancelRequested.connect(self.controller.cancel_action)
        self.card.videoFocusRequested.connect(self.controller.start_video_focus)
        self.card.anchorChanged.connect(self._on_card_anchor_changed)
        self.card.placementChanged.connect(self._on_card_placement_changed)
        self.controller.answerReady.connect(self._on_answer_ready)
        self.controller.focusChanged.connect(self._sync_quiet)
        self.controller.dndChanged.connect(self._on_dnd_changed)
        self.controller.focusFinished.connect(self._on_focus_finished)
        self.controller.voiceWarmupChanged.connect(self.card.apply_voice_state)

    def _build_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(make_tray_icon(), self.app)
        tray.setToolTip("课伴 · 小页｜点我问课伴，右键选动作")
        menu = QMenu()
        menu.setStyleSheet(self._menu_style())
        ask_action = menu.addAction("💬 问小页")
        ask_action.triggered.connect(self.show_card)
        practice_action = menu.addAction("📝 做一题")
        practice_action.triggered.connect(self.show_practice)
        quiz_action = menu.addAction("🧠 小测一题")
        quiz_action.triggered.connect(self.show_quiz)
        interact_menu = menu.addMenu("💗 互动小页")
        self._populate_interact_menu(interact_menu)
        tray_focus_menu = menu.addMenu("⏱️ 专注陪伴")
        self._populate_focus_menu(tray_focus_menu)
        random_action = menu.addAction("🎲 随机动作")
        random_action.triggered.connect(lambda _checked=False: self.pet.play_random_action())
        actions_menu = menu.addMenu("✨ 动作")
        self._populate_action_menu(actions_menu)
        self._tray_dnd_action = menu.addAction("🤫 勿扰模式")
        self._tray_dnd_action.setCheckable(True)
        self._tray_dnd_action.setChecked(bool(self.controller.dnd))
        self._tray_dnd_action.triggered.connect(self.controller.set_dnd)
        self._tray_auto_focus_action = menu.addAction("👁 自动跟随专注")
        self._tray_auto_focus_action.setCheckable(True)
        self._tray_auto_focus_action.setChecked(bool(self.controller.auto_focus_enabled()))
        self._tray_auto_focus_action.triggered.connect(self._toggle_auto_focus)
        self._tray_sound_action = menu.addAction("🔔 短音效")
        self._tray_sound_action.setCheckable(True)
        self._tray_sound_action.setChecked(bool(self.pet.sound_enabled))
        self._tray_sound_action.triggered.connect(self._set_sound_enabled)
        show_action = menu.addAction("👀 显示小页")
        show_action.triggered.connect(self.show_pet)
        site_action = menu.addAction("🌐 打开网页")
        site_action.triggered.connect(self.controller.open_site)
        menu.addSeparator()
        quit_action = menu.addAction("👋 退出课伴")
        quit_action.triggered.connect(self.quit)
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self.tray = tray
        self.tray_menu = menu

    def _start_hotkey(self, spec: str) -> None:
        if not spec:
            return
        try:
            listener = HotkeyListener(self._mark_hotkey, spec=spec)
            listener.start()
            self.hotkey = listener
        except Exception as exc:
            self.controller.hotkey_error = f"{type(exc).__name__}: {exc}"
            self.controller._set_status(f"全局热键没注册上：{self.controller.hotkey_error}")

    def _mark_hotkey(self) -> None:
        self._hotkey_pending = True

    def _report_hotkey_error(self) -> None:
        if self._hotkey_reported or self.hotkey is None or not self.hotkey.error:
            return
        self._hotkey_reported = True
        self.controller.hotkey_error = self.hotkey.error
        self.controller._set_status(f"全局热键没注册上：{self.hotkey.error}")

    # -- show / hide ----------------------------------------------------

    def hide_pet(self) -> None:
        self.pet.hide()
        self.hide_card()

    def show_pet(self) -> None:
        self.pet.show()
        self.pet.raise_()

    def show_card(self) -> None:
        self.show_pet()
        self.controller.touch()
        self._place_card()
        self.card.show()
        self.card.raise_()
        self.card.activateWindow()
        self._card_dismiss_timer.start()
        # When show_card follows a closed full-screen picker on Windows,
        # activateWindow() can be ignored in the same event tick; retry once
        # the event loop settles so outside clicks reach the new window.
        QTimer.singleShot(0, self._reactivate_card_if_visible)
        self.controller.set_ask_open(True)

    def _reactivate_card_if_visible(self) -> None:
        if self._closed or not self.card.isVisible() or self._screen_overlay is not None:
            return
        self.card.raise_()
        self.card.activateWindow()

    def show_practice(self) -> None:
        """Open the ask card directly on the practice tab."""
        self.show_card()
        self.card.switch_tab("practice")

    def show_quiz(self) -> None:
        """Open the ask card directly on the grounded quiz tab."""
        self.show_card()
        self.card.switch_tab("quiz")

    def hide_card(self) -> None:
        self._card_dismiss_timer.stop()
        self.card.hide()
        self.controller.set_ask_open(False)

    def _dismiss_if_foreground_left(self) -> None:
        """Belt-and-braces dismissal when WindowDeactivate was never delivered.

        After a full-screen picker closes the card may become visible without
        owning the foreground; clicking another app/desktop then never emits
        QEvent.WindowDeactivate for it. Poll the real OS foreground window and
        fold the card whenever focus is on a non-ClassMate window.
        """
        if QGuiApplication.platformName() != "windows":
            return
        if self._closed or not self.card.isVisible():
            return
        overlay = self._screen_overlay
        if overlay is not None and overlay.isVisible():
            return
        if QApplication.activePopupWidget() is not None or QApplication.activeModalWidget() is not None:
            return
        if self.card.isActiveWindow() or self.pet.isActiveWindow():
            return
        cursor = QCursor.pos()
        if self.card.frameGeometry().contains(cursor) or self.pet.frameGeometry().contains(cursor):
            return
        try:
            snap = capture_foreground(read_url=False) or {}
        except Exception:
            return
        if self.controller._is_own(snap):
            return
        self.hide_card()

    def toggle_card(self) -> None:
        if self.card.isVisible():
            self.hide_card()
        else:
            self.show_card()

    def _on_card_focus_lost(self) -> None:
        """Close the popup when focus moves to another app/desktop window.

        Clicks on the pet are left to PetWindow.clicked -> toggle_card, so a
        click on the pet still means "close". Clicks inside a menu/combo popup
        owned by this app must not dismiss the card either.
        """
        if not self.card.isVisible() or self.card.isActiveWindow():
            return
        if self.pet.isActiveWindow():
            return
        if self.pet.frameGeometry().contains(QCursor.pos()):
            return
        if QApplication.activePopupWidget() is not None:
            return
        self.hide_card()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.show_card()

    def _on_answer_ready(self, result: dict[str, Any]) -> None:
        if self.card.isVisible():
            return
        if isinstance(result, dict) and result.get("focus"):
            self.show_card()
            return
        if not self.controller.dnd:
            self.pet.say("答好啦，点我看看～", 2400)
            self.pet.play_cue("notice")
            if self.tray is not None:
                self.tray.showMessage("课伴", "小页回答好啦，点我看看。", QSystemTrayIcon.Information, 2500)

    # -- point-at-screen question --------------------------------------

    @staticmethod
    def _wire_optional(card: Any, signal_name: str, slot: Any) -> None:
        """Connect a card signal only when the card already exposes it."""
        signal = getattr(card, signal_name, None)
        if signal is not None:
            signal.connect(slot)

    def _start_screen_pick(self, mode: str = "region") -> None:
        if self._screen_overlay is not None or self.controller.busy:
            return
        try:
            from .pet_screen_pick import ScreenPickOverlay

            self._card_before_pick = self.card.isVisible()
            if self._card_before_pick:
                self.hide_card()
            token = self.controller.begin_focus_loading(mode)
            overlay = ScreenPickOverlay(mode=mode)
            overlay.picked.connect(lambda pixmap, tok=token: self._on_screen_picked(tok, pixmap))
            overlay.cancelled.connect(self._on_screen_cancelled)
            self._screen_overlay = overlay
            self._status_before_pick = self.controller.status
            if not overlay.start():
                self._screen_overlay = None
                self.controller.cancel_focus()
                if self._card_before_pick:
                    self.show_card()
                self.controller._set_status("没拿到屏幕，暂时没法指哪问。")
        except Exception as exc:
            self._screen_overlay = None
            self.controller.cancel_focus()
            self.controller._set_status(f"指屏功能打不开：{type(exc).__name__}: {exc}")

    def _cancel_screen_pick(self) -> None:
        """Close the picker (if open) and drop the pending focus request."""
        overlay = self._screen_overlay
        if overlay is not None:
            try:
                overlay.close()
            except Exception:
                pass
        self._on_screen_cancelled()

    def _on_screen_cancelled(self) -> None:
        self._screen_overlay = None
        self.controller.cancel_focus()
        if self._card_before_pick:
            self.show_card()
        if self._status_before_pick:
            self.controller._set_status(self._status_before_pick)

    def _on_screen_picked(self, token: int, pixmap: Any) -> None:
        self._screen_overlay = None
        from .screen_ocr import save_pixmap_temp

        pending = self.controller.pending_focus
        pick_kind = str((pending or {}).get("source_kind") or "region")
        path, save_error = save_pixmap_temp(pixmap, self.settings.data_dir)
        if path is None:
            self.controller.finish_focus_ocr("", save_error, token=token)
            return
        if token != getattr(self.controller, "_focus_generation", token):
            # A cancel / re-pick superseded this selection; never send a stale crop.
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            return
        if pick_kind == "text":
            # "划字读取文字": drag-select a text region, OCR only this mode.
            # Do NOT show a screenshot thumbnail here: text mode returns an
            # editable text snippet, never an image preview.
            self.controller._set_status("正在识别划选的文字…")
            self.show_card()
            threading.Thread(
                target=self._screen_ocr_worker,
                args=(path, token),
                name="classmate-pet-ocr",
                daemon=True,
            ).start()
            return
        # "框选屏幕提问": never OCR. Attach the crop as an image-only focus
        # first (ask_image_default requires that state), then send it straight
        # to the vision model and drop the pending panel immediately so the
        # image never blocks the conversation or the input box.
        attached = self.controller.present_focus_image(str(path), token=token)
        if not attached:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            self.show_card()
            return
        started = self.controller.ask_image_default(str(path))
        if not started:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            self.controller.cancel_focus()
            if self._card_before_pick or not self.card.isVisible():
                self.show_card()
            return
        self.controller._set_status("截图已发送，小页正在看图…")
        self.show_card()

    def _screen_ocr_worker(self, path: Path, token: int) -> None:
        text, error = "", ""
        try:
            from .screen_ocr import ocr_image_file

            text, error = ocr_image_file(path)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        finally:
            # Text mode has no screenshot preview to keep; the temp crop is
            # only needed for the OCR pass.
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        # A cancel / re-pick bumps the generation; a late OCR result with a
        # stale token is dropped by the controller instead of repainting.
        self.controller.finish_focus_ocr(text, error, token=token)

    def _on_practice_finished(self, result: dict[str, Any]) -> None:
        try:
            tone = str(result_view(result).get("tone") or "")
        except Exception:
            tone = ""
        self.pet.play_action("happy" if tone == "success" else "think", announce=False)

    def _on_quiz_finished(self, result: dict[str, Any]) -> None:
        verdict = str((result or {}).get("verdict") or "")
        self.pet.play_action("happy" if verdict == "correct" else "think", announce=False)
        self._record_quiz_signal(result)

    @staticmethod
    def _clean_concept_name(value: Any) -> str:
        """Clean a quiz concept via ``learner.concepts``; fall back offline-safe.

        The concepts module may land with another worker; if it is missing or
        rejects the value, keep a short stripped label instead of writing the
        raw question stem / quiz title into the learner repository.
        """
        try:
            from .learner.concepts import clean_concept_name

            return clean_concept_name(value, limit=24)
        except (ImportError, AttributeError, TypeError, ValueError):
            text = str(value or "").strip()
            return text[:24] if text else ""

    def _record_quiz_signal(self, result: dict[str, Any]) -> None:
        """回流小测对错到 learner 仓库，复用练习结果的记录方式。

        答错进入错题/薄弱点，答对记录正向信号；信号写入失败只提示，
        不打断卡片交互。概念名经过清洗，不把用户问题/题干原文直接入库。
        """
        quiz = result.get("quiz") if isinstance(result, dict) else None
        if not isinstance(quiz, dict):
            return
        verdict = str(result.get("verdict") or "")
        if verdict not in {"correct", "incorrect"}:
            return
        concept = (
            self._clean_concept_name(quiz.get("concept"))
            or self._clean_concept_name(quiz.get("title"))
            or self._clean_concept_name(quiz.get("answer_text"))
        )
        if not concept:
            return
        try:
            from .core import Database
            from .core.migrations import LATEST_VERSION
            from .learner import LearnerRepository

            db = Database.from_settings(self.settings)
            if not db.path.is_file() or db.version() < LATEST_VERSION:
                raise RuntimeError("学习数据库还没升级")
            exercise_key = str(quiz.get("key") or concept)
            LearnerRepository(db).record_signal(
                concept,
                "correct" if verdict == "correct" else "wrong",
                source_ref="pet:quiz",
                score=1.0 if verdict == "correct" else 0.0,
                detail={
                    "exercise_key": exercise_key,
                    "question": str(quiz.get("prompt") or ""),
                    "explanation": str(quiz.get("explanation") or ""),
                    "source_anchor": str(quiz.get("source_anchor") or ""),
                },
            )
        except Exception as exc:
            self.controller._set_status(f"小测结果还没记上：{desktop_theme.brief(str(exc), 90)}")

    # -- menus ----------------------------------------------------------

    def _menu_style(self) -> str:
        return (
            "QMenu { background:#FFFBF4; border:1px solid #E8DAC8; padding:6px; border-radius:10px; "
            "font-family:'Microsoft YaHei'; font-size:12px; color:#3B2E29; }"
            "QMenu::item { padding:6px 22px 6px 10px; border-radius:6px; }"
            "QMenu::item:selected { background:#FBE7D8; }"
            "QMenu::item:disabled { color:#B8AA9C; }"
            "QMenu::separator { height:1px; background:#EFE2D1; margin:5px 8px; }"
        )

    def _add_run_actions(self, menu: QMenu, *, include_auto: bool) -> None:
        auto_mode = not bool(getattr(self.controller, "_manual_run_id", ""))
        if include_auto:
            auto_action = menu.addAction("自动跟随当前视频")
            auto_action.setCheckable(True)
            auto_action.setChecked(auto_mode)
            auto_action.triggered.connect(lambda _checked=False: self.controller.use_auto_match())
            menu.addSeparator()
        current_id = str(self.controller.run.get("run_id") or "") if self.controller.run else ""
        runs = self.controller.runs()
        if not runs:
            empty = menu.addAction("还没有课程笔记")
            empty.setEnabled(False)
            return
        for run in runs[:12]:
            title = desktop_theme.brief(str(run.get("title") or run.get("run_id") or "未命名"), 28)
            action = menu.addAction(title)
            action.setCheckable(True)
            action.setChecked(run.get("run_id") == current_id and not auto_mode)
            action.triggered.connect(
                lambda _checked=False, chosen=dict(run): self.controller.select_manual(chosen)
            )

    def _show_switch_menu(self, point: QPoint) -> None:
        menu = QMenu(self.card)
        menu.setStyleSheet(self._menu_style())
        self._add_run_actions(menu, include_auto=True)
        menu.addSeparator()
        site_action = menu.addAction("🌐 打开网页")
        site_action.triggered.connect(self.controller.open_site)
        menu.exec(point)

    def _populate_interact_menu(self, menu: QMenu) -> list[Any]:
        added: list[Any] = []
        for key, label, line in QUICK_INTERACTS:
            action = menu.addAction(label)
            action.setData(key)
            action.setToolTip(line)
            action.triggered.connect(lambda _checked=False, k=key: self.quick_interact(k))
            added.append(action)
        return added

    def quick_interact(self, key: str) -> bool:
        """One-click care actions (pat / feed / ice cream / tuck in)."""
        entry = next((item for item in QUICK_INTERACTS if item[0] == key), None)
        if entry is None:
            return False
        action_key, _label, line = entry
        return self.pet.play_action(action_key, announce=True, line=line)

    def _populate_action_menu(self, menu: QMenu) -> list[Any]:
        added: list[Any] = []
        for index, (group, keys) in enumerate(MENU_GROUPS):
            if index:
                menu.addSeparator()
            header = menu.addAction(group)
            header.setEnabled(False)
            header_font = header.font()
            header_font.setBold(True)
            header.setFont(header_font)
            for key in keys:
                spec = ACTIONS[key]
                prefix = f"{spec.emoji} " if spec.emoji else ""
                action = menu.addAction(f"{prefix}{spec.label}".strip())
                action.setData(key)
                if spec.lines:
                    action.setToolTip(spec.lines[0])
                action.triggered.connect(lambda _checked=False, k=key: self.pet.play_action(k))
                added.append(action)
        return added

    def _build_pet_menu(self) -> QMenu:
        menu = QMenu(self.pet)
        menu.setStyleSheet(self._menu_style())
        ask_action = menu.addAction("💬 问小页")
        ask_action.triggered.connect(self.show_card)
        practice_action = menu.addAction("📝 做一题")
        practice_action.triggered.connect(self.show_practice)
        quiz_action = menu.addAction("🧠 小测一题")
        quiz_action.triggered.connect(self.show_quiz)
        interact_menu = menu.addMenu("💗 互动小页")
        self._populate_interact_menu(interact_menu)
        random_action = menu.addAction("🎲 随机动作")
        random_action.triggered.connect(lambda _checked=False: self.pet.play_random_action())
        actions_menu = menu.addMenu("✨ 动作")
        self._populate_action_menu(actions_menu)
        focus_menu = menu.addMenu("⏱️ 专注陪伴")
        self._populate_focus_menu(focus_menu)
        menu.addSeparator()
        bubble_action = menu.addAction("💭 说话气泡")
        bubble_action.setCheckable(True)
        bubble_action.setChecked(self.pet.bubble_enabled)
        bubble_action.triggered.connect(self._set_bubble_enabled)
        pin_action = menu.addAction("📌 置顶显示")
        pin_action.setCheckable(True)
        pin_action.setChecked(self.pet.is_pinned())
        pin_action.triggered.connect(self._set_pinned)
        dnd_action = menu.addAction("🤫 勿扰模式")
        dnd_action.setCheckable(True)
        dnd_action.setChecked(self.controller.dnd)
        dnd_action.triggered.connect(self.controller.set_dnd)
        sound_action = menu.addAction("🔔 短音效")
        sound_action.setCheckable(True)
        sound_action.setChecked(self.pet.sound_enabled)
        sound_action.triggered.connect(self._set_sound_enabled)
        reduced_action = menu.addAction("🌀 减少动态")
        reduced_action.setCheckable(True)
        reduced_action.setChecked(self.pet.reduced_motion)
        reduced_action.triggered.connect(self._set_reduced_motion)
        hide_action = menu.addAction("🙈 隐藏小页")
        hide_action.triggered.connect(self.hide_pet)
        menu.addSeparator()
        site_action = menu.addAction("🌐 打开网页")
        site_action.triggered.connect(self.controller.open_site)
        menu.addSeparator()
        runs_menu = menu.addMenu("📚 换课")
        self._add_run_actions(runs_menu, include_auto=True)
        size_menu = menu.addMenu("📏 大小")
        for label, px in PET_SIZES:
            action = size_menu.addAction(f"{label} · {px}px")
            action.setCheckable(True)
            action.setChecked(self.pet.sprite_size() == px)
            action.triggered.connect(lambda _checked=False, value=px: self._set_pet_size(value))
        skin_menu = menu.addMenu("🎨 皮肤")
        skins, skin_issues = discover_skins_with_issues(ASSET_DIR)
        for skin in skins:
            action = skin_menu.addAction(skin.name if skin.baseline else f"{skin.name} · {skin.author}")
            action.setCheckable(True)
            action.setChecked(self._skin_info.id == skin.id)
            action.triggered.connect(lambda _checked=False, value=skin.id: self._switch_skin(value))
        if skin_issues:
            skin_menu.addSeparator()
            for issue in skin_issues:
                action = skin_menu.addAction(f"⚠️ {issue.folder} 不可用")
                action.setEnabled(False)
                action.setToolTip("\n".join(issue.errors[:4]))
        menu.addSeparator()
        quit_action = menu.addAction("👋 退出课伴")
        quit_action.triggered.connect(self.quit)
        return menu

    def _show_pet_menu(self, point: QPoint) -> None:
        menu = self._build_pet_menu()
        menu.exec(point)

    def _populate_focus_menu(self, menu: QMenu) -> None:
        active = self.controller.focus.active()
        if active:
            header = menu.addAction(self.controller.focus.status_text())
            header.setEnabled(False)
            stop_action = menu.addAction("⏹️ 结束计时")
            stop_action.triggered.connect(self._stop_focus)
            menu.addSeparator()
        for preset in FOCUS_PRESET_MINUTES:
            action = menu.addAction(f"🍅 开始专注 {preset} 分钟")
            action.triggered.connect(lambda _checked=False, value=preset: self._start_focus("focus", minutes=value))
        custom = menu.addAction("✏️ 自定义专注时长…")
        custom.triggered.connect(lambda _checked=False: self._prompt_custom_focus())
        menu.addSeparator()
        start_break = menu.addAction("☕ 休息 5 分钟")
        start_break.triggered.connect(lambda _checked=False: self._start_focus("break"))

    def _prompt_custom_focus(self) -> None:
        value, accepted = QInputDialog.getInt(
            self.pet, "自定义专注时长", "专注多少分钟？（1–180）", 25, 1, 180, 1
        )
        if accepted:
            self._start_focus("focus", minutes=int(value))

    def _start_focus(self, kind: str, *, minutes: int | None = None) -> None:
        self._focus_kind = kind
        self._focus_started_mono = time.monotonic()
        self.card.clear_focus_summary()
        self.controller.start_focus(kind, minutes=minutes)
        if not self.controller.focus.active():
            # The controller refused an out-of-range duration; do not record it.
            self._focus_kind = ""
            self._focus_started_mono = 0.0
            self._focus_planned = 0
            return
        self._focus_planned = self.controller.focus.duration
        minutes = max(1, self.controller.focus.duration // 60)
        self.pet.play_action("read" if kind == "focus" else "stretch", announce=False)
        if not self.controller.dnd:
            text = f"开始专注 {minutes} 分钟，小页陪你安静学习～" if kind == "focus" else f"休息 {minutes} 分钟，看看远处吧～"
            self.pet.say(text, 2800)

    def _stop_focus(self) -> None:
        was_active = self.controller.focus.active()
        kind = self._focus_kind or self.controller.focus.kind or "focus"
        planned = self._focus_planned or self.controller.focus.duration
        elapsed = planned
        if self._focus_started_mono > 0:
            elapsed = min(planned, max(1, int(round(time.monotonic() - self._focus_started_mono))))
        self.controller.stop_focus()
        if was_active and planned > 0:
            self._record_focus_session(kind, planned, elapsed, completed=False)
        if not self.controller.dnd:
            self.pet.say("计时结束啦，回到陪课状态。", 2000)

    def _focus_log_path(self) -> Path:
        return Path(self.settings.data_dir) / "pet_focus_log.json"

    def _today(self) -> str:
        return datetime.now().date().isoformat()

    def _record_focus_session(self, kind: str, planned: int, elapsed: int, *, completed: bool) -> dict[str, Any]:
        record_focus_event(
            self._focus_log_path(),
            kind=kind,
            planned_seconds=planned,
            elapsed_seconds=elapsed,
            completed=completed,
        )
        summary = summarize_focus(self._focus_log_path(), today=self._today())
        if kind == "focus" and elapsed > 0:
            # The web FocusCard merges shared study stats; write desktop manual
            # focus blocks there too so "桌面专注模式也计入" is actually true.
            try:
                from . import study_stats
                from .core import Database

                ended = datetime.now()
                started = ended - timedelta(seconds=max(1, int(elapsed)))
                study_stats.record_study(
                    Database.from_settings(self.settings),
                    seconds=max(1, int(elapsed)),
                    source="focus",
                    run_id="desktop-focus",
                    started_at=started.isoformat(timespec="seconds"),
                    ended_at=ended.isoformat(timespec="seconds"),
                    dedupe_key=f"desktop-focus:{started.isoformat()}:{int(planned)}",
                )
            except Exception:
                # The local JSON log above remains the source of truth if the DB
                # is unavailable; never break the timer UI for statistics.
                pass
        self.card.show_focus_summary(summary_line(summary))
        return summary

    def _restore_focus_summary(self) -> None:
        try:
            summary = summarize_focus(self._focus_log_path(), today=self._today())
            line = summary_line(summary)
            if line:
                self.card.show_focus_summary(line)
        except Exception:
            pass

    def _on_focus_finished(self, kind: str) -> None:
        planned = self._focus_planned or (25 * 60 if kind == "focus" else 5 * 60)
        if planned > 0:
            self._record_focus_session(kind if kind in {"focus", "break"} else "focus", planned, planned, completed=True)
        self._focus_started_mono = 0.0
        self._focus_planned = 0
        if self.controller.dnd:
            return
        self.pet.play_cue("notice")
        self.pet.play_action("stretch" if kind == "focus" else "happy", announce=False)
        text = "专注完成啦！起来活动一下，喝口水吧～" if kind == "focus" else "休息结束，继续加油～"
        self.pet.say(text, 3200)
        if self.tray is not None and not self.card.isVisible():
            self.tray.showMessage("课伴", text, QSystemTrayIcon.Information, 3000)

    def _maybe_review_reminder(self) -> bool:
        """Nudge once a day about one wrong question (silent in DND / focus)."""
        try:
            if self._closed or self.controller.dnd or self.controller.focus.active() or not self.pet.isVisible():
                return False
            queue = load_review_queue(self.settings)
            if not queue:
                return False
            state = load_review_state(self.settings)
            item, next_state = pick_daily_reminder(queue, state, self._today())
            if item is None:
                return False
            mark_reminder(self.settings, next_state)
            text = f"🔁 今天有 1 道错题等你复习：{item.short_question}"
            self.pet.say(text, 4600)
            if self.tray is not None:
                self.tray.showMessage("课伴", text, QSystemTrayIcon.Information, 3000)
            return True
        except Exception:
            return False

    def _sync_quiet(self, *_args) -> None:
        self.pet.set_quiet(bool(self.controller.dnd or self.controller.focus.active()))

    def _on_dnd_changed(self, _enabled: bool = False) -> None:
        self._sync_quiet()
        self._sync_tray_state()
        self._save_ui_state()

    def _sync_tray_state(self, *_args) -> None:
        if self._tray_dnd_action is not None:
            self._tray_dnd_action.setChecked(bool(self.controller.dnd))
        if self._tray_auto_focus_action is not None:
            self._tray_auto_focus_action.setChecked(bool(self.controller.auto_focus_enabled()))
        if self._tray_sound_action is not None:
            self._tray_sound_action.setChecked(bool(self.pet.sound_enabled))

    def _toggle_auto_focus(self, enabled: bool) -> None:
        self.controller.set_auto_focus_enabled(enabled)
        self._sync_tray_state()

    def _set_sound_enabled(self, enabled: bool) -> None:
        self.pet.set_sound_enabled(enabled)
        self._save_ui_state()
        self._sync_tray_state()
        if enabled and not self.controller.dnd and not self.controller.focus.active():
            self.pet.play_cue("tap")
            self.pet.say("短音效打开啦～", 1500)

    def _set_reduced_motion(self, enabled: bool) -> None:
        self.pet.set_reduced_motion(enabled)
        self._save_ui_state()
        if not self.controller.dnd and not enabled:
            self.pet.say("动起来啦～", 1600)

    def _set_bubble_enabled(self, enabled: bool) -> None:
        self.pet.set_bubble_enabled(enabled)
        self._save_ui_state()

    def _set_pinned(self, enabled: bool) -> None:
        self.pet.set_pinned(enabled)
        self._save_ui_state()

    def _set_pet_size(self, px: int) -> None:
        area = self.pet.geometry()
        self.pet.set_size(px)
        clamped = self._clamp_pos(QPoint(area.x(), area.y()), self.pet.width(), self.pet.height())
        self.pet.move(clamped)
        self._save_ui_state()
        if self.card.isVisible():
            self._follow_pet_card()

    def _switch_skin(self, skin_id: str) -> None:
        info, fell_back, _reason = configure_shared_bank(ASSET_DIR, skin_id)
        self._skin_info, self._skin_fallback = info, fell_back
        self.pet.set_bank(shared_bank())
        self.card.set_bank(shared_bank())
        update_pet_ui(self.settings, skin=info.id)
        self.ui_state = {**load_pet_ui(self.settings), "skin": info.id}
        if not self.controller.dnd:
            self.pet.say("皮肤包没准备好，先换回默认小页～" if fell_back else f"换好「{info.name}」啦～", 1700)

    # -- timers / commands ---------------------------------------------

    def _pulse(self) -> None:
        if self._closed:
            return
        if self._hotkey_pending:
            self._hotkey_pending = False
            if not self.pet.isVisible():
                self.show_pet()
            self.toggle_card()
        self.controller.tick_focus()
        self._ticks += 1
        if self._ticks % 4 == 0:
            self._check_command()
        if self._ticks % 10 == 0:
            self._report_hotkey_error()
            self.controller.refresh()
        if self._ticks % 100 == 0:
            self._maybe_review_reminder()

    def _check_command(self) -> None:
        path = desktop_command_path(self.settings)
        if not path.exists():
            return
        try:
            stat = path.stat()
            cmd = read_json(path, {}) or {}
        except Exception:
            return
        if not isinstance(cmd, dict):
            return
        try:
            if path.stat().st_mtime_ns == stat.st_mtime_ns:
                path.unlink()
        except Exception:
            pass
        action = str(cmd.get("action") or "")
        raw_ts = cmd.get("ts")
        ts = raw_ts if isinstance(raw_ts, (int, float)) else stat.st_mtime
        if float(ts) < self._started_at:
            return
        key = (float(ts), action)
        if key == self._last_cmd_key:
            return
        self._last_cmd_key = key
        if action == "show":
            self.show_pet()
            self.controller.refresh()
            if cmd.get("open_card"):
                self.show_card()
        elif action == "toggle":
            self.toggle_card()
        elif action == "hide":
            self.hide_card()
        elif action == "set_dnd":
            value = cmd.get("dnd")
            if isinstance(value, bool):
                self.controller.set_dnd(value)
        elif action == "set_reduced_motion":
            value = cmd.get("reduced_motion")
            if isinstance(value, bool):
                self._set_reduced_motion(value)
        elif action == "set_sound":
            value = cmd.get("sound")
            if isinstance(value, bool):
                self._set_sound_enabled(value)
        elif action == "apply_prefs":
            prefs = cmd.get("prefs")
            if isinstance(prefs, dict):
                self._apply_prefs_command(prefs)
        elif action == "quit":
            self.quit()

    def _apply_prefs_command(self, prefs: dict[str, Any]) -> None:
        if isinstance(prefs.get("dnd"), bool):
            self.controller.set_dnd(prefs["dnd"])
        if isinstance(prefs.get("sound"), bool):
            self._set_sound_enabled(prefs["sound"])
        if isinstance(prefs.get("reduced_motion"), bool):
            self._set_reduced_motion(prefs["reduced_motion"])
        if isinstance(prefs.get("bubble"), bool):
            self._set_bubble_enabled(prefs["bubble"])
        if isinstance(prefs.get("pinned"), bool):
            self._set_pinned(prefs["pinned"])
        size = prefs.get("size")
        allowed = {px for _, px in PET_SIZES}
        if isinstance(size, int) and not isinstance(size, bool) and size in allowed:
            self._set_pet_size(size)

    # -- lifecycle ------------------------------------------------------

    def quit(self) -> None:
        if not self._closed:
            self._closed = True
            self._save_ui_state()
            self.controller.cancel_voice()
            self.controller.stop_keepalive()
            try:
                self.controller.set_ask_open(False)
            except Exception:
                pass
            self._pulse_timer.stop()
            self.pet._timer.stop()
            self.card.hide()
            self.pet.hide()
            if self.tray is not None:
                self.tray.hide()
        self.app.quit()

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._save_ui_state()
        self.controller.cancel_voice()
        self.controller.stop_keepalive()
        try:
            self.controller.set_ask_open(False)
        except Exception:
            pass
        if hasattr(self, "_pulse_timer"):
            self._pulse_timer.stop()
        self.pet._timer.stop()
        self.card.hide()
        self.pet.hide()
        if self.tray is not None:
            self.tray.hide()

    def run(self) -> int:
        try:
            return int(self.app.exec())
        finally:
            self.shutdown()


def run_pet(settings: Settings, *, hotkey_spec: str = "ctrl+alt+c", hidden: bool = False) -> int:
    desktop_theme.enable_dpi_awareness()
    app = QApplication.instance() or QApplication(["classmate-pet"])
    app.setQuitOnLastWindowClosed(False)
    pet_app = PetApp(settings, hotkey_spec=hotkey_spec, hidden=hidden)
    return pet_app.run()