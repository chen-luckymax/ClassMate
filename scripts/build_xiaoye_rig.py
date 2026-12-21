"""Build the ``xiaoye-rig`` desktop-pet skin from the approved trial artwork.

Every body layer comes from ONE high-resolution painting
(``artwork/xiaoye/trial_front.png``) so outlines, lighting, colors and
proportions stay pixel-identical:

    ribbons -> skirt -> legs -> torso -> head -> face patch -> blink -> arms -> fx

The torso, skirt and both legs are cut along real seams; the two arm layers stay
at rest for breathing only (never large rigid rotations that would expose a cut
seam).  Actions with raised arms or props use whole-body pose sprites extracted
from the matching expression/action trial sheets (surprised / wink / yawn /
wave / dance / kick / read / stretch / cheer / eat / ball / icecream / think /
listen / shy), so silhouette and linework stay consistent with the front paint.

Expression patches only replace the eye and mouth features of the trial face;
the old painted chin contour is deliberately excluded so no double-chin line
can appear.  Blinking is a real eyelid patch, never a face swap.
"""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "artwork" / "xiaoye" / "trial_front.png"
FACE_SRC = ROOT / "artwork" / "xiaoye" / "face_sources"
OUT = ROOT / "assets" / "pet" / "skins" / "xiaoye-rig"

CANVAS = 512
TOP_MARGIN = 8.0
FOOT_Y = 489.0  # matches FOOT_ANCHOR_Y=0.955 on a 512 canvas

# Landmarks measured on trial_front.png (1330x1773 source pixels).
SRC_LEFT_EYE = (522.0, 715.0)
SRC_RIGHT_EYE = (795.0, 708.0)
SRC_MOUTH = (650.0, 818.0)
SRC_BROW_Y = 620.0
SRC_BLUSH_LEFT = (478.0, 782.0)
SRC_BLUSH_RIGHT = (830.0, 782.0)
SRC_EYE_RX = 62.0
SRC_EYE_RY = 62.0
SRC_NECK = (645.0, 902.0)
SRC_RIBBON_LEFT_ROOT = (424.0, 938.0)
SRC_RIBBON_RIGHT_ROOT = (916.0, 924.0)

# Anchors of the previous painted expression heads (512 canvas).
OLD_LEFT_EYE = (211.0, 188.0)
OLD_RIGHT_EYE = (304.0, 188.0)
OLD_MOUTH = (257.0, 222.0)

EXPRESSIONS = (
    "happy", "surprised", "wink", "sleep", "think",
    "eat", "shy", "pout", "listen", "yawn",
)
GAZE_DIRS = ("n", "ne", "e", "se", "s", "sw", "w", "nw")

# Seam polygons in 512-canvas coordinates, measured on the trial front paint.
ARM_LEFT_POLY = [(200, 268), (185, 280), (169, 298), (157, 316), (150, 334), (147, 350), (149, 366), (158, 378), (171, 383), (185, 375), (197, 362), (204, 346), (207, 328), (206, 306), (204, 286)]
ARM_RIGHT_POLY = [(316, 268), (332, 279), (347, 295), (358, 313), (366, 331), (373, 350), (376, 368), (370, 384), (355, 390), (339, 385), (326, 376), (317, 360), (311, 342), (310, 321), (311, 298)]
SKIRT_POLY = [(214, 306), (300, 306), (314, 322), (324, 342), (331, 362), (336, 380), (331, 393), (308, 400), (280, 404), (250, 405), (220, 403), (196, 398), (183, 390), (187, 370), (196, 350), (204, 330)]
LEG_LEFT_POLY = [(194, 402), (260, 402), (260, 416), (257, 440), (256, 470), (253, 492), (198, 492), (184, 482), (180, 462), (187, 438), (193, 420)]
LEG_RIGHT_POLY = [(258, 402), (322, 402), (327, 416), (331, 438), (335, 462), (333, 482), (320, 492), (261, 492), (258, 470), (257, 440), (258, 416)]
# Cardigan front panels that hang over the skirt and must stay on the torso.
PANEL_LEFT_POLY = [(186, 294), (234, 300), (236, 384), (186, 384)]
PANEL_RIGHT_POLY = [(286, 300), (334, 294), (334, 384), (286, 384)]
# Complete torso silhouette including the inner shoulder overlap under the arms.
TORSO_POLY = [(214, 242), (298, 242), (308, 264), (330, 278), (334, 300), (334, 386), (184, 386), (186, 300), (192, 276), (210, 262)]

# Canvas-space pivots.
PIVOT_ARM_LEFT = (201.0, 284.0)
PIVOT_ARM_RIGHT = (316.0, 284.0)
PIVOT_SKIRT = (258.0, 326.0)
PIVOT_LEG_LEFT = (232.0, 397.0)
PIVOT_LEG_RIGHT = (286.0, 397.0)

# Extra full-charge poses from the expression/action trial sheets.  Poses with
# arms raised or props are drawn by the same artist pipeline as the neutral
# figure, so the runtime swaps a complete pose instead of rotating a cut sleeve.
POSE_SOURCES: dict[str, tuple[str, tuple[int, int, int, int], bool]] = {
    "surprised": ("trial_expr.png", (768, 0, 1536, 768), False),
    "wink": ("trial_expr.png", (0, 768, 768, 1536), False),
    "yawn": ("trial_expr.png", (768, 768, 1536, 1536), False),
    "kick": ("trial_actions.png", (0, 768, 768, 1536), True),
    "read": ("trial_actions.png", (768, 768, 1536, 1536), False),
    "stretch": ("trial_actions2.png", (0, 0, 768, 768), False),
    "cheer": ("trial_actions2.png", (768, 0, 1536, 768), False),
    "eat": ("trial_actions2.png", (0, 768, 768, 1536), False),
    "ball": ("trial_actions2.png", (768, 768, 1536, 1536), False),
    "icecream": ("trial_actions3.png", (0, 0, 768, 768), False),
    "think": ("trial_actions3.png", (768, 0, 1536, 768), False),
    "listen": ("trial_actions3.png", (0, 768, 768, 1536), False),
    "shy": ("trial_actions3.png", (768, 768, 1536, 1536), False),
}
# Four-frame same-character sequences for actions whose hands/feet must really
# move: wave (arm tilt / height) and dance (alternating limbs).  Every cell is
# cropped with one shared scale so the character does not pulse in size.
_SEQ_CELLS = (
    (0, 0, 768, 768),
    (768, 0, 1536, 768),
    (0, 768, 768, 1536),
    (768, 768, 1536, 1536),
)
POSE_SEQUENCES: dict[str, tuple[str, bool]] = {
    "wave": ("trial_wave_seq.png", False),
    "dance": ("trial_dance_seq.png", False),
}

# Mouth patch half-sizes (rx, ry, y offset); kept tight so the old painted
# chin shadow can never leak into the trial face.
MOUTH_SHAPES = {
    "happy": (31.0, 18.0, 1.0),
    "yawn": (31.0, 17.0, 0.5),
    "surprised": (24.0, 15.0, 1.0),
    "eat": (26.0, 14.0, 1.0),
    "pout": (24.0, 13.0, 1.0),
    "shy": (24.0, 10.5, 1.0),
    "listen": (24.0, 10.5, 1.0),
    "think": (24.0, 10.5, 1.0),
    "wink": (24.0, 10.5, 1.0),
    "sleep": (24.0, 10.5, 1.0),
}


def _ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def _largest_component(mask: np.ndarray) -> np.ndarray:
    n, labels, stats, _cent = cv2.connectedComponentsWithStats(mask.astype(np.uint8), 8)
    if n <= 1:
        return mask.astype(bool)
    idx = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    return labels == idx


def _remove_bg_pockets(rgb: np.ndarray, fg: np.ndarray, seeds_xy: list[tuple[int, int]]) -> np.ndarray:
    """Clear opaque background pockets (between legs/arms) trapped inside the cutout."""
    bg = rgb[24, 24].astype(np.int16)
    diff = np.abs(rgb.astype(np.int16) - bg[None, None, :]).max(axis=2)
    similar = (diff < 30).astype(np.uint8)
    n, labels = cv2.connectedComponents(similar, 8)
    out = fg.copy()
    for sx, sy in seeds_xy:
        if 0 <= sy < out.shape[0] and 0 <= sx < out.shape[1]:
            lab = int(labels[sy, sx])
            if lab > 0:
                out[labels == lab] = False
    return out


def cutout_trial(rgb: np.ndarray, seeds_xy: list[tuple[int, int]] | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (decontaminated rgb float, alpha float 0..1, clean fg bool)."""
    h, w = rgb.shape[:2]
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    rect = (90, 128, 1106, 1574)
    mask = np.zeros((h, w), np.uint8)
    bgd = np.zeros((1, 65), np.float64)
    fgd = np.zeros((1, 65), np.float64)
    cv2.grabCut(bgr, mask, rect, bgd, fgd, 6, cv2.GC_INIT_WITH_RECT)
    fg = np.where((mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD), 1, 0).astype(np.uint8)

    # Remove the painted floor shadow under the shoes (warm beige, no outline).
    r, g, b = (rgb[..., i].astype(int) for i in range(3))
    yy = np.arange(h)[:, None]
    shadow = (yy >= 1565) & (r > 175) & (g > 160) & (b > 145) & ((r - g) < 55) & ((g - b) < 45)
    fg[shadow] = 0
    fg = _largest_component(fg.astype(bool))
    if seeds_xy:
        fg = _remove_bg_pockets(rgb, fg, seeds_xy)

    # Fill tiny pinholes inside the silhouette but keep real negative space
    # (between legs, hair loops) open: only fill components smaller than 12 px.
    inv = (~fg).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(inv, 8)
    for i in range(1, n):
        x, y, cw, ch, area = stats[i]
        if area < 12 or x == 0 or y == 0 or x + cw >= w or y + ch >= h:
            continue
        fg[labels == i] = 1

    fg_u8 = fg.astype(np.uint8) * 255
    solid = cv2.erode(fg_u8, np.ones((3, 3), np.uint8), iterations=1)
    edge_band = (fg.astype(bool) & (solid == 0)).astype(np.uint8) * 255
    rgb_clean = cv2.inpaint(rgb, edge_band, 3, cv2.INPAINT_TELEA)
    rgb_edge = rgb.astype(np.float32).copy()
    mid = edge_band > 0
    rgb_edge[mid] = rgb_clean[mid]
    alpha = cv2.GaussianBlur(fg.astype(np.float32), (0, 0), 1.05)
    alpha[alpha < 0.02] = 0.0
    return rgb_edge, alpha, fg


def _warp_layer(rgb_edge: np.ndarray, alpha: np.ndarray, geom: tuple[float, float, float, float]) -> np.ndarray:
    scale, cx, top, _ = geom
    m = np.float32([[scale, 0.0, CANVAS * 0.5 - cx * scale], [0.0, scale, TOP_MARGIN - top * scale]])
    prem = rgb_edge * alpha[..., None]
    prem_s = cv2.warpAffine(prem, m, (CANVAS, CANVAS), flags=cv2.INTER_AREA)
    alpha_s = cv2.warpAffine(alpha, m, (CANVAS, CANVAS), flags=cv2.INTER_AREA)
    # A gentle unsharp mask restores outline crispness after the 3x downscale.
    blur = cv2.GaussianBlur(prem_s, (0, 0), 1.0)
    prem_s = np.clip(prem_s + 0.18 * (prem_s - blur), 0.0, 255.0)
    rgba = np.zeros((CANVAS, CANVAS, 4), np.float32)
    nz = alpha_s > 0.003
    rgba[..., 3] = np.clip(alpha_s, 0.0, 1.0)
    rgba[nz, :3] = np.clip(prem_s[nz] / alpha_s[nz][:, None], 0.0, 255.0)
    return rgba


def _save_rgba(path: Path, rgba: np.ndarray) -> None:
    _ensure_dir(path.parent)
    out = np.zeros(rgba.shape, np.uint8)
    out[..., :3] = np.clip(rgba[..., :3] + 0.5, 0, 255).astype(np.uint8)
    out[..., 3] = np.clip(rgba[..., 3] * 255.0 + 0.5, 0, 255).astype(np.uint8)
    out[out[..., 3] == 0, :3] = 0
    Image.fromarray(out, "RGBA").save(path, optimize=True)


def _ellipse_mask(shape: tuple[int, int], center: tuple[float, float], rx: float, ry: float) -> np.ndarray:
    h, w = shape
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    return (((xx - center[0]) / rx) ** 2 + ((yy - center[1]) / ry) ** 2 <= 1.0).astype(np.float32)


def _poly_mask(shape: tuple[int, int], points: list[tuple[float, float]]) -> np.ndarray:
    h, w = shape
    out = np.zeros((h, w), np.uint8)
    cv2.fillPoly(out, [np.int32(np.round(points))], 1)
    return out


def _build_patches(
    head_rgba: np.ndarray,
    face: dict[str, object],
    out_dir: Path,
) -> None:
    """Align old painted expression features to the trial face, no old chin line."""
    left = np.array(face["left_eye"], np.float32)
    right = np.array(face["right_eye"], np.float32)
    mouth = np.array(face["mouth"], np.float32)
    old_pts = np.float32([OLD_LEFT_EYE, OLD_RIGHT_EYE, OLD_MOUTH])
    new_pts = np.float32([left, right, mouth])
    affine = cv2.getAffineTransform(old_pts, new_pts)

    eye_rx = max(24.0, float(face["eye_rx"]) + 8.5)
    eye_ry = max(22.0, float(face["eye_ry"]) + 5.5)
    eyes_mask = np.maximum(
        _ellipse_mask((CANVAS, CANVAS), tuple(left), eye_rx, eye_ry),
        _ellipse_mask((CANVAS, CANVAS), tuple(right), eye_rx, eye_ry),
    )

    def warp_source(name: str) -> np.ndarray:
        src = np.array(Image.open(FACE_SRC / f"{name}.png").convert("RGBA"), np.float32)
        prem = src.copy()
        prem[..., :3] *= prem[..., 3:4] / 255.0
        warped = cv2.warpAffine(
            prem, affine, (CANVAS, CANVAS),
            flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0),
        )
        a = np.clip(warped[..., 3:4] / 255.0, 0.0, 1.0)
        out = np.zeros_like(warped)
        nz = a[..., 0] > 0.002
        out[nz, :3] = np.clip(warped[nz, :3] / np.maximum(a[nz], 1e-4), 0.0, 255.0)
        out[..., 3] = a[..., 0] * 255.0
        return out

    trial_rgb = head_rgba[..., :3]
    for name in EXPRESSIONS:
        if not (FACE_SRC / f"{name}.png").is_file():
            continue
        src_rgba = warp_source(name)
        rx, ry, y_off = MOUTH_SHAPES.get(name, (25.0, 14.0, 1.0))
        mouth_region = _ellipse_mask(
            (CANVAS, CANVAS), (float(mouth[0]), float(mouth[1]) + y_off), rx, ry,
        )
        mouth_mask = cv2.GaussianBlur(mouth_region, (0, 0), 1.9)
        # Keep only eye and mouth features; the tight mouth ellipse ends above
        # the old painted chin contour so no double-chin shadow can leak in.
        eye_feather = cv2.GaussianBlur(eyes_mask, (0, 0), 2.2)
        full_mask = np.clip(np.maximum(eye_feather, mouth_mask), 0.0, 1.0)
        a = (src_rgba[..., 3] / 255.0) * full_mask
        rgba = np.zeros((CANVAS, CANVAS, 4), np.float32)
        rgba[..., :3] = src_rgba[..., :3]
        rgba[..., 3] = a
        _save_rgba(out_dir / f"{name}.png", rgba)

    sleep_rgba = warp_source("sleep")
    blink_mask = cv2.GaussianBlur(eyes_mask, (0, 0), 1.8)
    a = (sleep_rgba[..., 3] / 255.0) * blink_mask
    blink = np.zeros((CANVAS, CANVAS, 4), np.float32)
    blink[..., :3] = sleep_rgba[..., :3]
    blink[..., 3] = a
    _save_rgba(out_dir / "blink.png", blink)


def _gaze_variant(head: np.ndarray, face: dict[str, object], dx: int, dy: int) -> np.ndarray:
    left = face["left_eye"]
    right = face["right_eye"]
    rx = float(face["eye_rx"]) * 1.04
    ry = float(face["eye_ry"]) * 1.04
    h, w = head.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    weight = np.zeros((h, w), np.float32)
    for ex, ey in (left, right):
        r2 = ((xx - ex) / rx) ** 2 + ((yy - ey) / ry) ** 2
        wgt = np.clip(1.0 - r2, 0.0, 1.0) ** 1.5
        weight = np.maximum(weight, wgt)
    shift_x = float(dx) * 6.0
    shift_y = float(dy) * 3.2
    map_x = (xx - shift_x * weight).astype(np.float32)
    map_y = (yy - shift_y * weight).astype(np.float32)
    prem = head.copy()
    prem[..., :3] *= prem[..., 3:4]
    warped = cv2.remap(
        prem, map_x, map_y, cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0),
    )
    a = np.clip(warped[..., 3:4], 0.0, 1.0)
    out = np.zeros_like(warped)
    nz = a[..., 0] > 0.002
    out[nz, :3] = np.clip(warped[nz, :3] / np.maximum(a[nz], 1e-4), 0.0, 255.0)
    out[..., 3] = a[..., 0]
    return out


def _cut_pose_cell(
    cell: np.ndarray, keep_extras: bool
) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """Cut one painted cell from its warm paper background; returns (rgb, alpha, main mask)."""
    h, w = cell.shape[:2]
    bgr = cv2.cvtColor(cell, cv2.COLOR_RGB2BGR)
    mask = np.zeros((h, w), np.uint8)
    bgd = np.zeros((1, 65), np.float64)
    fgd = np.zeros((1, 65), np.float64)
    cv2.grabCut(bgr, mask, (18, 18, w - 36, h - 36), bgd, fgd, 5, cv2.GC_INIT_WITH_RECT)
    fg = np.where((mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD), 1, 0).astype(np.uint8)
    r, g, b = (cell[..., i].astype(int) for i in range(3))
    yy = np.arange(h)[:, None]
    # Remove painted floor shadow and any detached accent marks.
    shadow = (yy >= int(h * 0.86)) & (r > 172) & (g > 156) & (b > 140) & ((r - g) < 58) & ((g - b) < 48)
    fg[shadow] = 0
    main = _largest_component(fg.astype(bool))
    if not main.any():
        return None
    fg_keep = main.copy()
    if keep_extras:
        # Kicking keeps the detached shuttlecock but drops tiny specks.
        n, labels, stats, _cent = cv2.connectedComponentsWithStats(fg, 8)
        for idx in range(1, n):
            if stats[idx, cv2.CC_STAT_AREA] >= 1500:
                fg_keep |= labels == idx
    fg_u8 = fg_keep.astype(np.uint8) * 255
    solid = cv2.erode(fg_u8, np.ones((3, 3), np.uint8), iterations=1)
    edge_band = (fg_keep & (solid == 0)).astype(np.uint8) * 255
    rgb_clean = cv2.inpaint(cell, edge_band, 3, cv2.INPAINT_TELEA)
    rgb_edge = cell.astype(np.float32).copy()
    mid = edge_band > 0
    rgb_edge[mid] = rgb_clean[mid]
    alpha = cv2.GaussianBlur(fg_keep.astype(np.float32), (0, 0), 1.0)
    alpha[alpha < 0.02] = 0.0
    return rgb_edge, alpha, main


def _save_pose_sprite(
    out_dir: Path,
    rel: str,
    rgb_edge: np.ndarray,
    alpha: np.ndarray,
    main: np.ndarray,
    scale: float,
) -> None:
    ys, xs = np.where(main)
    bx0, bx1, by1 = int(xs.min()), int(xs.max()), int(ys.max())
    cx = (bx0 + bx1) / 2.0
    m = np.float32([[scale, 0.0, CANVAS * 0.5 - cx * scale], [0.0, scale, FOOT_Y - by1 * scale]])
    prem = rgb_edge * alpha[..., None]
    prem_s = cv2.warpAffine(prem, m, (CANVAS, CANVAS), flags=cv2.INTER_AREA)
    alpha_s = cv2.warpAffine(alpha, m, (CANVAS, CANVAS), flags=cv2.INTER_AREA)
    blur = cv2.GaussianBlur(prem_s, (0, 0), 1.0)
    prem_s = np.clip(prem_s + 0.18 * (prem_s - blur), 0.0, 255.0)
    rgba = np.zeros((CANVAS, CANVAS, 4), np.float32)
    nz = alpha_s > 0.003
    rgba[..., 3] = np.clip(alpha_s, 0.0, 1.0)
    rgba[nz, :3] = np.clip(prem_s[nz] / alpha_s[nz][:, None], 0.0, 255.0)
    _save_rgba(out_dir / rel, rgba)


def _build_pose_sprites(out_dir: Path) -> dict[str, str]:
    """Extract full-body poses and wave/dance frame sequences from trial sheets."""
    sheets: dict[str, np.ndarray] = {}
    poses: dict[str, str] = {}
    target_h = FOOT_Y - TOP_MARGIN

    def cut(sheet_name: str, box: tuple[int, int, int, int], keep_extras: bool):
        sheet = sheets.get(sheet_name)
        if sheet is None:
            path = ROOT / "artwork" / "xiaoye" / sheet_name
            if not path.is_file():
                return None
            sheet = np.array(Image.open(path).convert("RGB"))
            sheets[sheet_name] = sheet
        x0, y0, x1, y1 = box
        return _cut_pose_cell(np.ascontiguousarray(sheet[y0:y1, x0:x1]), keep_extras)

    for name, (sheet_name, box, keep_extras) in POSE_SOURCES.items():
        result = cut(sheet_name, box, keep_extras)
        if result is None:
            continue
        rgb_edge, alpha, main = result
        ys = np.where(main)[0]
        bh = int(ys.max() - ys.min() + 1)
        rel = f"poses/{name}.png"
        _save_pose_sprite(out_dir, rel, rgb_edge, alpha, main, target_h / float(bh))
        poses[name] = rel

    for name, (sheet_name, keep_extras) in POSE_SEQUENCES.items():
        cuts = [c for box in _SEQ_CELLS if (c := cut(sheet_name, box, keep_extras)) is not None]
        if not cuts:
            continue
        max_bh = max(int(np.where(c[2])[0].max() - np.where(c[2])[0].min() + 1) for c in cuts)
        scale = target_h / float(max_bh)
        rels: list[str] = []
        for idx, (rgb_edge, alpha, main) in enumerate(cuts):
            rel = f"poses/{name}_{idx}.png"
            _save_pose_sprite(out_dir, rel, rgb_edge, alpha, main, scale)
            rels.append(rel)
        poses[name] = rels[0]
        for idx, rel in enumerate(rels):
            poses[f"{name}_{idx}"] = rel
    return poses


def build() -> dict[str, object]:
    rgb = np.array(Image.open(SRC).convert("RGB"))
    h, w = rgb.shape[:2]
    rgb_edge, alpha, fg_bool = cutout_trial(rgb)
    fg = alpha > 0.04
    ys, xs = np.where(fg)
    x0, x1, y0, y1 = int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max())
    scale = (FOOT_Y - TOP_MARGIN) / float(y1 - y0)
    cx = (x0 + x1) / 2.0
    geom = (scale, cx, float(y0), 0.0)

    def to_canvas(pt: tuple[float, float]) -> tuple[float, float]:
        return (
            round(CANVAS * 0.5 + (pt[0] - cx) * scale, 2),
            round(TOP_MARGIN + (pt[1] - y0) * scale, 2),
        )

    def to_src(pt: tuple[float, float]) -> tuple[float, float]:
        return (
            (pt[0] - CANVAS * 0.5) / scale + cx,
            (pt[1] - TOP_MARGIN) / scale + y0,
        )

    # Clear the opaque cream pocket between the legs before cutting layers.
    gap_seed_a = tuple(int(round(v)) for v in to_src((261.0, 430.0)))
    gap_seed_b = tuple(int(round(v)) for v in to_src((261.0, 455.0)))
    rgb_edge, alpha, fg_bool = cutout_trial(rgb, seeds_xy=[gap_seed_a, gap_seed_b])
    fg = alpha > 0.04
    ys, xs = np.where(fg)
    x0, x1, y0, y1 = int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max())
    scale = (FOOT_Y - TOP_MARGIN) / float(y1 - y0)
    cx = (x0 + x1) / 2.0
    geom = (scale, cx, float(y0), 0.0)

    face = {
        "left_eye": list(to_canvas(SRC_LEFT_EYE)),
        "right_eye": list(to_canvas(SRC_RIGHT_EYE)),
        "eye_rx": round(SRC_EYE_RX * scale, 2),
        "eye_ry": round(SRC_EYE_RY * scale, 2),
        "brow_y": round(to_canvas((0.0, SRC_BROW_Y))[1], 2),
        "mouth": list(to_canvas(SRC_MOUTH)),
        "blush_left": list(to_canvas(SRC_BLUSH_LEFT)),
        "blush_right": list(to_canvas(SRC_BLUSH_RIGHT)),
    }
    head_pivot = [round(CANVAS * 0.5, 2), round(to_canvas(SRC_NECK)[1], 2)]
    body_pivot = [round(CANVAS * 0.5, 2), round(FOOT_Y, 2)]

    # Ribbon masks from saturated ribbon color regions (outline included by dilation).
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    hue, sat, val = (hsv[..., i] for i in range(3))
    yy, xx = np.mgrid[0:h, 0:w]
    teal = ((hue >= 75) & (hue <= 105) & (sat >= 45) & (val >= 40)
            & (xx >= 820) & (xx <= 1230) & (yy >= 860) & (yy <= 1360) & fg_bool)
    coral = (((hue <= 16) | (hue >= 172)) & (sat >= 80) & (val >= 70)
             & (xx >= 80) & (xx <= 480) & (yy >= 930) & (yy <= 1330) & fg_bool)
    m_right = cv2.dilate(_largest_component(teal).astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)), iterations=1)
    m_left = cv2.dilate(_largest_component(coral).astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)), iterations=1)
    m_left = (m_left > 0) & fg_bool
    m_right = (m_right > 0) & fg_bool
    ribbons_mask = m_left | m_right

    # Head/body split: chin at y~888, side hair down to y~930. Body keeps a
    # modest overlap under the head so a small head tilt never opens a gap.
    center_band = (yy < 895) | ((yy < 940) & ((xx < 480) | (xx > 840)))
    head_mask_src = fg_bool & ~ribbons_mask & center_band
    body_mask_src = fg_bool & ~ribbons_mask & (
        (yy >= 890) | ((yy >= 878) & (xx >= 500) & (xx <= 800))
    )

    def src_poly(points: list[tuple[float, float]]) -> np.ndarray:
        return _poly_mask((h, w), [to_src(p) for p in points]).astype(bool)

    arm_left_src = body_mask_src & src_poly(ARM_LEFT_POLY)
    arm_right_src = body_mask_src & src_poly(ARM_RIGHT_POLY)
    skirt_src = body_mask_src & src_poly(SKIRT_POLY)
    leg_left_src = body_mask_src & src_poly(LEG_LEFT_POLY)
    leg_right_src = body_mask_src & src_poly(LEG_RIGHT_POLY)
    panel_left_src = body_mask_src & src_poly(PANEL_LEFT_POLY)
    panel_right_src = body_mask_src & src_poly(PANEL_RIGHT_POLY)
    # Cardigan panels stay complete on the torso (arms simply overlap them), so
    # lifting an arm never reveals a hole in the cardigan.  They are removed
    # from the skirt layer so the skirt can sway independently.
    skirt_src &= ~(panel_left_src | panel_right_src)

    # Torso silhouette already includes the inner shoulder overlap under both
    # arm layers; arms are never subtracted from it, so raising an arm leaves a
    # complete cardigan/shoulder underneath instead of a notch.
    torso_box = src_poly(TORSO_POLY)
    torso_src = body_mask_src & torso_box & ~skirt_src & ~leg_left_src & ~leg_right_src
    # Drop detached specks/loose threads from every sub-layer.
    torso_src = _largest_component(torso_src)
    skirt_src = _largest_component(skirt_src)
    arm_left_src = _largest_component(arm_left_src)
    arm_right_src = _largest_component(arm_right_src)
    leg_left_src = _largest_component(leg_left_src)
    leg_right_src = _largest_component(leg_right_src)

    def layer_from_mask(mask_src: np.ndarray) -> np.ndarray:
        rgba = _warp_layer(rgb_edge, alpha, geom)
        m = np.float32([[scale, 0.0, CANVAS * 0.5 - cx * scale], [0.0, scale, TOP_MARGIN - y0 * scale]])
        m_s = cv2.warpAffine(
            cv2.GaussianBlur(mask_src.astype(np.float32), (0, 0), 0.7),
            m, (CANVAS, CANVAS), flags=cv2.INTER_AREA,
        )
        m_s = np.clip((m_s - 0.15) / 0.7, 0.0, 1.0)
        rgba[..., 3] *= m_s
        return rgba

    _ensure_dir(OUT)
    head_rgba = layer_from_mask(head_mask_src)
    body_rgba = layer_from_mask(body_mask_src)
    torso_rgba = layer_from_mask(torso_src)
    skirt_rgba = layer_from_mask(skirt_src)
    arm_left_rgba = layer_from_mask(arm_left_src)
    arm_right_rgba = layer_from_mask(arm_right_src)
    leg_left_rgba = layer_from_mask(leg_left_src)
    leg_right_rgba = layer_from_mask(leg_right_src)
    left_rgba = layer_from_mask(m_left)
    right_rgba = layer_from_mask(m_right)

    _save_rgba(OUT / "head.png", head_rgba)
    _save_rgba(OUT / "body.png", body_rgba)
    _save_rgba(OUT / "torso.png", torso_rgba)
    _save_rgba(OUT / "skirt.png", skirt_rgba)
    _save_rgba(OUT / "arms" / "left.png", arm_left_rgba)
    _save_rgba(OUT / "arms" / "right.png", arm_right_rgba)
    _save_rgba(OUT / "legs" / "left.png", leg_left_rgba)
    _save_rgba(OUT / "legs" / "right.png", leg_right_rgba)
    _save_rgba(OUT / "ribbons" / "left.png", left_rgba)
    _save_rgba(OUT / "ribbons" / "right.png", right_rgba)

    head_8 = head_rgba.copy()
    head_8[..., 3] *= 255.0
    _build_patches(head_8, face, OUT / "faces")

    gaze_map: dict[str, str] = {}
    for name in GAZE_DIRS:
        dx = 1 if "e" in name else (-1 if "w" in name else 0)
        dy = 1 if "s" in name else (-1 if "n" in name else 0)
        variant = _gaze_variant(head_rgba, face, dx, dy)
        rel = f"heads/gaze_{name}.png"
        _save_rgba(OUT / rel, variant)
        gaze_map[name] = rel

    pose_sprites = _build_pose_sprites(OUT)

    rig = {
        "schema_version": 1,
        "canvas": CANVAS,
        "layers": {
            "body": "body.png",
            "head": "head.png",
            "torso": "torso.png",
            "skirt": "skirt.png",
            "arms": {
                "left": "arms/left.png",
                "right": "arms/right.png",
            },
            "legs": {
                "left": "legs/left.png",
                "right": "legs/right.png",
            },
            "ribbons": {
                "left": "ribbons/left.png",
                "right": "ribbons/right.png",
            },
            "poses": pose_sprites,
            "expressions": {
                "neutral": "head.png",
                **{name: f"faces/{name}.png" for name in EXPRESSIONS},
            },
            "blink": "faces/blink.png",
            "gaze": gaze_map,
        },
        "pivots": {
            "body": body_pivot,
            "head": head_pivot,
            "ribbon_left": list(to_canvas(SRC_RIBBON_LEFT_ROOT)),
            "ribbon_right": list(to_canvas(SRC_RIBBON_RIGHT_ROOT)),
            "arm_left": list(PIVOT_ARM_LEFT),
            "arm_right": list(PIVOT_ARM_RIGHT),
            "skirt": list(PIVOT_SKIRT),
            "leg_left": list(PIVOT_LEG_LEFT),
            "leg_right": list(PIVOT_LEG_RIGHT),
        },
        "face": face,
    }
    (OUT / "rig.json").write_text(json.dumps(rig, ensure_ascii=False, indent=2), encoding="utf-8")

    return _write_stats(
        [x0, y0, x1, y1], scale, face, rig, head_rgba, body_rgba, pose_sprites,
    )


def _write_stats(
    source_bbox: list[int],
    scale: float,
    face: dict[str, object],
    rig: dict[str, object],
    head_rgba: np.ndarray,
    body_rgba: np.ndarray,
    pose_sprites: dict[str, str],
) -> dict[str, object]:
    alpha_out = head_rgba[..., 3] + body_rgba[..., 3] * (1.0 - head_rgba[..., 3])
    full = np.clip(alpha_out, 0.0, 1.0)
    ys2, xs2 = np.where(full > 0.03)
    semi = float(((full > 0.004) & (full < 0.996)).mean() * 100.0)
    stats: dict[str, object] = {
        "source_bbox": source_bbox,
        "scale": round(scale, 5),
        "canvas_bbox": [int(xs2.min()), int(ys2.min()), int(xs2.max()), int(ys2.max())],
        "semi_alpha_pct": round(semi, 2),
        "face": face,
        "pivots": rig["pivots"],
        "pose_sprites": pose_sprites,
    }
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    return stats


if __name__ == "__main__":
    build()