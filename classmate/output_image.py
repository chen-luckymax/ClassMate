from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

DEFAULT_MONO_FONT = Path(r"C:\Windows\Fonts\consola.ttf")
DEFAULT_CJK_FONT = Path(r"C:\Windows\Fonts\msyh.ttc")
DEFAULT_BOLD_FONT = Path(r"C:\Windows\Fonts\msyhbd.ttc")

BG = (30, 30, 30)
TOOLBAR = (45, 45, 45)
TEXT = (181, 206, 168)
MUTED = (120, 126, 122)


def _font(path: Path, size: int) -> ImageFont.FreeTypeFont:
    if not path.exists():
        raise FileNotFoundError(f"字体不存在：{path}")
    return ImageFont.truetype(str(path), size=size)


def _visual_len(text: str) -> int:
    return sum(2 if ord(ch) > 127 else 1 for ch in text)


def _wrap(text: str, limit: int = 64) -> list[str]:
    lines: list[str] = []
    for raw in text.splitlines() or [""]:
        if _visual_len(raw) <= limit:
            lines.append(raw)
            continue
        buf = ""
        width = 0
        for ch in raw:
            step = 2 if ord(ch) > 127 else 1
            if width + step > limit and buf:
                lines.append(buf)
                buf, width = "", 0
            buf += ch
            width += step
        if buf:
            lines.append(buf)
    return lines or [""]


def render_output_image(
    output: str,
    path: Path,
    *,
    title: str = "运行结果",
    font_size: int = 22,
    compact: bool = False,
) -> Path:
    """Render stdout as a terminal-looking PNG, matching the code figures.

    ``compact`` makes a 450px-wide image for the two-column "changed" table:
    at 2.85 inches on the page its text stays around 8pt, instead of shrinking
    a 1200px image to a 3pt strip.
    """
    if compact:
        scale = 1
        pad = 10
        title_h = 34
        line_h = int(font_size * 1.55)
        radius = 10
        min_width = 450
        wrap_limit = 40
        dot_radius = 3
        dot_x = 14
        dot_step = 9
        title_x = 58
        title_size = max(14, int(font_size * 0.95))
    else:
        scale = 2
        pad = 34 * scale
        title_h = 54 * scale
        line_h = int(font_size * 1.55) * scale
        radius = 18 * scale
        min_width = 2400
        wrap_limit = 64
        dot_radius = 6 * scale
        dot_x = 24 * scale
        dot_step = 20 * scale
        title_x = 105 * scale
        title_size = int(font_size * 0.92) * scale

    mono = _font(DEFAULT_MONO_FONT, font_size * scale)
    cjk = _font(DEFAULT_CJK_FONT, font_size * scale)
    title_font = _font(DEFAULT_BOLD_FONT, title_size)

    lines = _wrap(output.strip() or "(没有输出)", limit=wrap_limit)
    probe = Image.new("RGB", (8, 8), BG)
    draw = ImageDraw.Draw(probe)
    widths = []
    for line in lines:
        total = 0
        for ch in line:
            total += int(draw.textlength(ch, font=mono if ord(ch) < 128 else cjk))
        widths.append(total)
    width = max(min_width, pad * 2 + max(widths or [0]))
    height = title_h + pad + len(lines) * line_h + pad

    image = Image.new("RGB", (width, height), BG)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((1, 1, width - 2, height - 2), radius=radius, fill=BG, outline=(71, 75, 80), width=scale)
    draw.rounded_rectangle((1, 1, width - 2, title_h), radius=radius, fill=TOOLBAR)
    draw.rectangle((1, title_h - radius, width - 2, title_h), fill=TOOLBAR)
    for idx, color in enumerate(((255, 95, 86), (255, 189, 46), (39, 201, 63))):
        cx = dot_x + idx * dot_step
        cy = title_h // 2
        draw.ellipse((cx - dot_radius, cy - dot_radius, cx + dot_radius, cy + dot_radius), fill=color)
    draw.text((title_x, title_h // 2), title, font=title_font, fill=(214, 219, 222), anchor="lm")

    baseline = title_h + pad + int(font_size * 1.18) * scale
    for line in lines:
        x = pad
        for ch in line:
            run_font = mono if ord(ch) < 128 else cjk
            draw.text((x, baseline), ch, font=run_font, fill=TEXT, anchor="ls")
            x += int(draw.textlength(ch, font=run_font))
        baseline += line_h

    if scale != 1:
        image = image.resize((width // scale, height // scale), Image.Resampling.LANCZOS)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, format="PNG", optimize=True)
    return path
