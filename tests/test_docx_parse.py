"""The Markdown reader is a separate contract from the docx renderer now.

These tests pin the block stream, so a rendering change can never silently
change what the document says. Nothing here needs python-docx or a real image.
"""

from __future__ import annotations

from classmate.docx_export import Block, parse_note

NOTE = """# 标题

引导段。

## 一节

- 要点一
- 要点二

1. 第一步
2. 第二步

> 引用一句

```go
package main
```

![代码图](figures/code_1.png)

```go-change
package main
```

![改后](figures/change_code_1.png)

![输出](figures/change_run_1.png)
"""


def test_headings_are_classified_by_level():
    kinds = [(b.kind, b.text) for b in parse_note(NOTE)]
    assert ("h1", "标题") in kinds
    assert ("h2", "一节") in kinds


def test_standalone_bold_becomes_a_heading():
    blocks = parse_note("**什么时候用**\n\n正文")
    assert blocks[0].kind == "bold_heading"
    assert blocks[0].text == "什么时候用"
    assert blocks[1].kind == "paragraph"


def test_go_fence_with_a_rendered_figure_keeps_the_code_and_drops_the_figure():
    """The example is code you can copy; the screenshot of the same code is noise.

    This used to be the other way round (Word printed the picture and threw the
    listing away). The learner asked for code on screen and a picture for the
    result, so the shared rule in ``note_text`` now decides, for both renderers.
    """
    blocks = parse_note("```go\npackage main\n```\n\n![代码图](figures/code_1.png)\n")
    assert [block.kind for block in blocks] == ["code"]
    assert blocks[0].text == "package main"
    assert all(block.kind != "image" for block in blocks)


def test_go_fence_without_a_figure_stays_as_text():
    blocks = parse_note("```go\npackage main\n```\n")
    assert [block.kind for block in blocks] == ["code"]
    assert blocks[0].text == "package main"


def test_change_pair_becomes_one_block_and_swallows_both_images():
    blocks = parse_note(
        "```go-change\npackage main\n```\n\n"
        "![改后](figures/change_code_1.png)\n\n"
        "![输出](figures/change_run_1.png)\n"
    )
    assert [block.kind for block in blocks] == ["figure_pair"]
    assert blocks[0].left_rel.endswith("change_code_1.png")
    assert blocks[0].right_rel.endswith("change_run_1.png")


def test_run_label_is_skipped_when_the_picture_carries_it():
    blocks = parse_note("运行结果：\n\n![运行结果](figures/run_1.png)\n")
    assert all(block.kind != "paragraph" for block in blocks)


def test_run_label_survives_when_no_picture_follows():
    blocks = parse_note("运行结果：\n\n没有图，只有一句话。\n")
    assert blocks[0].kind == "paragraph"
    assert blocks[0].text == "运行结果："


def test_lists_quotes_and_rules_keep_their_kind():
    blocks = parse_note("- a\n1. b\n> c\n---\n")
    assert [block.kind for block in blocks] == ["bullet", "number", "quote", "rule"]
    assert blocks[1].number == "1"


def test_image_width_is_chosen_by_role():
    wide = parse_note("![代码](figures/code_1.png)")[0]
    pair = parse_note("![改后](figures/change_run_1.png)")[0]
    plain = parse_note("![截图](images/a.png)")[0]
    assert float(wide.text) == 6.0
    assert float(pair.text) == 2.85
    assert float(plain.text) == 4.7


def test_unclosed_fence_keeps_the_tail_as_code():
    blocks = parse_note("```go\npackage main\nfunc main() {}\n")
    assert [block.kind for block in blocks] == ["code"]
    assert "func main()" in blocks[0].text
