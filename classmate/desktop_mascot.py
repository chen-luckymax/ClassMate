"""Animated chubby-fish mascot for the desktop companion.

The mascot is drawn procedurally with Pillow so every frame stays crisp at
125%/150% Windows scaling and can adapt to any DPI without shipping a pile of
bitmap frames. It lives inside a round ink-rimmed badge: the dark rim hides
anti-aliasing against the Windows transparent key colour, so there is never a
dashed or black rectangular edge around the floating ball.
"""

from __future__ import annotations

import math
from typing import Any

DESIGN = 160
DEFAULT_KEY = "#010203"

# Palette (matches desktop_theme)
INK = "#222b27"
CREAM = "#fff7ea"
CREAM_RING = "#ffe7cf"
BODY = "#4fa89b"
BODY_HOVER = "#55b3a5"
BELLY = "#ffe8c2"
FIN = "#ef8b66"
FIN_LIGHT = "#8fd3c9"
CROWN = "#f4c34f"
CROWN_DARK = "#d9a536"
CHEEK = "#f6a38d"
WHITE = "#fffdf8"
ACCENT = "#bf5231"
TEAL = "#116b63"

STATE_FRAMES = {
    "idle": 8,
    "hover": 4,
    "think": 6,
    "listen": 6,
    "happy": 6,
}


def frame_count(state: str) -> int:
    return STATE_FRAMES.get(state, STATE_FRAMES["idle"])


def _box(p, cx: float, cy: float, rx: float, ry: float) -> list[float]:
    return [p(cx - rx), p(cy - ry), p(cx + rx), p(cy + ry)]


def _draw_badge(draw: Any, p: Any, state: str) -> None:
    ring = 5
    draw.ellipse([p(2), p(2), p(DESIGN - 2), p(DESIGN - 2)], fill=INK)
    draw.ellipse(
        [p(2 + ring), p(2 + ring), p(DESIGN - 2 - ring), p(DESIGN - 2 - ring)],
        fill=CREAM,
    )
    if state == "hover":
        draw.ellipse(
            [p(12), p(12), p(DESIGN - 12), p(DESIGN - 12)],
            outline=CREAM_RING,
            width=int(p(3)),
        )
    elif state == "listen":
        draw.ellipse(
            [p(12), p(12), p(DESIGN - 12), p(DESIGN - 12)],
            outline="#e6f5f0",
            width=int(p(3)),
        )


def _draw_eyes(ld: Any, p: Any, cx: float, cy: float, state: str, phase: int) -> None:
    left_eye = (cx - 15, cy - 7)
    right_eye = (cx + 14, cy - 7)
    if state in {"happy", "hover"} and phase in {1, 2, 3}:
        for ex, ey in (left_eye, right_eye):
            ld.arc(
                [p(ex - 8), p(ey - 6), p(ex + 8), p(ey + 7)],
                start=200,
                end=340,
                fill=INK,
                width=int(p(3.2)),
            )
        return
    if state == "idle" and phase in {4, 5}:
        for ex, ey in (left_eye, right_eye):
            ld.line([(p(ex - 7), p(ey + 1)), (p(ex + 7), p(ey + 1))], fill=INK, width=int(p(3.0)))
        return
    look_x, look_y = 0.0, 0.0
    if state == "think":
        look_x, look_y = 2.0, -3.0
    elif state == "listen":
        look_x, look_y = -1.5, 0.0
    for ex, ey in (left_eye, right_eye):
        ld.ellipse(_box(p, ex, ey, 9.0, 9.5), fill=WHITE, outline=INK, width=int(p(2.4)))
        ld.ellipse(_box(p, ex + look_x, ey + look_y, 4.4, 4.8), fill=INK)
        ld.ellipse(_box(p, ex + look_x - 1.5, ey + look_y - 1.8, 1.4, 1.4), fill=WHITE)


def _draw_mouth(ld: Any, p: Any, cx: float, cy: float, state: str, wave: float) -> None:
    if state == "listen":
        mouth_pulse = 3.4 + abs(wave) * 1.2
        ld.ellipse(
            _box(p, cx, cy + 10, 4.2, mouth_pulse),
            fill="#7b2d22",
            outline=INK,
            width=int(p(1.8)),
        )
    elif state == "think":
        ld.ellipse(_box(p, cx + 1, cy + 10, 4.6, 2.4), fill=INK)
    elif state == "happy":
        ld.arc(
            [p(cx - 10), p(cy + 2), p(cx + 10), p(cy + 20)],
            start=15,
            end=165,
            fill=INK,
            width=int(p(3.0)),
        )
    else:
        ld.arc(
            [p(cx - 8), p(cy + 4), p(cx + 8), p(cy + 17)],
            start=20,
            end=160,
            fill=INK,
            width=int(p(2.8)),
        )


def _draw_crown(ld: Any, p: Any, cx: float, cy: float) -> None:
    crown_y = cy - 25
    crown = [
        (p(cx - 13), p(crown_y)),
        (p(cx - 15), p(crown_y - 15)),
        (p(cx - 6), p(crown_y - 8)),
        (p(cx - 1), p(crown_y - 18)),
        (p(cx + 5), p(crown_y - 8)),
        (p(cx + 14), p(crown_y - 15)),
        (p(cx + 12), p(crown_y)),
    ]
    ld.polygon(crown, fill=CROWN)
    ld.line(crown + [crown[0]], fill=INK, width=int(p(2.6)), joint="curve")
    ld.line(
        [(p(cx - 11), p(crown_y - 2)), (p(cx + 10), p(crown_y - 2))],
        fill=CROWN_DARK,
        width=int(p(2.0)),
    )


def _draw_fish(
    ld: Any,
    p: Any,
    *,
    cx: float,
    cy: float,
    state: str,
    phase: int,
    wave: float,
) -> None:
    body_rx, body_ry = (38.5, 32.0) if state == "hover" else (37.0, 31.0)
    outline_w = int(p(3.4))

    wag_amp = 9.0 if state in {"think", "listen", "happy"} else 6.0
    wag = wave * wag_amp
    tail = [
        (p(cx + 30), p(cy - 9)),
        (p(cx + 56), p(cy - 22 + wag)),
        (p(cx + 51), p(cy + wag * 0.4)),
        (p(cx + 57), p(cy + 22 + wag)),
        (p(cx + 30), p(cy + 9)),
    ]
    ld.polygon(tail, fill=FIN)
    ld.line(tail + [tail[0]], fill=INK, width=outline_w, joint="curve")

    fin_wave = wave * 2.0
    top_fin = [
        (p(cx - 10), p(cy - 27)),
        (p(cx - 1), p(cy - 40 + fin_wave)),
        (p(cx + 12), p(cy - 26)),
    ]
    ld.polygon(top_fin, fill=FIN)
    ld.line(top_fin + [top_fin[0]], fill=INK, width=outline_w, joint="curve")

    ld.ellipse(
        _box(p, cx, cy, body_rx, body_ry),
        fill=BODY_HOVER if state == "hover" else BODY,
        outline=INK,
        width=outline_w,
    )
    ld.ellipse(_box(p, cx - 2, cy + 12, 23, 19), fill=BELLY)

    fin_shift = wave * 3.0
    side_fin = [
        (p(cx + 15), p(cy + 11)),
        (p(cx + 34), p(cy + 12 + fin_shift)),
        (p(cx + 22), p(cy + 25 + fin_shift)),
    ]
    ld.polygon(side_fin, fill=FIN_LIGHT)
    ld.line(side_fin + [side_fin[0]], fill=INK, width=int(p(2.6)), joint="curve")

    left_fin = [
        (p(cx - 34), p(cy + 10)),
        (p(cx - 48), p(cy + 18 - fin_shift)),
        (p(cx - 30), p(cy + 23)),
    ]
    ld.polygon(left_fin, fill=FIN_LIGHT)
    ld.line(left_fin + [left_fin[0]], fill=INK, width=int(p(2.6)), joint="curve")

    _draw_eyes(ld, p, cx, cy, state, phase)
    ld.ellipse(_box(p, cx - 27, cy + 8, 7.0, 4.2), fill=CHEEK)
    ld.ellipse(_box(p, cx + 24, cy + 8, 6.0, 4.0), fill=CHEEK)
    _draw_mouth(ld, p, cx, cy, state, wave)
    _draw_crown(ld, p, cx, cy)


def _draw_effects(draw: Any, p: Any, state: str, phase: int, phase_ratio: float, wave: float) -> None:
    if state == "think":
        for index in range(3):
            progress = (phase_ratio + index / 3.0) % 1.0
            bx = 116 + index * 8 + wave * 2
            by = 52 - progress * 30
            radius = 2.2 + index * 1.6
            draw.ellipse(
                [p(bx - radius), p(by - radius), p(bx + radius), p(by + radius)],
                fill=WHITE,
                outline=TEAL,
                width=int(p(1.6)),
            )
    elif state == "listen":
        for index in range(3):
            spread = 10 + index * 6 + (phase % 3) * 2
            draw.arc(
                [p(18 + spread), p(55 - spread), p(58 + spread), p(105 + spread)],
                start=145,
                end=215,
                fill=ACCENT,
                width=int(p(2.6)),
            )
    elif state == "happy":
        for sx, sy, size_s in ((31, 46, 6.0), (126, 42, 5.0), (130, 108, 4.0)):
            lift = math.sin(phase_ratio * 2 * math.pi + sx) * 2.0
            cy_s = sy + lift
            draw.line([(p(sx - size_s), p(cy_s)), (p(sx + size_s), p(cy_s))], fill=CROWN, width=int(p(2.6)))
            draw.line([(p(sx), p(cy_s - size_s)), (p(sx), p(cy_s + size_s))], fill=CROWN, width=int(p(2.6)))
    elif state == "idle":
        progress = phase_ratio % 1.0
        bx = 120 + wave * 2.5
        by = 44 - progress * 18
        draw.ellipse([p(bx - 2.5), p(by - 2.5), p(bx + 2.5), p(by + 2.5)], outline="#a9d8d0", width=int(p(1.6)))
    elif state == "hover":
        for idx in range(2):
            bx = 126 + idx * 6
            by = 54 - idx * 7 + wave * 2
            draw.ellipse([p(bx - 2), p(by - 2), p(bx + 2), p(by + 2)], outline="#a9d8d0", width=int(p(1.4)))


def _bob_offset(state: str, phase_ratio: float) -> float:
    wave = math.sin(phase_ratio * 2 * math.pi)
    if state == "idle":
        return wave * 2.4
    if state == "hover":
        return wave * 3.4
    if state == "think":
        return wave * 1.2 - 1.0
    if state == "listen":
        return wave * 1.6
    if state == "happy":
        return -abs(wave) * 5.0
    return 0.0


def _draw_frame(state: str, phase: int, size: int, background: str) -> Any:
    from PIL import Image, ImageDraw

    scale = 4
    canvas_px = DESIGN * scale
    image = Image.new("RGB", (canvas_px, canvas_px), background)
    draw = ImageDraw.Draw(image)

    def p(value: float) -> float:
        return value * scale

    phase_ratio = phase / max(1, frame_count(state))
    wave = math.sin(phase_ratio * 2 * math.pi)
    bob = _bob_offset(state, phase_ratio)

    _draw_badge(draw, p, state)

    # Clip fish parts to the inner badge circle so fins never touch the rim.
    layer = Image.new("RGBA", (canvas_px, canvas_px), (0, 0, 0, 0))
    _draw_fish(
        ImageDraw.Draw(layer),
        p,
        cx=74.0,
        cy=86.0 + bob,
        state=state,
        phase=phase,
        wave=wave,
    )
    mask = Image.new("L", (canvas_px, canvas_px), 0)
    ImageDraw.Draw(mask).ellipse(
        [p(2 + 5 + 2), p(2 + 5 + 2), p(DESIGN - 2 - 5 - 2), p(DESIGN - 2 - 5 - 2)],
        fill=255,
    )
    clipped = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    clipped.paste(layer, (0, 0), mask)
    image.paste(clipped, (0, 0), clipped)
    draw = ImageDraw.Draw(image)

    _draw_effects(draw, p, state, phase, phase_ratio, wave)
    return image.resize((int(size), int(size)), Image.LANCZOS)


def render_frame(state: str = "idle", phase: int = 0, size: int = 80, *, background: str = DEFAULT_KEY) -> Any:
    """Return a PIL RGB image for one animation frame."""
    state = state if state in STATE_FRAMES else "idle"
    phase = int(phase) % frame_count(state)
    return _draw_frame(state, phase, max(16, int(size)), background)


class MascotAnimator:
    """Drives mascot frames on either a Tk Canvas image or a Tk Label image."""

    def __init__(
        self,
        widget: Any,
        *,
        size: int,
        background: str,
        canvas: Any | None = None,
        label: Any | None = None,
        x: int = 0,
        y: int = 0,
        interval_ms: int = 150,
    ) -> None:
        from PIL import ImageTk

        self.widget = widget
        self.size = max(16, int(size))
        self.background = background
        self.canvas = canvas
        self.label = label
        self.interval_ms = int(interval_ms)
        self.state = "idle"
        self.frame = 0
        self._cache: dict[str, list[Any]] = {}
        self._job: Any = None
        self._hold_job: Any = None
        self._stopped = False
        self._image_tk = ImageTk
        photos = self._photos(self.state)
        self.photo = photos[0]
        if canvas is not None:
            self.item = canvas.create_image(x, y, image=self.photo)
        elif label is not None:
            self.item = None
            label.configure(image=self.photo)
        else:
            self.item = None
        # keep a Python reference on the widget as a second line of defence
        refs = getattr(widget, "_classmate_mascot_refs", None)
        if refs is None:
            refs = []
            setattr(widget, "_classmate_mascot_refs", refs)
        refs.append(self)

    def _photos(self, state: str) -> list[Any]:
        if state not in self._cache:
            count = frame_count(state)
            self._cache[state] = [
                self._image_tk.PhotoImage(
                    render_frame(state, phase, self.size, background=self.background)
                )
                for phase in range(count)
            ]
        return self._cache[state]

    def start(self) -> None:
        if self._stopped or self._job is not None:
            return
        self._job = self.widget.after(self.interval_ms, self._tick)

    def stop(self) -> None:
        self._stopped = True
        for attr in ("_job", "_hold_job"):
            job = getattr(self, attr, None)
            if job is not None:
                try:
                    self.widget.after_cancel(job)
                except Exception:
                    pass
                setattr(self, attr, None)

    def set_state(self, state: str, *, hold_ms: int | None = None) -> None:
        state = state if state in STATE_FRAMES else "idle"
        if self._hold_job is not None:
            try:
                self.widget.after_cancel(self._hold_job)
            except Exception:
                pass
            self._hold_job = None
        if state != self.state:
            self.state = state
            self.frame = 0
            self._show()
        if hold_ms:
            self._hold_job = self.widget.after(int(hold_ms), self._release_hold)

    def _release_hold(self) -> None:
        self._hold_job = None
        if self.state == "happy":
            self.set_state("idle")

    def _show(self) -> None:
        photos = self._photos(self.state)
        photo = photos[self.frame % len(photos)]
        self.photo = photo
        try:
            if self.canvas is not None and self.item is not None:
                self.canvas.itemconfigure(self.item, image=photo)
            elif self.label is not None:
                self.label.configure(image=photo)
        except Exception:
            pass

    def _tick(self) -> None:
        self._job = None
        if self._stopped:
            return
        photos = self._photos(self.state)
        self.frame = (self.frame + 1) % len(photos)
        self._show()
        self._job = self.widget.after(self.interval_ms, self._tick)