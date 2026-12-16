import json
from pathlib import Path

from classmate.config import Settings
from classmate.orchestrator import list_runs
from classmate.run_index import is_placeholder_title, pick_best_runs, video_group_key


def _run(run_id: str, **overrides):
    data = {
        "run_id": run_id,
        "title": "8小时带你快速入门Go语言 p17 17.结构体tag",
        "source_url": "https://www.bilibili.com/video/BV14Cetz4E43?p=17",
        "bvid": "BV14Cetz4E43",
        "status": "completed",
        "note": "note.md",
        "modified": 100.0,
    }
    data.update(overrides)
    return data


def test_placeholder_title_detects_bv_labels():
    assert is_placeholder_title("BV14Cetz4E43_p17")
    assert is_placeholder_title("BV14Cetz4E43")
    assert not is_placeholder_title("8小时带你快速入门Go语言 p17 17.结构体tag")


def test_same_video_keeps_readable_newest_attempt():
    older_normal = _run("normal", title="8小时带你快速入门Go语言 p17 17.结构体tag", modified=100.0)
    newer_bv = _run("bv_latest", title="BV14Cetz4E43_p17", modified=300.0)
    assert video_group_key(older_normal) == video_group_key(newer_bv)
    picked = pick_best_runs([newer_bv, older_normal])
    assert [run["run_id"] for run in picked] == ["normal"]


def test_same_video_prefers_newest_readable_attempt():
    old = _run("old", modified=100.0)
    new = _run("new", modified=200.0)
    assert [run["run_id"] for run in pick_best_runs([old, new])] == ["new"]


def test_different_bvids_or_pages_are_not_collapsed():
    p16 = _run("p16", title="Go 结构体", source_url="https://www.bilibili.com/video/BV14Cetz4E43?p=16")
    p17 = _run("p17", title="Go 结构体", source_url="https://www.bilibili.com/video/BV14Cetz4E43?p=17")
    other = _run("other", title="Go 结构体", bvid="BV1xx411c7mD", source_url="")
    picked = pick_best_runs([p16, p17, other])
    assert {run["run_id"] for run in picked} == {"p16", "p17", "other"}


def test_running_job_outranks_older_completed():
    old = _run("done", modified=200.0)
    running = _run("running", status="running", note="", modified=100.0)
    assert pick_best_runs([old, running])[0]["run_id"] == "running"


def test_list_runs_hides_attempts_and_duplicates(tmp_path: Path):
    root = tmp_path / "videos"

    def seed(run_id: str, *, title: str, status: str = "completed", note: bool = True, modified: float, page: str = "17"):
        folder = root / run_id
        folder.mkdir(parents=True)
        (folder / "run.json").write_text(json.dumps({"status": status, "source": title}), encoding="utf-8")
        if title:
            (folder / "timeline.json").write_text(
                json.dumps(
                    {
                        "title": title,
                        "source_url": f"https://www.bilibili.com/video/BV14Cetz4E43?p={page}",
                        "bvid": "BV14Cetz4E43",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        if note:
            (folder / "note.md").write_text("# 笔记\n", encoding="utf-8")
        import os

        os.utime(folder, (modified, modified))

    seed("real_lesson", title="8小时带你快速入门Go语言 p17 17.结构体tag", modified=100)
    seed("bv_retry", title="BV14Cetz4E43_p17", modified=200)
    seed("attempt_no_note", title="", status="failed", note=False, modified=300)
    seed("progress", title="", status="running", note=False, modified=400)

    runs = list_runs(Settings(data_dir=tmp_path))
    ids = {run["run_id"] for run in runs}
    assert "real_lesson" in ids
    assert "progress" in ids
    assert "bv_retry" not in ids
    assert "attempt_no_note" not in ids
    assert len(runs) == 2