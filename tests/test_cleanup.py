from __future__ import annotations

import os
import time

from classmate import maintenance
from classmate.config import Settings


def _settings(tmp_path):
    return Settings(data_dir=tmp_path)


def _make_run(root, name: str, *, age_seconds: float = 0.0):
    run = root / "videos" / name
    (run / "candidate_frames").mkdir(parents=True)
    (run / "candidate_frames" / "a.jpg").write_bytes(b"x" * 1024)
    (run / "download").mkdir()
    (run / "download" / "v.mp4").write_bytes(b"y" * 2048)
    (run / "images").mkdir()
    (run / "images" / "approved.jpg").write_bytes(b"z" * 512)
    (run / "note.md").write_text("# 笔记\n", encoding="utf-8")
    stamp = time.time() - age_seconds
    os.utime(run, (stamp, stamp))
    return run


def test_cleanup_intermediates_keeps_note_and_images(tmp_path):
    run = _make_run(tmp_path, "run_1")
    (run / "retry_frames").mkdir()
    (run / "frames").mkdir()

    result = maintenance.cleanup_intermediates(run, keep_candidate_frames=True, keep_download=False)

    assert (run / "note.md").exists()
    assert (run / "images" / "approved.jpg").exists()
    assert (run / "candidate_frames").exists()
    # Retry frames are the evidence for a retry decision; keep them for the
    # newest run, same as candidate frames.
    assert (run / "retry_frames").exists()
    assert not (run / "download").exists()
    assert not (run / "frames").exists()
    assert result["freed_bytes"] >= 2048


def test_cleanup_intermediates_can_drop_retry_frames(tmp_path):
    run = _make_run(tmp_path, "run_1")
    (run / "retry_frames").mkdir()
    maintenance.cleanup_intermediates(
        run,
        keep_candidate_frames=False,
        keep_retry_frames=False,
        keep_download=False,
    )
    assert not (run / "retry_frames").exists()
    assert not (run / "candidate_frames").exists()
    assert (run / "note.md").exists()


def test_cleanup_workspace_keeps_newest_run_frames(tmp_path):
    old = _make_run(tmp_path, "run_old", age_seconds=3600)
    new = _make_run(tmp_path, "run_new", age_seconds=0)

    result = maintenance.cleanup_workspace(_settings(tmp_path), keep_recent_runs=1)

    assert (new / "candidate_frames").exists()
    assert (new / "download").exists()
    assert not (old / "candidate_frames").exists()
    assert not (old / "download").exists()
    # The product is the note; it must survive even for old runs.
    assert (old / "note.md").exists()
    assert (new / "note.md").exists()
    assert result["freed_bytes"] > 0


def test_cleanup_dry_run_does_not_delete(tmp_path):
    run = _make_run(tmp_path, "run_1")
    result = maintenance.cleanup_workspace(_settings(tmp_path), keep_recent_runs=0, dry_run=True)
    assert (run / "candidate_frames").exists()
    assert result["dry_run"] is True
    assert result["deleted_count"] > 0


def test_human_size_is_readable():
    assert maintenance.human_size(0) == "0 B"
    assert maintenance.human_size(1536) == "1.5 KB"
    assert maintenance.human_size(2 * 1024 * 1024) == "2.0 MB"
