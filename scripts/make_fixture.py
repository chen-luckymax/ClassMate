from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from classmate.utils import imread_unicode


def _font(size: int) -> ImageFont.FreeTypeFont:
    candidates = [r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\segoeui.ttf"]
    for path in candidates:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def make_fixture(out_dir: str | Path, duration: int = 24, fps: int = 1) -> dict[str, str]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    frames = out_dir / "frames"
    frames.mkdir(exist_ok=True)
    slides = [
        ("Go 数组：先看下标", ["a := [3]int{1, 2, 3}", "fmt.Println(a[0])", "下标从 0 开始"]),
        ("数组越界", ["a := [3]int{1, 2, 3}", "fmt.Println(a[3])", "panic: index out of range"]),
        ("Go 和 Python 的区别", ["Go 数组长度固定", "Python list 可以 append", "所以 Go 赋值会复制整个数组"]),
        ("试一试", ["把 a[0] 改成 9", "再打印整个数组", "观察原数组和新数组"]),
    ]
    seconds_per = max(2, duration // len(slides))
    total = seconds_per * len(slides)
    for i in range(total * fps):
        slide = slides[min(len(slides) - 1, i // (seconds_per * fps))]
        img = Image.new("RGB", (960, 540), "#f7f2e8")
        d = ImageDraw.Draw(img)
        d.rectangle((28, 28, 932, 512), outline="#c74b2d", width=3)
        d.text((64, 66), slide[0], fill="#18201e", font=_font(46))
        y = 160
        for line in slide[1]:
            d.rectangle((64, y - 8, 896, y + 44), fill="#17211f" if "panic" not in line else "#3a1714")
            d.text((82, y), line, fill="#edf5ef", font=_font(30))
            y += 72
        d.text((64, 478), f"ClassMate synthetic fixture  {i // fps:02d}s", fill="#6d7771", font=_font(20))
        img.save(frames / f"frame_{i:04d}.png")
    video = out_dir / "fixture.mp4"
    try:
        import imageio_ffmpeg

        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        subprocess.run(
            [ffmpeg, "-hide_banner", "-y", "-framerate", str(fps), "-i", str(frames / "frame_%04d.png"), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(fps), str(video)],
            check=True,
            capture_output=True,
        )
    except Exception:
        import cv2

        first = imread_unicode(frames / "frame_0000.png")
        if first is None:
            raise
        h, w = first.shape[:2]
        writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
        try:
            for i in range(total * fps):
                writer.write(imread_unicode(frames / f"frame_{i:04d}.png"))
        finally:
            writer.release()
    srt = out_dir / "fixture.srt"
    cues = [
        "这一节讲 Go 数组的下标，数组从 0 开始，a[0] 是第一个元素。",
        "访问 a[3] 会越界，运行时报 panic: index out of range。",
        "Go 数组长度固定，和 Python list 不一样；赋值会复制整个数组。",
        "练习：把 a[0] 改成 9，再打印整个数组，观察结果。",
    ]
    lines = []
    for i, text in enumerate(cues):
        start = i * seconds_per
        end = (i + 1) * seconds_per
        def ts(sec: int) -> str:
            return f"00:00:{sec:02d},000"
        lines += [str(i + 1), f"{ts(start)} --> {ts(end)}", text, ""]
    srt.write_text("\n".join(lines), encoding="utf-8")
    return {"video": str(video), "subtitle": str(srt), "duration": str(total)}


if __name__ == "__main__":
    print(json.dumps(make_fixture(Path(__file__).resolve().parent.parent / "artifacts" / "fixture"), ensure_ascii=False, indent=2))
