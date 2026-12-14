from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT = Path(r"C:\Windows\Fonts\msyh.ttc")
FONT_BOLD = Path(r"C:\Windows\Fonts\msyhbd.ttc")


def _font(path: Path, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(path), size=size)


def compose(
    inputs: list[Path],
    labels: list[str],
    output: Path,
    *,
    title: str = "",
    width: int = 1280,
) -> Path:
    if len(inputs) != len(labels):
        raise ValueError("图片数量与标签数量不一致")
    images = [Image.open(path).convert("RGB") for path in inputs]
    scaled: list[Image.Image] = []
    for image in images:
        height = round(image.height * width / image.width)
        scaled.append(image.resize((width, height), Image.Resampling.LANCZOS))

    pad = 22
    gap = 18
    header_h = 64 if title else 0
    label_h = 50
    total_h = pad + header_h + sum(label_h + image.height + gap for image in scaled) + pad
    canvas = Image.new("RGB", (width + pad * 2, total_h), (242, 238, 229))
    draw = ImageDraw.Draw(canvas)

    title_font = _font(FONT_BOLD, 26)
    label_font = _font(FONT_BOLD, 22)
    small_font = _font(FONT, 17)
    y = pad
    if title:
        draw.rounded_rectangle((pad, y, pad + width, y + header_h - 10), radius=14, fill=(255, 253, 247), outline=(215, 206, 190))
        draw.text((pad + 22, y + (header_h - 10) // 2), title, font=title_font, fill=(31, 39, 36), anchor="lm")
        y += header_h

    for index, (image, label) in enumerate(zip(scaled, labels), start=1):
        draw.rounded_rectangle((pad, y, pad + width, y + label_h + image.height + 12), radius=16, fill=(255, 253, 247), outline=(215, 206, 190))
        draw.ellipse((pad + 18, y + 14, pad + 42, y + 38), fill=(199, 75, 45))
        draw.text((pad + 30, y + 26), str(index), font=small_font, fill=(255, 255, 255), anchor="mm")
        draw.text((pad + 54, y + 26), label, font=label_font, fill=(31, 39, 36), anchor="lm")
        canvas.paste(image, (pad, y + label_h))
        y += label_h + image.height + gap

    output.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output, format="JPEG", quality=92, optimize=True, progressive=True)
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description="把多张过程截图纵向拼成一张，并加步骤标签。")
    parser.add_argument("--output", required=True)
    parser.add_argument("--title", default="")
    parser.add_argument("--label", action="append", default=[])
    parser.add_argument("images", nargs="+")
    args = parser.parse_args()
    images = [Path(item) for item in args.images]
    labels = args.label
    if not labels:
        labels = [f"步骤 {i}" for i in range(1, len(images) + 1)]
    output = compose(images, labels, Path(args.output), title=args.title)
    with Image.open(output) as image:
        result = {"ok": True, "image": str(output.resolve()), "width": image.width, "height": image.height, "bytes": output.stat().st_size}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())