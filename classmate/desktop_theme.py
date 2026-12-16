"""Shared visual tokens and small widget helpers for Tk desktop windows.

Matches the listening page: warm paper, off-white cards, rust accent, teal for
live/healthy states. The same brand icon file feeds the web tab icon, the
floating ball, the panel title bar and the practice window.
"""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
ICON_PATH = ROOT / "assets" / "classmate.png"

_AWARE = False
_SCALE: float | None = None


def enable_dpi_awareness() -> None:
    """Make Tk render at native pixels on 125%/150% Windows displays.

    Without this Windows bitmap-stretches the whole window, which is why the
    floating panel looked soft and its icon edges were fuzzy.
    """
    global _AWARE, _SCALE
    if _AWARE or os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor aware
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
    _AWARE = True
    _SCALE = None


def ui_scale() -> float:
    """Pixels per 96-DPI pixel for the current display (1.0 at 100%)."""
    global _SCALE
    if _SCALE is None:
        value = 1.0
        if os.name == "nt":
            try:
                dpi = float(ctypes.windll.user32.GetDpiForSystem())
                if dpi > 0:
                    value = max(1.0, min(2.5, dpi / 96.0))
            except Exception:
                value = 1.0
        _SCALE = round(value, 3)
    return _SCALE


def px(value: float) -> int:
    """Scale a 96-DPI layout pixel value for the current display."""
    return int(round(float(value) * ui_scale()))

INK = "#1d2421"
MUTED = "#6d756f"
PAPER = "#f6f2e9"
CARD = "#fffdf8"
LINE = "#e4dccd"
ACCENT = "#bf5231"
ACCENT_DARK = "#a84428"
ACCENT_SOFT = "#fdeee4"
ACCENT_LINE = "#f0c9b7"
TEAL = "#116b63"
TEAL_SOFT = "#edf8f3"
WARN = "#9a5b16"
WARN_SOFT = "#fff7e8"
BAD = "#9b2c1d"

UI_FONT = "Microsoft YaHei UI"
SERIF_FONT = "Noto Serif SC"
MONO_FONT = "Consolas"


def brief(text: str, limit: int = 28) -> str:
    """One-line UI truncation without the model-prompt ``[截断]`` marker."""
    value = " ".join(str(text or "").split())
    if len(value) <= limit:
        return value
    return value[: max(1, limit - 1)].rstrip() + "…"


def font(size: int = 10, weight: str = "normal", *, mono: bool = False, serif: bool = False) -> tuple[Any, ...]:
    family = MONO_FONT if mono else (SERIF_FONT if serif else UI_FONT)
    if weight and weight != "normal":
        return (family, size, weight)
    return (family, size)


def load_icon_photo(widget: Any, size: int = 32) -> Any:
    """Return a Tk PhotoImage of the brand icon, or None if Pillow is absent."""
    if not ICON_PATH.exists():
        return None
    try:
        from PIL import Image, ImageTk

        image = Image.open(ICON_PATH).convert("RGBA").resize((int(size), int(size)), Image.LANCZOS)
        photo = ImageTk.PhotoImage(image)
    except Exception:
        try:
            import tkinter as tk

            photo = tk.PhotoImage(file=str(ICON_PATH))
        except Exception:
            return None
    refs = getattr(widget, "_classmate_icon_refs", None)
    if refs is None:
        refs = []
        setattr(widget, "_classmate_icon_refs", refs)
    refs.append(photo)
    return photo


def apply_window_icon(window: Any) -> Any:
    photo = load_icon_photo(window, 64)
    if photo is not None:
        try:
            window.iconphoto(True, photo)
        except Exception:
            pass
    return photo


def button(
    parent: Any,
    text: str,
    command: Any,
    *,
    kind: str = "secondary",
    size: int = 9,
    bold: bool = False,
    padx: int = 10,
    pady: int = 5,
    width: int | None = None,
    state: str = "normal",
    anchor: str = "center",
) -> Any:
    import tkinter as tk

    palettes = {
        "primary": (ACCENT, "#fffdf8", ACCENT_DARK, "#fffdf8"),
        "secondary": (CARD, INK, ACCENT_SOFT, ACCENT),
        "soft": (ACCENT_SOFT, "#a54325", "#f7dccb", "#8f341b"),
        "ghost": (PAPER, MUTED, ACCENT_SOFT, ACCENT),
        "teal": (TEAL, "#fffdf8", "#0c514b", "#fffdf8"),
    }
    bg, fg, active_bg, active_fg = palettes.get(kind, palettes["secondary"])
    options: dict[str, Any] = dict(
        text=text,
        command=command,
        relief="flat",
        bd=0,
        bg=bg,
        fg=fg,
        activebackground=active_bg,
        activeforeground=active_fg,
        disabledforeground="#b7afa2",
        font=font(size, "bold" if bold else "normal"),
        padx=px(padx),
        pady=px(pady),
        cursor="hand2",
        state=state,
        anchor=anchor,
        # Tk's default focus ring on Windows is a black dashed rectangle.
        # Clickable buttons should never show it; the colour already shows
        # hover/pressed feedback.
        takefocus=0,
        highlightthickness=0,
        borderwidth=0,
    )
    if width is not None:
        options["width"] = width
    return tk.Button(parent, **options)


def field(
    parent: Any,
    textvariable: Any,
    *,
    width: int = 12,
    font_size: int = 9,
    mono: bool = False,
) -> tuple[Any, Any]:
    """Flat, focus-ring-free text field inside a 1px beige-border frame.

    Returns ``(frame, entry)``; callers keep the Entry reference for values and
    bindings while packing the Frame.
    """
    import tkinter as tk

    frame = tk.Frame(parent, bg=LINE, padx=1, pady=1, highlightthickness=0, bd=0)
    entry = tk.Entry(
        frame,
        textvariable=textvariable,
        width=width,
        font=font(font_size, mono=mono),
        relief="flat",
        bd=0,
        bg=CARD,
        fg=INK,
        insertbackground=INK,
        highlightthickness=0,
        takefocus=1,
    )
    entry.pack(fill="both", expand=True)
    return frame, entry


def scrollbar(parent: Any, *, command: Any = None) -> Any:
    """Slim themed scrollbar; avoids the clunky native Windows gray bar."""
    try:
        from tkinter import ttk

        style = ttk.Style(parent)
        if "clam" in style.theme_names() and style.theme_use() != "clam":
            style.theme_use("clam")
        style.layout(
            "Classmate.Vertical.TScrollbar",
            [
                (
                    "Vertical.Scrollbar.trough",
                    {
                        "sticky": "ns",
                        "children": [
                            ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"}),
                        ],
                    },
                )
            ],
        )
        style.configure(
            "Classmate.Vertical.TScrollbar",
            gripcount=0,
            background=LINE,
            darkcolor=LINE,
            lightcolor=LINE,
            troughcolor=CARD,
            bordercolor=CARD,
            arrowcolor=MUTED,
            arrowsize=0,
            relief="flat",
            borderwidth=0,
        )
        style.map(
            "Classmate.Vertical.TScrollbar",
            background=[("active", "#cfc5b3"), ("!active", LINE)],
        )
        bar = ttk.Scrollbar(
            parent,
            orient="vertical",
            style="Classmate.Vertical.TScrollbar",
            command=command,
        )
        return bar
    except Exception:
        import tkinter as tk

        return tk.Scrollbar(parent, orient="vertical", command=command, width=max(8, px(9)), bd=0, relief="flat")


def card(parent: Any, *, bg: str = CARD, border: str = LINE, padx: int = 12, pady: int = 10) -> Any:
    import tkinter as tk

    return tk.Frame(
        parent,
        bg=bg,
        padx=px(padx),
        pady=px(pady),
        highlightthickness=1,
        highlightbackground=border,
        highlightcolor=border,
    )