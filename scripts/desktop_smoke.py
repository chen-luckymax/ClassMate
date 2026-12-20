"""Smoke-test the desktop matcher against several seeded video runs.

This is not a model-quality test: it proves the part that makes the floating
window useful — picking the right run from a window title/URL and resolving the
right subtitle window. It runs in a temporary data directory and deletes it.
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from classmate import desktop_runs as desktop  # noqa: E402
from classmate.config import Settings  # noqa: E402
from classmate.segment_help import segment_window  # noqa: E402


def _seed(settings: Settings, run_id: str, title: str, *, bvid: str = "", source_url: str = "", local_video: str = "", sections: list[dict]) -> None:
    work = settings.data_dir / "videos" / run_id
    work.mkdir(parents=True)
    (work / "timeline.json").write_text(
        json.dumps(
            {
                "title": title,
                "bvid": bvid,
                "source_url": source_url,
                "local_video": local_video,
                "duration": max(float(s["end"]) for s in sections),
                "sections": [{"id": s["id"], "start": s["start"], "end": s["end"], "title": s["title"]} for s in sections],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (work / "run.json").write_text(json.dumps({"run_id": run_id, "status": "completed"}), encoding="utf-8")
    (work / "sections.json").write_text(
        json.dumps(
            [
                {
                    "id": s["id"],
                    "start": s["start"],
                    "end": s["end"],
                    "title_hint": s["title"],
                    "cues": [
                        {"start": s["start"], "end": s["start"] + 5, "text": f"{s['title']}：第一句字幕。"},
                        {"start": s["start"] + 5, "end": s["end"], "text": f"{s['title']}：第二句字幕，解释关键点。"},
                    ],
                }
                for s in sections
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="classmate_desktop_smoke_") as tmp:
        settings = Settings(root=Path(tmp), data_dir=Path(tmp) / "data")
        _seed(
            settings,
            "go_array",
            "Go 数组越界",
            bvid="BV1xx411c7mD",
            source_url="https://www.bilibili.com/video/BV1xx411c7mD",
            sections=[
                {"id": "s1", "start": 0, "end": 60, "title": "下标从 0 开始"},
                {"id": "s2", "start": 60, "end": 130, "title": "访问下标 3"},
                {"id": "s3", "start": 130, "end": 200, "title": "panic 怎么读"},
            ],
        )
        _seed(
            settings,
            "python_loop",
            "Python for 循环",
            local_video=r"D:\course\python-loop.mp4",
            sections=[{"id": "s1", "start": 0, "end": 50, "title": "range"}, {"id": "s2", "start": 50, "end": 120, "title": "enumerate"}],
        )
        _seed(
            settings,
            "sql_join",
            "SQL JOIN 讲解",
            source_url="https://www.bilibili.com/video/BV1sqljoin01",
            sections=[{"id": "s1", "start": 0, "end": 45, "title": "inner join"}, {"id": "s2", "start": 45, "end": 100, "title": "left join"}],
        )

        cases = [
            ("bilibili-url", {"title": "任意标签 - Microsoft Edge", "process": "msedge.exe", "url": "https://www.bilibili.com/video/BV1xx411c7mD?p=1"}, "go_array"),
            ("local-vlc", {"title": "python-loop.mp4 - VLC media player", "process": "vlc.exe", "url": ""}, "python_loop"),
            ("title-only", {"title": "SQL JOIN 讲解 - Google Chrome", "process": "chrome.exe", "url": ""}, "sql_join"),
        ]
        results = []
        for name, snapshot, expected in cases:
            match = desktop.match_run(settings, snapshot)
            results.append(
                {
                    "case": name,
                    "expected": expected,
                    "matched": match["run_id"] if match else "",
                    "reason": match.get("match_reason", "") if match else "",
                    "ok": bool(match and match["run_id"] == expected),
                }
            )

        desktop.write_ui_t(settings, "go_array", 75.0)
        window = segment_window(settings.data_dir / "videos" / "go_array", 75.0)
        results.append(
            {
                "case": "segment-window",
                "expected": "60–130",
                "matched": f"{window.get('start')}–{window.get('end')}",
                "reason": window.get("title", ""),
                "ok": bool(window.get("ok") and window.get("start") == 60 and window.get("end") == 130),
            }
        )
        desktop.write_desktop_state(settings, {"run_id": "go_array", "t": 75.0})
        results.append({"case": "state-roundtrip", "expected": "go_array", "matched": desktop.read_desktop_state(settings).get("run_id"), "reason": "", "ok": desktop.read_desktop_state(settings).get("run_id") == "go_array"})

        ok = all(item["ok"] for item in results)
        print(json.dumps({"ok": ok, "cases": results}, ensure_ascii=False, indent=2))
        return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
