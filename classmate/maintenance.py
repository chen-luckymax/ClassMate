"""Delete only what can be rebuilt, never what the learner wrote.

The pipeline keeps a lot of intermediates that are useful for one debugging
session and worthless afterwards: downloaded videos, candidate frames, retry
frames, temp clips. This module decides what is disposable, with a dry-run
mode so the user can see the bill before paying it.

Hard rule: notes, approved images, figures, timelines, reports and the learner
profile are never deleted here. If a directory is not in JUNK_DIRS and not a
known cache, it is left alone.
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Any


# Directories whose contents can be regenerated from the source video or the note.
JUNK_DIRS = ("candidate_frames", "retry_frames", "frames", "tmp", "download")
# A run directory is never removed wholesale by automatic cleanup. Manual
# purge is a separate, explicit action.
KEEP_FILES = {
    "note.md",
    "note.docx",
    "timeline.json",
    "report.json",
    "curation.json",
    "approved_frames.json",
    "run.json",
    "patches.md",
    "live_state.json",
    "job.json",
}


def human_size(num: float) -> str:
    """Bytes -> a short string a person can read in a settings panel."""
    num = float(max(0, num))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if num < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(num)} B"
            return f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} TB"


def dir_size(path: str | Path) -> int:
    path = Path(path)
    if not path.exists():
        return 0
    if path.is_file():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    total = 0
    for item in path.rglob("*"):
        try:
            if item.is_file():
                total += item.stat().st_size
        except OSError:
            continue
    return total


def _remove(path: Path, dry_run: bool, deleted: list[str], freed: list[int]) -> None:
    if not path.exists():
        return
    size = dir_size(path)
    if not dry_run:
        try:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
        except OSError:
            # A file held open by another process should not make the whole
            # cleanup fail; report only what was actually removed.
            return
    deleted.append(str(path))
    freed.append(size)


def _result(deleted: list[str], freed: list[int], *, dry_run: bool) -> dict[str, Any]:
    total = sum(freed)
    return {
        "deleted": deleted,
        "deleted_count": len(deleted),
        "freed_bytes": total,
        "freed": human_size(total),
        "dry_run": dry_run,
    }


def cleanup_intermediates(
    work_dir: str | Path,
    *,
    keep_candidate_frames: bool = True,
    keep_retry_frames: bool = True,
    keep_download: bool = True,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Clean one run directory.

    The newest run keeps its candidate frames (the UI shows why a frame was
    dropped), retry frames (the evidence for a retry decision) and its downloaded
    video (the player needs it). Older runs lose all three, because the note and
    the approved images are already final.
    """
    work_dir = Path(work_dir)
    deleted: list[str] = []
    freed: list[int] = []
    for name in ("frames", "tmp"):
        _remove(work_dir / name, dry_run, deleted, freed)
    if not keep_retry_frames:
        _remove(work_dir / "retry_frames", dry_run, deleted, freed)
    if not keep_candidate_frames:
        _remove(work_dir / "candidate_frames", dry_run, deleted, freed)
    if not keep_download:
        _remove(work_dir / "download", dry_run, deleted, freed)
    return _result(deleted, freed, dry_run=dry_run)


def cleanup_backups(root: str | Path, *, older_than_days: float = 1.0, dry_run: bool = False) -> dict[str, Any]:
    """Remove `.bak-*` run directories created when the same run id is reused."""
    root = Path(root)
    deleted: list[str] = []
    freed: list[int] = []
    if root.exists():
        for path in root.iterdir():
            if ".bak-" not in path.name or not path.is_dir():
                continue
            try:
                age_days = (time.time() - path.stat().st_mtime) / 86400
            except OSError:
                continue
            if age_days >= older_than_days:
                _remove(path, dry_run, deleted, freed)
    return _result(deleted, freed, dry_run=dry_run)


def cleanup_quick_clips(
    data_dir: str | Path,
    *,
    max_age_hours: float = 24.0,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Quick clips are re-cut from the source; only the newest one is kept for playback."""
    quick = Path(data_dir) / "quick"
    deleted: list[str] = []
    freed: list[int] = []
    if quick.exists():
        clips = sorted(quick.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
        for index, path in enumerate(clips):
            try:
                age_hours = (time.time() - path.stat().st_mtime) / 3600
            except OSError:
                continue
            # Keep the newest clip even if it is old: it may be the video behind
            # the note currently open in the UI.
            if index > 0 and age_hours >= max_age_hours:
                _remove(path, dry_run, deleted, freed)
    return _result(deleted, freed, dry_run=dry_run)


def cleanup_logs(
    data_dir: str | Path,
    *,
    max_age_days: float = 7.0,
    max_total_mb: float = 20.0,
    dry_run: bool = False,
) -> dict[str, Any]:
    logs_dir = Path(data_dir) / "logs"
    deleted: list[str] = []
    freed: list[int] = []
    if not logs_dir.exists():
        return _result(deleted, freed, dry_run=dry_run)
    logs = sorted(logs_dir.glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
    keep_bytes = int(max_total_mb * 1024 * 1024)
    total = 0
    for path in logs:
        try:
            age_days = (time.time() - path.stat().st_mtime) / 86400
            size = path.stat().st_size
        except OSError:
            continue
        if age_days >= max_age_days or total + size > keep_bytes:
            _remove(path, dry_run, deleted, freed)
        else:
            total += size
    return _result(deleted, freed, dry_run=dry_run)


def cleanup_jobs(data_dir: str | Path, *, max_age_days: float = 7.0, dry_run: bool = False) -> dict[str, Any]:
    jobs_dir = Path(data_dir) / "jobs"
    deleted: list[str] = []
    freed: list[int] = []
    if jobs_dir.exists():
        for path in jobs_dir.glob("*.json"):
            try:
                age_days = (time.time() - path.stat().st_mtime) / 86400
            except OSError:
                continue
            if age_days >= max_age_days:
                _remove(path, dry_run, deleted, freed)
    return _result(deleted, freed, dry_run=dry_run)


def _run_dirs(data_dir: Path) -> list[Path]:
    videos = data_dir / "videos"
    if not videos.exists():
        return []
    return [
        path
        for path in videos.iterdir()
        if path.is_dir() and ".bak-" not in path.name
    ]


def workspace_summary(settings: Any) -> dict[str, Any]:
    """Small numbers for the sidebar, cheap enough to run on every rerun."""
    data_dir = Path(settings.data_dir)
    runs = _run_dirs(data_dir)
    total = dir_size(data_dir)
    return {
        "data_dir": str(data_dir),
        "total_bytes": total,
        "total": human_size(total),
        "runs": len(runs),
        "videos_bytes": dir_size(data_dir / "videos"),
        "videos": human_size(dir_size(data_dir / "videos")),
        "quick_bytes": dir_size(data_dir / "quick"),
        "quick": human_size(dir_size(data_dir / "quick")),
        "logs_bytes": dir_size(data_dir / "logs"),
        "logs": human_size(dir_size(data_dir / "logs")),
    }


def cleanup_workspace(
    settings: Any,
    *,
    keep_recent_runs: int = 3,
    dry_run: bool = False,
    max_age_days: float = 14.0,
) -> dict[str, Any]:
    """Clean the whole data directory without touching finished notes.

    - The newest `keep_recent_runs` runs keep candidate frames + downloaded video.
    - Older runs keep note/docx/images/figures/timeline/report; only rebuildable
      intermediates are removed.
    - `.bak-*`, old quick clips, old logs and old job records are removed.
    """
    data_dir = Path(settings.data_dir)
    deleted: list[str] = []
    freed: list[int] = []

    runs = sorted(_run_dirs(data_dir), key=lambda p: p.stat().st_mtime, reverse=True)
    for index, run_dir in enumerate(runs):
        keep = index < max(0, int(keep_recent_runs))
        part = cleanup_intermediates(
            run_dir,
            keep_candidate_frames=keep,
            keep_retry_frames=keep,
            keep_download=keep,
            dry_run=dry_run,
        )
        deleted.extend(part["deleted"])
        freed.append(part["freed_bytes"])

    for part in (
        cleanup_backups(data_dir / "videos", dry_run=dry_run),
        cleanup_quick_clips(data_dir, dry_run=dry_run),
        cleanup_logs(data_dir, dry_run=dry_run),
        cleanup_jobs(data_dir, dry_run=dry_run),
    ):
        deleted.extend(part["deleted"])
        freed.append(part["freed_bytes"])

    # `max_age_days` is kept for callers that want a stricter policy; current
    # automatic cleanup never removes a whole run because the note is the
    # product. The parameter is recorded so a future purge can use it.
    result = _result(deleted, freed, dry_run=dry_run)
    result["runs"] = len(runs)
    result["max_age_days"] = max_age_days
    return result


def cleanup_after_run(settings: Any, work_dir: str | Path) -> dict[str, Any]:
    """Called after a successful note. Safe to fail: the note is already written."""
    if not getattr(settings, "auto_cleanup", True):
        return {"skipped": "CLASSMATE_AUTO_CLEANUP=false"}
    work_dir = Path(work_dir)
    parts = [
        cleanup_intermediates(work_dir, keep_candidate_frames=True, keep_retry_frames=True, keep_download=True),
        cleanup_workspace(
            settings,
            keep_recent_runs=max(1, int(getattr(settings, "keep_recent_runs", 3))),
            max_age_days=float(getattr(settings, "cleanup_max_age_days", 14)),
        ),
    ]
    deleted: list[str] = []
    freed = 0
    for part in parts:
        deleted.extend(part.get("deleted", []))
        freed += int(part.get("freed_bytes", 0) or 0)
    return {
        "deleted": deleted,
        "deleted_count": len(deleted),
        "freed_bytes": freed,
        "freed": human_size(freed),
        "dry_run": False,
    }
