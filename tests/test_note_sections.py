"""Long notes: split at real ``##`` headings so the UI can show one section at a time."""

from pathlib import Path

import pytest

from classmate.docx_export import export_docx_for_note
from classmate.note_sections import build_sections, episode_display_title
from classmate.note_text import split_note_sections
from classmate.rendering import render_markdown


SAMPLE = """# 17.结构体tag

一句话：tag 就是给字段贴的标签。

## 1. 把结构体转成 JSON

用 `json.Marshal`。 [00:12]

```go
// ## 这不是标题
package main
```

## 2. 用 tag 改字段名

把 `Name` 写成 `json:"name"`。

## 我卡住的地方（补丁）

这里是补丁。
"""


def test_split_note_sections_keeps_fences_intact():
    parts = split_note_sections(SAMPLE)
    assert parts["preamble"].startswith("# 17.结构体tag")
    titles = [section["title"] for section in parts["sections"]]
    assert titles == ["1. 把结构体转成 JSON", "2. 用 tag 改字段名", "我卡住的地方（补丁）"]
    first = parts["sections"][0]["markdown"]
    assert "## 这不是标题" in first  # inside the code fence, not a section break
    assert "## 2." not in first


def test_split_note_sections_without_sections_returns_preamble_only():
    parts = split_note_sections("只有一段文字\n\n没有二级标题")
    assert parts["sections"] == []
    assert "只有一段文字" in parts["preamble"]


def test_render_markdown_renders_a_single_section_with_relative_images_and_time_links(tmp_path: Path):
    (tmp_path / "figures").mkdir()
    (tmp_path / "figures" / "a.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    section = "## 1. 图示\n\n![流程图](figures/a.png) [01:05]\n"
    rendered = render_markdown(section, base_dir=tmp_path, run_id="run_1")
    assert "data:image/png;base64," in rendered
    assert "?run=run_1&amp;t=65" in rendered or "?run=run_1&t=65" in rendered
    assert "1. 图示" in rendered


def test_export_docx_for_note_is_missing_for_missing_note(tmp_path: Path):
    assert export_docx_for_note(tmp_path / "nope.md") is None


def test_export_docx_for_note_creates_and_refreshes_docx(tmp_path: Path):
    note = tmp_path / "note.md"
    note.write_text("# 标题\n\n## 1. 第一节\n\n正文内容。\n", encoding="utf-8")
    docx = export_docx_for_note(note)
    assert docx is not None and docx.exists()
    first_mtime = docx.stat().st_mtime_ns

    note.write_text("# 标题\n\n## 1. 第一节\n\n正文内容改过了。\n", encoding="utf-8")
    docx_again = export_docx_for_note(note)
    assert docx_again == docx
    assert docx.stat().st_mtime_ns != first_mtime


# -- display title -------------------------------------------------------------


def test_episode_display_title_strips_course_and_episode_prefix():
    title = episode_display_title(
        "8小时带你快速入门Go语言",
        "8小时带你快速入门Go语言 p17 17.结构体tag",
    )
    assert title == "17. 结构体tag"


def test_episode_display_title_falls_back_cleanly():
    assert episode_display_title("Go 入门", "") == "Go 入门"
    assert episode_display_title("", "") == "本节内容"
    assert episode_display_title("Go 入门", "Go 入门 p3") == "Go 入门"


# -- build_sections ------------------------------------------------------------


NOTE_WITH_REVIEW = """# 17.结构体tag

## 1. 把结构体转成 JSON

什么时候用：后端拿到一个用户对象，要发给前端。

## 2. 用 tag 改 JSON 里的字段名

什么时候用：转出来的键是大写开头，前端要小驼峰。

## 易错点

- 字段名小写开头 → JSON 里这个字段直接消失。

## 练习

把 `Age` 那行的 tag 改成 `json:"age,omitempty"`。
"""

CUES = [
    {"start": 0.0, "end": 40.0, "text": "结构体 用户对象 前端 转成 JSON 用户"},
    {"start": 40.0, "end": 90.0, "text": "tag 字段名 大写 小驼峰 改名"},
]


def test_build_sections_from_headings_keep_markdown_and_merge_review():
    sections = build_sections(NOTE_WITH_REVIEW, CUES, duration=90.0)
    titles = [s["title"] for s in sections]
    assert titles[:2] == ["1. 把结构体转成 JSON", "2. 用 tag 改 JSON 里的字段名"]
    review = sections[-1]
    assert review["title"] == "复习：易错点与练习"
    assert review["timed"] is False
    assert review["start"] == 0.0 and review["end"] == 0.0
    # Section markdown keeps its own H2 heading line for direct rendering.
    assert sections[0]["markdown"].startswith("## 1. 把结构体转成 JSON")
    # Summary is a short clean sentence, never an ASR utterance.
    assert sections[0]["summary"]
    assert "对吧" not in sections[0]["summary"]
    assert len(sections[0]["summary"]) <= 80


def test_build_sections_falls_back_to_clean_timeline_titles():
    sections = build_sections(
        "# 标题\n",
        [],
        timeline_sections=[
            {"id": "a", "title": "好 那么他有这三个参数 对吧", "start": 0.0, "end": 10.0},
            {"id": "b", "title": "我这裏配一个张三 来我们运行", "start": 10.0, "end": 20.0},
            {"id": "c", "title": "bad", "start": "N/A", "end": 20.0},
        ],
    )
    assert [s["id"] for s in sections] == ["a", "b"]
    assert [s["title"] for s in sections] == ["第 1 节", "第 2 节"]


def test_build_sections_without_timeline_yields_single_entry():
    sections = build_sections("# 标题\n\n正文一段。\n", [])
    assert len(sections) == 1
    entry = sections[0]
    assert entry["title"] == "本课内容"
    assert entry["markdown"].strip() == "# 标题\n\n正文一段。"
    assert entry["timed"] is False


def test_build_sections_no_cues_splits_evenly_without_crash():
    sections = build_sections(NOTE_WITH_REVIEW, [], duration=100.0)
    timed = [s for s in sections if s["timed"]]
    assert len(timed) == 2
    assert timed[0]["start"] == 0.0
    assert timed[-1]["end"] == 100.0


def test_build_sections_matches_real_p17_when_present():
    """Local p17 fixture (speed_p17_2): section boundaries land near real cues."""
    fixture = Path(__file__).resolve().parents[1] / "data" / "videos" / "speed_p17_2"
    if not fixture.is_dir():
        return
    import json

    note = (fixture / "note.md").read_text(encoding="utf-8")
    timeline = json.loads((fixture / "timeline.json").read_text(encoding="utf-8"))
    subtitle = json.loads((fixture / "subtitle.json").read_text(encoding="utf-8"))
    cues = [{"start": c["start"], "end": c["end"], "text": c["text"]} for c in subtitle["cues"]]
    sections = build_sections(note, cues, duration=timeline["duration"], timeline_sections=timeline["sections"])
    timed = [s for s in sections if s["timed"]]
    assert [s["title"] for s in timed] == [
        "1. 把结构体转成 JSON",
        "2. 用 tag 改 JSON 里的字段名",
        "3. 用 `-` 让某个字段不转出去",
        "4. 用 `omitempty` 丢掉空值",
    ]
    # Boundaries within a reasonable tolerance of the real cue edges.
    bounds = [(s["start"], s["end"]) for s in timed]
    assert bounds[0] == (0.0, pytest.approx(102.19, abs=3.0))
    assert bounds[1] == (pytest.approx(102.19, abs=3.0), pytest.approx(148.68, abs=3.0))
    assert bounds[2] == (pytest.approx(148.68, abs=3.0), pytest.approx(195.2, abs=3.0))
    assert bounds[3][1] == pytest.approx(timeline["duration"], abs=3.0)