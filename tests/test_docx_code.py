from __future__ import annotations

from docx import Document
from PIL import Image

from classmate.docx_export import note_to_docx


def test_word_uses_code_figure_instead_of_duplicating_text(tmp_path):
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

    # The code picture is the thing the reader looks at; duplicating the same
    # listing as a text block made the note twice as long.
    assert "for i := 0" not in text
    assert len(doc.inline_shapes) == 1
