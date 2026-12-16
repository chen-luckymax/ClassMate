from __future__ import annotations

from docx import Document
from PIL import Image

from classmate.docx_export import note_to_docx


def test_word_keeps_the_code_and_drops_its_screenshot(tmp_path):
    """The example is copyable code; the screenshot of the same code is dropped.

    This reverses the old rule (Word printed the picture and threw the listing
    away). The learner asked for code on screen and a picture only for the
    result, and ``note_text`` now applies that to Word and the web view alike.
    """
    note = tmp_path / "note.md"
    (tmp_path / "figures").mkdir()
    Image.new("RGB", (80, 40), (32, 34, 33)).save(tmp_path / "figures" / "code_01.png")
    note.write_text(
        "# Go 课堂笔记\n\n## 1. 三段式 for\n\n"
        "```go\nfor i := 0; i < 3; i++ {\n\tfmt.Println(i)\n}\n```\n\n"
        "![代码图：三段式](figures/code_01.png)\n",
        encoding="utf-8",
    )

    out = note_to_docx(note)
    doc = Document(str(out))
    text = "\n".join(p.text for p in doc.paragraphs)

    assert "for i := 0" in text
    assert len(doc.inline_shapes) == 0


def test_word_keeps_the_result_picture_and_drops_its_text_copy(tmp_path):
    note = tmp_path / "note.md"
    (tmp_path / "figures").mkdir()
    Image.new("RGB", (80, 40), (240, 240, 240)).save(tmp_path / "figures" / "run_01.png")
    note.write_text(
        "## 练习\n\n"
        "```go\npackage main\n```\n\n"
        "运行结果：\n\n"
        "```text\n张三\n```\n\n"
        "![运行结果](figures/run_01.png)\n",
        encoding="utf-8",
    )

    out = note_to_docx(note)
    doc = Document(str(out))
    text = "\n".join(p.text for p in doc.paragraphs)

    assert "package main" in text
    assert "张三" not in text
    assert len(doc.inline_shapes) == 1
