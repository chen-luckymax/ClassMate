"""Long notes: split at real ``##`` headings so the UI can show one section at a time."""

from pathlib import Path

from classmate.docx_export import export_docx_for_note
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