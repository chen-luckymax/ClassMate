"""Build dense transparent animation clips for the xiaoye rig pet.

Each source clip is an AI-generated 4s studio-green-screen video in
``artwork/xiaoye/clips/{action}.mp4``.  This script:

1. keys out the green backdrop (per-frame, border-connected, spill-suppressed),
2. keeps the largest character component for a stable per-clip transform
   (shared by every frame so jumps/kicks keep their real displacement),
3. scales the character to the 512 rig canvas on the shared foot baseline,
4. packs 96 frames @ 24 fps (4.0 s) into a 10-column 256px tile atlas
   ``assets/pet/skins/xiaoye-rig/clips/{action}.webp``,
5. writes the ``clips`` table into ``rig.json``.

The runtime plays these clips at 24 fps with an idle cross-fade, like the
short transparent action videos used by dsh-pet / 大肥鱼.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT / "artwork" / "xiaoye" / "clips"
SKIN_DIR = ROOT / "assets" / "pet" / "skins" / "xiaoye-rig"
CLIP_DIR = SKIN_DIR / "clips"

FPS = 24
FRAMES = 96          # 4.0 seconds
TILE = 256           # one half-res 512 canvas tile
COLS = 10
SHEET_CANVAS = 512
TARGET_CHAR_H = 462  # main-character height on the 512 canvas (matches idle rig)
FOOT_Y = 489
CENTER_X = 256
MIN_COMPONENT_AREA = 60

CLIP_NAMES = (
    "wave", "happy", "dance", "wiggle", "kick", "ball",
    "stretch", "eat", "read", "icecream", "think", "shy",
)


def _key_green(frame: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return (soft alpha 0..1, clean binary foreground) for a green-screen frame."""
    hh, ww = frame.shape[:2]
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    b, g, r = (frame[..., i].astype(np.int16) for i in range(3))
    border_h = np.concatenate([h[0, :], h[-1, :], h[:, 0], h[:, -1]])
    h0 = float(np.median(border_h))
    if h0 >= 64:
        # Muted teal-green backdrop: key tightly around the border hue so the
        # character's teal ribbons (hue ~80+) stay intact.
        cand = (h >= h0 - 4.5) & (h <= h0 + 4.5) & (s >= 25) & (v >= 55) & (g > r + 10) & (g > b + 15)
    else:
        cand = (h >= 42) & (h <= 70) & (s >= 15) & (v >= 45) & (g > r + 8) & (g > b + 8)
    ys_grid = np.arange(hh)[:, None]
    shadow = (
        (ys_grid > int(hh * 0.86))
        & (h >= 40) & (h <= 76) & (s >= 25) & (v >= 45)
        & (g > r + 8) & (g > b + 6)
    )
    cand = (cand | shadow).astype(np.uint8)
    # Pad with a 1px border of candidate so one flood fill removes every
    # background region connected to the frame edge, while green paint inside
    # props (ball stripe, bow, feather) stays enclosed as foreground.
    padded = cv2.copyMakeBorder(cand, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=1)
    cv2.floodFill(padded, np.zeros((hh + 4, ww + 4), np.uint8), (0, 0), 2)
    bg = (padded[1:-1, 1:-1] == 2).astype(np.uint8)
    bg = cv2.dilate(bg, np.ones((5, 5), np.uint8), iterations=1)
    bg = cv2.morphologyEx(bg, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
    fg = (1 - bg).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(fg, 8)
    clean = np.zeros_like(fg)
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_AREA] >= MIN_COMPONENT_AREA:
            clean[labels == i] = 1
    alpha = cv2.GaussianBlur(clean.astype(np.float32), (0, 0), 1.05)
    return np.clip(alpha, 0, 1), clean


def _rgba_from_frame(frame: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    """Straight RGBA uint8 with green-spill suppression (BGR in, RGBA out)."""
    bgr = frame.astype(np.float32)
    g = bgr[..., 1]
    rb = (bgr[..., 0] + bgr[..., 2]) * 0.5
    spill = np.clip((g - rb) / 60.0, 0.0, 1.0)
    bgr[..., 1] -= 0.55 * (g - rb) * spill
    out = np.concatenate([np.clip(bgr, 0, 255), (alpha[..., None] * 255.0)], axis=2).astype(np.uint8)
    return cv2.cvtColor(out, cv2.COLOR_BGRA2RGBA)


def _read_frames(path: Path) -> list[np.ndarray]:
    cap = cv2.VideoCapture(str(path))
    frames: list[np.ndarray] = []
    while len(frames) < FRAMES:
        ok, frame = cap.read()
        if not ok:
            break
        frames.append(frame)
    cap.release()
    if len(frames) < FRAMES:
        raise SystemExit(f"{path.name}: only {len(frames)} frames, need {FRAMES}")
    return frames[:FRAMES]


def _measure_transform(rgba_frames: list[np.ndarray], alphas: list[np.ndarray]) -> tuple[float, float, float]:
    """Use the main character component across sampled frames for one shared transform."""
    centers: list[float] = []
    bottoms: list[float] = []
    heights: list[float] = []
    for i in range(0, len(rgba_frames), 6):
        clean = (alphas[i] > 0.5).astype(np.uint8)
        n, labels, stats, _ = cv2.connectedComponentsWithStats(clean, 8)
        if n <= 1:
            continue
        best = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        x, y, w, h, _area = stats[best]
        centers.append(x + w * 0.5)
        bottoms.append(y + h)
        heights.append(float(h))
    if not heights:
        raise SystemExit("clip has no foreground character")
    min_top = float(rgba_frames[0].shape[0])
    for alpha in alphas:
        ys = np.where(alpha > 0.5)[0]
        if len(ys):
            min_top = min(min_top, float(ys.min()))
    cx = float(np.median(centers))
    by = float(np.percentile(bottoms, 80))
    char_h = float(np.median(heights))
    scale = TARGET_CHAR_H / max(1.0, char_h)
    # Keep flying props / jump peaks inside the canvas (8px top margin);
    # clips with tall motion scale down only as much as needed.
    cap = (FOOT_Y - 8.0) / max(1.0, by - min_top)
    scale = min(scale, cap)
    return cx, by, scale


def _compose_canvas(rgba: np.ndarray, cx: float, by: float, scale: float) -> np.ndarray:
    """Scale and place one straight-RGBA frame on the 512 rig canvas (premultiplied math)."""
    rgb = rgba[..., :3].astype(np.float32) / 255.0
    a = rgba[..., 3].astype(np.float32) / 255.0
    prem = rgb * a[..., None]
    new_w = max(1, int(round(rgba.shape[1] * scale)))
    new_h = max(1, int(round(rgba.shape[0] * scale)))
    prem_s = cv2.resize(prem, (new_w, new_h), interpolation=cv2.INTER_AREA)
    a_s = cv2.resize(a, (new_w, new_h), interpolation=cv2.INTER_AREA)
    ox = int(round(CENTER_X - cx * scale))
    oy = int(round(FOOT_Y - by * scale))
    canvas_prem = np.zeros((SHEET_CANVAS, SHEET_CANVAS, 3), np.float32)
    canvas_a = np.zeros((SHEET_CANVAS, SHEET_CANVAS), np.float32)
    sx0, sy0 = max(0, -ox), max(0, -oy)
    dx0, dy0 = max(0, ox), max(0, oy)
    w = min(new_w - sx0, SHEET_CANVAS - dx0)
    h = min(new_h - sy0, SHEET_CANVAS - dy0)
    if w <= 0 or h <= 0:
        return np.zeros((SHEET_CANVAS, SHEET_CANVAS, 4), np.uint8)
    canvas_prem[dy0:dy0 + h, dx0:dx0 + w] = prem_s[sy0:sy0 + h, sx0:sx0 + w]
    canvas_a[dy0:dy0 + h, dx0:dx0 + w] = a_s[sy0:sy0 + h, sx0:sx0 + w]
    # downscale 512 -> 256 tile, keep premultiplied while resizing
    t_prem = cv2.resize(canvas_prem, (TILE, TILE), interpolation=cv2.INTER_AREA)
    t_a = cv2.resize(canvas_a, (TILE, TILE), interpolation=cv2.INTER_AREA)
    safe_a = np.where(t_a > 1e-4, t_a, 1.0)[..., None]
    straight = np.clip(t_prem / safe_a, 0.0, 1.0)
    out = np.concatenate([straight, t_a[..., None]], axis=2)
    return np.round(out * 255.0).astype(np.uint8)


def _build_one(name: str) -> dict:
    src = SRC_DIR / f"{name}.mp4"
    if not src.exists():
        raise SystemExit(f"missing source clip: {src}")
    frames = _read_frames(src)
    alphas: list[np.ndarray] = []
    rgba_frames: list[np.ndarray] = []
    for frame in frames:
        alpha, _clean = _key_green(frame)
        alphas.append(alpha)
        rgba_frames.append(_rgba_from_frame(frame, alpha))
    cx, by, scale = _measure_transform(rgba_frames, alphas)
    tiles = [_compose_canvas(rgba, cx, by, scale) for rgba in rgba_frames]
    rows = int(math.ceil(FRAMES / COLS))
    sheet = np.zeros((rows * TILE, COLS * TILE, 4), np.uint8)
    for idx, tile in enumerate(tiles):
        r, c = divmod(idx, COLS)
        sheet[r * TILE:(r + 1) * TILE, c * TILE:(c + 1) * TILE] = tile
    CLIP_DIR.mkdir(parents=True, exist_ok=True)
    out_path = CLIP_DIR / f"{name}.webp"
    Image.fromarray(sheet, mode="RGBA").save(out_path, "WEBP", quality=82, method=4)
    print(f"{name}: {out_path.stat().st_size // 1024} KB, scale={scale:.3f}, cx={cx:.1f}, by={by:.1f}")
    return {
        "sheet": f"clips/{name}.webp",
        "frames": FRAMES,
        "fps": FPS,
        "cols": COLS,
        "rows": rows,
        "tile": TILE,
        "canvas": SHEET_CANVAS,
        "duration": round(FRAMES / FPS, 4),
    }


def main(argv: list[str]) -> int:
    only = set(argv[1:])
    rig_path = SKIN_DIR / "rig.json"
    rig = json.loads(rig_path.read_text(encoding="utf-8"))
    clips = dict(rig.get("clips") or {})
    for name in CLIP_NAMES:
        if only and name not in only:
            continue
        clips[name] = _build_one(name)
    rig["clips"] = clips
    rig_path.write_text(json.dumps(rig, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    skin_path = SKIN_DIR / "skin.json"
    skin = json.loads(skin_path.read_text(encoding="utf-8"))
    skin["version"] = "1.6"
    skin["description"] = (
        "同源切层 Q 版小页（D 版）：静止/睡觉/嘟嘴用分层木偶；挥手/开心/跳舞/扭一扭/"
        "踢毽子/抛接球/伸懒腰/干饭/看书/冰激凌/思考/害羞播放 24fps 透明连续动作片段"
        "（灵感参考大肥鱼的透明短视频动作链），落地有跟脚阴影和淡入淡出，可随时切回默认小页。"
    )
    skin_path.write_text(json.dumps(skin, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"clips written: {len(clips)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
