from __future__ import annotations

import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from pygments import lex
from pygments.lexers import get_lexer_by_name
from pygments.styles import get_style_by_name
from pygments.token import Token


DEFAULT_MONO_FONT = Path(r"C:\Windows\Fonts\consola.ttf")
DEFAULT_CJK_FONT = Path(r"C:\Windows\Fonts\msyh.ttc")
DEFAULT_BOLD_FONT = Path(r"C:\Windows\Fonts\msyhbd.ttc")


def extract_first_code_block(note_text: str, language: str | None = None) -> tuple[str, str]:
    pattern = re.compile(r"```([^\n`]*)\n(.*?)```", re.S)
    for match in pattern.finditer(note_text):
        lang = match.group(1).strip().lower()
        if language is None or lang == language.lower():
            return lang or "text", match.group(2).rstrip("\n")
    raise ValueError("note 中没有找到代码块")


def _hex(value: str | None, fallback: str) -> tuple[int, int, int]:
    if not value:
        return tuple(int(fallback[i : i + 2], 16) for i in (1, 3, 5))
    value = value.lstrip("#")
    if len(value) == 3:
        value = "".join(ch * 2 for ch in value)
    if len(value) != 6:
        return tuple(int(fallback[i : i + 2], 16) for i in (1, 3, 5))
    return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))


def _token_lines(code: str, language: str, theme: str) -> tuple[list[list[tuple[str, tuple[int, int, int]]]], str, str]:
    style = get_style_by_name(theme)
    lexer = get_lexer_by_name(language or "text", stripnl=False, ensurenl=False)
    default_fg = style.styles.get(Token, "#f8f8f2")
    lines: list[list[tuple[str, tuple[int, int, int]]]] = [[]]
    for token_type, text in lex(code, lexer):
        token_style = style.style_for_token(token_type)
        color = _hex(token_style.get("color"), default_fg)
        for ch in text.replace("\r\n", "\n").replace("\r", "\n"):
            if ch == "\n":
                lines.append([])
            elif ch == "\t":
                lines[-1].extend([(" ", color)] * 4)
            else:
                lines[-1].append((ch, color))
    if lines and not lines[-1]:
        lines.pop()
    return lines or [[]], _hex(style.background_color, "#272822"), default_fg


def _font(path: Path, size: int) -> ImageFont.FreeTypeFont:
    if not path.exists():
        raise FileNotFoundError(f"字体不存在：{path}")
    return ImageFont.truetype(str(path), size=size)


def render_code_image(
    code: str,
    output: Path,
    *,
    title: str = "code",
    language: str = "go",
    theme: str = "monokai",
    font_size: int = 22,
    compact: bool = False,
) -> Path:
    """Render highlighted code to a crisp PNG without using any image model.

    ``compact`` is for the 2.85-inch table cell: a 600px image keeps the code
    around 7pt on the page instead of shrinking a 760px image to 5pt.
    """
    if compact:
        scale = 1
        pad = 12
        title_h = 34
        line_h = int(font_size * 1.55)
        gap = 8
        radius = 10
        min_width = 600
        dot_radius = 3
        dot_x = 14
        dot_step = 9
        title_x = 58
        title_size = max(14, int(font_size * 0.95))
    else:
        scale = 2
        pad = 34 * scale
        title_h = 54 * scale
        line_h = int(font_size * 1.62) * scale
        gap = 18 * scale
        radius = 18 * scale
        min_width = 760 * scale
        dot_radius = 6 * scale
        dot_x = 24 * scale
        dot_step = 20 * scale
        title_x = 105 * scale
        title_size = int(font_size * 0.92) * scale

    mono = _font(DEFAULT_MONO_FONT, font_size * scale)
    mono_small = _font(DEFAULT_MONO_FONT, int(font_size * 0.82) * scale)
    cjk = _font(DEFAULT_CJK_FONT, font_size * scale)
    title_font = _font(DEFAULT_BOLD_FONT, title_size)

    lines, bg, _ = _token_lines(code, language, theme)
    number_width = 0
    for i in range(1, len(lines) + 1):
        number_width = max(number_width, int(mono_small.getlength(str(i))))

    probe = Image.new("RGB", (8, 8), bg)
    probe_draw = ImageDraw.Draw(probe)
    def runs(line: list[tuple[str, tuple[int, int, int]]]):
        grouped: list[tuple[str, ImageFont.FreeTypeFont, tuple[int, int, int]]] = []
        text = ""
        font: ImageFont.FreeTypeFont | None = None
        color: tuple[int, int, int] | None = None
        for ch, ink in line:
            next_font = mono if ord(ch) < 128 else cjk
            if text and (next_font is not font or ink != color):
                grouped.append((text, font, color))  # type: ignore[arg-type]
                text = ""
            text += ch
            font = next_font
            color = ink
        if text and font is not None and color is not None:
            grouped.append((text, font, color))
        return grouped

    line_runs = [runs(line) for line in lines]
    line_widths = [sum(int(probe_draw.textlength(text, font=font)) for text, font, _ in line) for line in line_runs]

    body_w = number_width + gap + max(line_widths or [0])
    width = max(min_width, pad * 2 + body_w)
    height = title_h + pad + len(lines) * line_h + pad
    image = Image.new("RGB", (width, height), bg)
    draw = ImageDraw.Draw(image)

    toolbar = (32, 34, 38)
    draw.rounded_rectangle((1, 1, width - 2, height - 2), radius=radius, fill=bg, outline=(71, 75, 80), width=scale)
    draw.rounded_rectangle((1, 1, width - 2, title_h), radius=radius, fill=toolbar)
    draw.rectangle((1, title_h - radius, width - 2, title_h), fill=toolbar)
    for idx, color in enumerate(((255, 95, 86), (255, 189, 46), (39, 201, 63))):
        cx = dot_x + idx * dot_step
        cy = title_h // 2
        draw.ellipse((cx - dot_radius, cy - dot_radius, cx + dot_radius, cy + dot_radius), fill=color)
    draw.text((title_x, title_h // 2), title, font=title_font, fill=(214, 219, 222), anchor="lm")

    x0 = pad
    code_x = x0 + number_width + gap
    top = title_h + pad
    line_no_color = (117, 121, 126)
    baseline_offset = int(font_size * 1.18) * scale
    for row, line in enumerate(lines):
        baseline = top + row * line_h + baseline_offset
        number = str(row + 1)
        draw.text((x0 + number_width, baseline), number, font=mono_small, fill=line_no_color, anchor="rs")
        x = code_x
        for text, font, color in line_runs[row]:
            if text.strip():
                draw.text((x, baseline), text, font=font, fill=color, anchor="ls")
            x += int(draw.textlength(text, font=font))

    if scale != 1:
        image = image.resize((width // scale, height // scale), Image.Resampling.LANCZOS)
    output.parent.mkdir(parents=True, exist_ok=True)
    image.save(output, format="PNG", optimize=True)
    return output