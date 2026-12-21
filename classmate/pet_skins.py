"""Optional desktop-pet skin packs (stage C): contract, validation, fallback.

The default hand-drawn character in ``assets/pet`` is always the baseline and
never modified by a skin. A skin is a drop-in folder under ``assets/pet/skins``
with a ``skin.json`` manifest covering the full expression/beat-frame set on
the same 512px transparent canvas. Missing/invalid packs fall back safely to
baseline, and invalid folders are reported to the skin menu instead of being
silently hidden; the user's preferred skin id lives in ``pet_ui.json`` (``skin``).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .pet_animations import CANVAS_SIZE, IMAGE_FILES

DEFAULT_SKIN_ID = "baseline"
_SKIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
_MAX_FILE_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class SkinInfo:
    id: str
    name: str
    version: str
    author: str
    license: str
    description: str
    root: Path
    images: dict[str, str] = field(default_factory=dict)
    baseline: bool = False


@dataclass(frozen=True)
class SkinIssue:
    folder: str
    errors: tuple[str, ...]


def baseline_skin(asset_dir: Path | str) -> SkinInfo:
    return SkinInfo(
        id=DEFAULT_SKIN_ID,
        name="默认小页",
        version="1",
        author="ClassMate",
        license="自带美术资源",
        description="原始手绘小页，所有皮肤都应保留为可回退的默认。",
        root=Path(asset_dir),
        images=dict(IMAGE_FILES),
        baseline=True,
    )


def _clean_text(value: Any, limit: int = 80) -> str:
    text = str(value or "").strip()
    return text[:limit]


def _safe_image_rel(root: Path, raw: Any) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    candidate = Path(raw.strip())
    if candidate.is_absolute() or candidate.suffix.lower() != ".png":
        return None
    if any(part in {"", ".", ".."} for part in candidate.parts):
        return None
    resolved = (root / candidate).resolve()
    try:
        resolved.relative_to(root.resolve())
    except ValueError:
        return None
    return candidate.as_posix()


def _check_image(path: Path) -> str | None:
    """Return an error string, or None when the sprite passes the asset gate."""
    if not path.is_file():
        return f"缺少图片 {path.name}"
    if path.stat().st_size > _MAX_FILE_BYTES:
        return f"{path.name} 超过 8MB"
    try:
        from PIL import Image

        with Image.open(path) as image:
            if image.size != (CANVAS_SIZE, CANVAS_SIZE):
                return f"{path.name} 不是 {CANVAS_SIZE}x{CANVAS_SIZE}"
            if image.mode not in {"RGBA", "LA", "PA"} and "transparency" not in image.info:
                return f"{path.name} 需要透明背景"
            alpha = image.convert("RGBA").getchannel("A")
            low, high = alpha.getextrema()
            if low > 8 or high < 240:
                return f"{path.name} 缺少透明背景或主体不完整"
    except Exception as exc:  # pragma: no cover - corrupt file path
        return f"{path.name} 无法读取：{exc}"
    return None


def validate_skin_dir(asset_dir: Path | str, skin_dir: Path | str) -> tuple[SkinInfo | None, list[str]]:
    """Validate one skin pack; return (info, []) or (None, errors)."""
    root = Path(asset_dir)
    folder = Path(skin_dir)
    manifest_path = folder / "skin.json"
    if not manifest_path.is_file():
        return None, ["缺少 skin.json"]
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return None, [f"skin.json 解析失败：{exc}"]
    if not isinstance(raw, dict):
        return None, ["skin.json 顶层必须是对象"]
    errors: list[str] = []
    skin_id = _clean_text(raw.get("id"), 40)
    if not _SKIN_ID_RE.fullmatch(skin_id):
        errors.append("id 只能是小写字母/数字/短横线，最长 40")
    if skin_id and folder.name != skin_id:
        errors.append("目录名必须与 id 一致")
    if skin_id == DEFAULT_SKIN_ID:
        errors.append("baseline 为内置保留 id")
    for field_name in ("name", "version", "author", "license"):
        if not _clean_text(raw.get(field_name), 80):
            errors.append(f"缺少 {field_name}")
    merged: dict[str, Any] = {}
    for section in ("poses", "frames", "images"):
        part = raw.get(section)
        if isinstance(part, dict):
            merged.update(part)
    missing = [key for key in IMAGE_FILES if key not in merged]
    extra = [key for key in merged if key not in IMAGE_FILES]
    if missing:
        errors.append("缺少画面：" + "、".join(missing[:8]))
    if extra:
        errors.append("多余画面：" + "、".join(str(key) for key in extra[:8]))
    images: dict[str, str] = {}
    for key in IMAGE_FILES:
        if key not in merged:
            continue
        rel = _safe_image_rel(folder, merged[key])
        if rel is None:
            errors.append(f"{key} 路径不合法")
            continue
        images[key] = rel
    if not errors:
        for key, rel in images.items():
            problem = _check_image(folder / rel)
            if problem:
                errors.append(f"{key}: {problem}")
    if errors:
        return None, errors
    return (
        SkinInfo(
            id=skin_id,
            name=_clean_text(raw.get("name"), 40),
            version=_clean_text(raw.get("version"), 20),
            author=_clean_text(raw.get("author"), 40),
            license=_clean_text(raw.get("license"), 80),
            description=_clean_text(raw.get("description"), 160),
            root=folder,
            images=images,
        ),
        [],
    )


def discover_skins_with_issues(asset_dir: Path | str) -> tuple[list[SkinInfo], list[SkinIssue]]:
    """Return (valid skins, invalid pack diagnostics); baseline comes first."""
    root = Path(asset_dir)
    skins = [baseline_skin(root)]
    issues: list[SkinIssue] = []
    skins_dir = root / "skins"
    if not skins_dir.is_dir():
        return skins, issues
    for folder in sorted(p for p in skins_dir.iterdir() if p.is_dir()):
        info, errors = validate_skin_dir(root, folder)
        if info is not None and not errors:
            skins.append(info)
        else:
            issues.append(SkinIssue(folder=folder.name, errors=tuple(errors) or ("无效皮肤包",)))
    return skins, issues


def discover_skins(asset_dir: Path | str) -> list[SkinInfo]:
    """Baseline first, then valid drop-in packs sorted by id."""
    return discover_skins_with_issues(asset_dir)[0]


def resolve_skin(asset_dir: Path | str, preferred_id: str | None) -> tuple[SkinInfo, bool, str]:
    """Pick preferred skin or fall back to baseline: (skin, fell_back, reason)."""
    root = Path(asset_dir)
    skin_id = _clean_text(preferred_id, 40)
    if not skin_id or skin_id == DEFAULT_SKIN_ID:
        return baseline_skin(root), False, ""
    if not _SKIN_ID_RE.fullmatch(skin_id):
        return baseline_skin(root), True, "invalid_skin_id"
    folder = root / "skins" / skin_id
    if not folder.is_dir():
        return baseline_skin(root), True, "skin_not_found"
    info, errors = validate_skin_dir(root, folder)
    if info is None or errors:
        return baseline_skin(root), True, "; ".join(errors[:2])
    return info, False, ""