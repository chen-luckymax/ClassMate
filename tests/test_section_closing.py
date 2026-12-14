"""Deterministic collection of long-course closing blocks (易错点).

The synthesized exercise has its own orchestration tests; these cover parsing,
de-duplication, source labels and insertion order, which must stay grounded in
the per-section drafts rather than asking another model to invent traps.
"""

from types import SimpleNamespace

from classmate.closing import (
    collect_labeled_blocks,
    extract_labeled_blocks,
    has_section_containing,
    insert_before_heading,
    render_labeled_section,
    strip_section_heading,
    synthesis_material,
)

LABELS = ("会踩的坑", "易错点", "易错")


def _draft(index: int, title: str, body: str, start: float | None = None):
    return SimpleNamespace(
        title=title, start=float(index * 300) if start is None else start, markdown=body
    )


def test_extracts_bold_label_until_the_next_label():
    markdown = """## 第一节 [00:00]

**先跑起来**
```go
fmt.Println("hi")
```

**会踩的坑**
变量声明了不用会报错：

```text
declared and not used: x
```

**试一试**
自己改一下。
"""
    blocks = extract_labeled_blocks(markdown, LABELS)
    assert len(blocks) == 1
    assert "declared and not used: x" in blocks[0]
    assert "试一试" not in blocks[0]
    assert "fmt.Println" not in blocks[0]


def test_ignores_hash_lines_inside_fenced_code():
    markdown = """**会踩的坑**
终端里的注释不是 Markdown 标题：

```text
# 这是 shell 注释，不是新小节
panic: nil pointer
```
"""
    blocks = extract_labeled_blocks(markdown, LABELS)
    assert len(blocks) == 1
    assert "shell 注释" in blocks[0]


def test_extracts_atx_heading_form():
    markdown = "### 会踩的坑\n\n下标从 0 开始，不是 1。\n\n### 试一试\n练习。"
    blocks = extract_labeled_blocks(markdown, LABELS)
    assert blocks == ["下标从 0 开始，不是 1。"]


def test_placeholder_without_a_real_error_is_dropped():
    markdown = "**会踩的坑**\n本节没有真实报错。\n\n**试一试**\n改代码。"
    assert extract_labeled_blocks(markdown, LABELS) == []


def test_dedupes_near_identical_traps_across_sections_but_keeps_distinct():
    drafts = [
        _draft(1, "切片", "**会踩的坑**\nappend 可能复用底层数组，改了会影响原切片。"),
        _draft(
            2,
            "切片扩容",
            "**会踩的坑**\nappend 可能复用底层数组，修改会影响原来的切片。",
        ),
        _draft(3, "map", "**会踩的坑**\n并发读写 map 会触发 fatal error。"),
    ]
    items = collect_labeled_blocks(drafts, LABELS)
    assert len(items) == 2
    assert items[0].source == "切片"
    assert "map" in items[1].body


def test_render_carries_source_and_timestamp():
    items = collect_labeled_blocks([_draft(2, "指针", "**会踩的坑**\n空指针解引用会 panic。")], LABELS)
    rendered = render_labeled_section(items, "易错点")
    assert rendered.startswith("## 易错点")
    assert "空指针解引用" in rendered
    assert "来源：指针 · 10:00" in rendered


def test_has_section_only_counts_headings_not_bold_labels():
    assert has_section_containing("## 易错点\nx", "易错")
    assert not has_section_containing("**会踩的坑**\nx", "易错点")


def test_insert_before_machine_appendix():
    note = "# t\n\n正文\n\n## 自动质检与边界\n\n机器报告。\n"
    out = insert_before_heading(note, "## 易错点\n\n坑")
    pit_pos = out.index("## 易错点")
    qa_pos = out.index("## 自动质检与边界")
    assert pit_pos < qa_pos


def test_insert_appends_when_no_appendix():
    out = insert_before_heading("# t\n\n正文", "## 练习\n\n题")
    assert out.rstrip().endswith("题")


def test_strip_section_heading_removes_only_first_matching_heading():
    text = "## 综合练习\n\n改这里。\n\n### 提示\n不要改多处。"
    stripped = strip_section_heading(text, "练习")
    assert not stripped.startswith("##")
    assert "### 提示" in stripped


def test_synthesis_material_is_bounded_and_labeled():
    drafts = [_draft(1, "切片", "笔记内容" * 1000)]
    material = synthesis_material(drafts, per_draft_chars=200, max_chars=500)
    assert "切片" in material
    assert len(material) <= 520
