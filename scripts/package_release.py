#!/usr/bin/env python3
"""Build a clean ClassMate release archive without local data or secrets."""
from __future__ import annotations

import json
import re
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from classmate.profile import DEFAULT_PROFILE  # noqa: E402


EXCLUDED_DIRS = {
    ".git",
    ".pytest_cache",
    ".streamlit",
    ".venv",
    "__pycache__",
    "artifacts",
    "data",
    "deliverables",
    "dist",
    "evidence",
    "htmlcov",
    "node_modules",
}
EXCLUDED_NAMES = {
    "$null",
    ".env",
    ".env.local",
    "PROGRESS.md",
    "cookies.txt",
    "learner.json",
    "learner.json.lock",
}
EXCLUDED_SUFFIXES = {".a", ".dll", ".exe", ".log", ".o", ".pdb", ".pyc", ".pyo", ".so", ".tmp"}
EXCLUDED_RELATIVE_PREFIXES = {Path("过程记录/source")}
SECRET_PATTERNS = {
    "OpenAI-style key": re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    "GitHub token": re.compile(r"\b(?:ghp|github_pat)_[A-Za-z0-9_]{20,}\b"),
    "CSGClaw access token": re.compile(r"CSGCLAW_ACCESS_TOKEN\s*=\s*\S+"),
    "configured API key": re.compile(
        r"(?:CLASSMATE_LLM_API_KEY|OPENAI_API_KEY)\s*=\s*(?!your-|\.\.\.|\[REDACTED\]|<)[^\s#]+"
    ),
}


def _safe_destination(path: Path) -> None:
    resolved_root = ROOT.resolve()
    resolved = path.resolve()
    if resolved == resolved_root or resolved_root not in resolved.parents:
        raise RuntimeError(f"refusing to modify path outside project: {resolved}")


def _include_file(path: Path, rel: Path) -> bool:
    if any(part in EXCLUDED_DIRS for part in rel.parts):
        return False
    if any(rel == prefix or prefix in rel.parents for prefix in EXCLUDED_RELATIVE_PREFIXES):
        return False
    if path.name in EXCLUDED_NAMES:
        return False
    if path.suffix.lower() in EXCLUDED_SUFFIXES:
        return False
    if path.name.startswith(".env.") and path.name != ".env.example":
        return False
    return True


def _iter_files() -> list[tuple[Path, Path]]:
    files: list[tuple[Path, Path]] = []
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        if _include_file(path, rel):
            files.append((path, rel))
    return sorted(files, key=lambda item: item[1].as_posix())


def _scan_text_file(path: Path) -> list[str]:
    if path.name == ".env.example":
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return []
    return [label for label, pattern in SECRET_PATTERNS.items() if pattern.search(text)]


def _audit(stage: Path, archive: Path) -> dict[str, object]:
    problems: list[str] = []
    files = [path for path in stage.rglob("*") if path.is_file()]
    for path in files:
        rel = path.relative_to(stage)
        if any(part in EXCLUDED_DIRS for part in rel.parts):
            problems.append(f"excluded directory leaked: {rel.as_posix()}")
        if path.name in EXCLUDED_NAMES - {"learner.json"}:
            problems.append(f"private file leaked: {rel.as_posix()}")
        for label in _scan_text_file(path):
            problems.append(f"{label} found in {rel.as_posix()}")

    profile_path = stage / "learner.json"
    try:
        profile = json.loads(profile_path.read_text(encoding="utf-8"))
        local_profile = json.loads((ROOT / "learner.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        problems.append(f"invalid learner profile: {exc}")
    else:
        if profile != DEFAULT_PROFILE:
            problems.append("release learner.json is not the default profile")
        private_values = {
            str(local_profile.get("name", "")).strip(),
            str(local_profile.get("current_course", {}).get("name", "")).strip(),
        } - {"", "同学", "未命名课程"}
        for path in files:
            rel = path.relative_to(stage)
            try:
                content = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            if any(value in content or value in rel.as_posix() for value in private_values):
                problems.append(f"local profile value leaked: {rel.as_posix()}")

    with zipfile.ZipFile(archive) as zf:
        names = zf.namelist()
    expected = sorted(
        (Path(stage.name) / path.relative_to(stage)).as_posix() for path in files
    )
    if sorted(names) != expected:
        problems.append("zip entries do not match staged files")

    if problems:
        raise RuntimeError("release audit failed:\n- " + "\n- ".join(problems))
    return {"file_count": len(files), "archive_entries": len(names), "audit": "pass"}


def build() -> dict[str, object]:
    version = (ROOT / "VERSION").read_text(encoding="utf-8-sig").strip().lstrip("\ufeff")
    dist = ROOT / "dist"
    stage = dist / f"ClassMate-v{version}"
    archive = dist / f"ClassMate-v{version}.zip"
    dist.mkdir(parents=True, exist_ok=True)

    _safe_destination(stage)
    _safe_destination(archive)
    if stage.exists():
        shutil.rmtree(stage)
    if archive.exists():
        archive.unlink()
    stage.mkdir(parents=True)

    copied = 0
    for source, rel in _iter_files():
        target = stage / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        copied += 1

    learner_text = json.dumps(DEFAULT_PROFILE, ensure_ascii=False, indent=2) + "\n"
    (stage / "learner.json").write_text(learner_text, encoding="utf-8", newline="\n")

    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in sorted(stage.rglob("*"), key=lambda item: item.as_posix()):
            if path.is_file():
                arcname = (Path(stage.name) / path.relative_to(stage)).as_posix()
                zf.write(path, arcname)

    audit = _audit(stage, archive)
    return {
        "version": version,
        "stage": str(stage),
        "archive": str(archive),
        "copied_files": copied,
        "archive_bytes": archive.stat().st_size,
        "learner_profile": "default",
        **audit,
    }


if __name__ == "__main__":
    print(json.dumps(build(), ensure_ascii=False, indent=2))


