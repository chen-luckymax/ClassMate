"""Turn the note into a .docx a person can actually read and print.

The Markdown is the source of truth; this module only renders it. Nothing is
re-generated here, so a Word file can never disagree with the note it came from.

Layout choices that matter for reading on paper:
- 中文字体用宋体，英文 Times New Roman，正文小四（12pt），行距 1.5
- 代码块用等宽字体 + 灰底 + 不换行缩进，一眼能和正文分开
- 图片按版心宽度缩放，下面跟一行小字说明
- 加粗小节用强调色 + 段前距，替代 Markdown 的 ** **
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

INK = RGBColor(0x1A, 0x1A, 0x1A)
MUTED = RGBColor(0x6B, 0x6B, 0x6B)
ACCENT = RGBColor(0xB4, 0x3C, 0x1E)
CODE_BG = "F4F2ED"
BODY_CN = "宋体"
BODY_EN = "Times New Roman"


def _set_cjk(run, font_name: str = BODY_CN) -> None:
    """Chinese in 宋体, Latin in Times New Roman, for the same run."""
    run.font.name = BODY_EN
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.get_or_add_rFonts()
    rfonts.set(qn("w:ascii"), BODY_EN)
    rfonts.set(qn("w:hAnsi"), BODY_EN)
    rfonts.set(qn("w:eastAsia"), font_name)


def _set_style_fonts(style) -> None:
    style.font.name = BODY_EN
    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.get_or_add_rFonts()
    rfonts.set(qn("w:ascii"), BODY_EN)
    rfonts.set(qn("w:hAnsi"), BODY_EN)
    rfonts.set(qn("w:eastAsia"), BODY_CN)


def _shade(paragraph, hex_fill: str) -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_fill)
    p_pr.append(shd)


def _inline_runs(paragraph, text: str) -> None:
    """Handle **bold**, `code` and plain text inside one paragraph."""
    for chunk in re.split(r"(\*\*[^*]+\*\*|`[^`]+`)", text):
        if not chunk:
            continue
        if chunk.startswith("**") and chunk.endswith("**"):
            run = paragraph.add_run(chunk[2:-2])
            run.bold = True
        elif chunk.startswith("`") and chunk.endswith("`"):
            run = paragraph.add_run(chunk[1:-1])
            run.font.name = "Consolas"
            run.font.size = Pt(10)
            run.font.color.rgb = RGBColor(0x9B, 0x2C, 0x1D)
        else:
            run = paragraph.add_run(chunk)
            _set_cjk(run)


def _add_code(doc: Document, code: str, lang: str = "") -> None:
    lines = code.rstrip("\n").split("\n")
    for position, line in enumerate(lines):
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(0)
        # Fixed 13pt, not a 1.05 multiple: the Normal style's 1.55 line spacing
        # is inherited and turns a 34-line listing into a page and a half.
        p.paragraph_format.line_spacing_rule = WD_LINE_SPACING.EXACTLY
        p.paragraph_format.line_spacing = Pt(13)
        p.paragraph_format.left_indent = Pt(8)
        # Keep the listing together so it never straddles a page break.
        p.paragraph_format.keep_together = True
        if position < len(lines) - 1:
            p.paragraph_format.keep_with_next = True
        _shade(p, CODE_BG)
        run = p.add_run(line if line.strip() else " ")
        run.font.name = "Consolas"
        run.font.size = Pt(9.5)
        run.font.color.rgb = INK
    tail = doc.add_paragraph()
    tail.paragraph_format.space_before = Pt(0)
    tail.paragraph_format.space_after = Pt(6)


def _add_image(doc: Document, path: Path, caption: str = "", width_in: float = 4.7) -> None:
    if not path.exists():
        return
    # A tall code figure at full text width overflows the page and gets pushed to
    # the next one, leaving "什么时候用" stranded on the previous page. Keep the
    # figure small enough that a whole section reads on one page.
    try:
        from PIL import Image

        with Image.open(path) as img:
            w, h = img.size
        if w and h:
            width_in = min(width_in, 6.2 * w / h)
    except Exception:
        pass
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.keep_with_next = True
    p.paragraph_format.space_before = Pt(4)
    p.paragraph_format.space_after = Pt(2)
    try:
        p.add_run().add_picture(str(path), width=Inches(width_in))
    except Exception:
        return
    if caption:
        cap = doc.add_paragraph()
        cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = cap.add_run(caption)
        run.font.size = Pt(9)
        run.font.color.rgb = MUTED
        _set_cjk(run)


def _add_image_table(doc: Document, left: Path, right: Path) -> None:
    """Two images on one row: a wider changed-code panel, a narrow output panel."""
    if not left.exists() or not right.exists():
        return
    table = doc.add_table(rows=1, cols=2)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    table.allow_autofit = False
    tbl = table._tbl
    tblPr = tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        node = OxmlElement(f"w:{edge}")
        node.set(qn("w:val"), "nil")
        borders.append(node)
    tblPr.append(borders)
    cell_mar = OxmlElement("w:tblCellMar")
    for edge in ("top", "left", "bottom", "right"):
        node = OxmlElement(f"w:{edge}")
        node.set(qn("w:w"), "0")
        node.set(qn("w:type"), "dxa")
        cell_mar.append(node)
    tblPr.append(cell_mar)
    # The changed code is the part being read; its output is usually one line.
    # Equal columns left a large black block on the right and squeezed the code.
    cell_widths = (Inches(3.55), Inches(2.35))
    image_widths = (Inches(3.45), Inches(2.25))
    for cell, image, cell_width, image_width in zip(
        table.rows[0].cells, (left, right), cell_widths, image_widths
    ):
        cell.width = cell_width
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(0)
        try:
            p.add_run().add_picture(str(image), width=image_width)
        except Exception:
            pass
    # A table cannot be the last thing on a page with its heading; keep the row whole.
    tr = table.rows[0]._tr
    trPr = tr.get_or_add_trPr()
    cant = OxmlElement("w:cantSplit")
    trPr.append(cant)


def note_to_docx(note_path: str | Path, out_path: str | Path | None = None) -> Path:
    """Render note.md beside itself as note.docx. Returns the written path."""
    note_path = Path(note_path)
    text = note_path.read_text(encoding="utf-8")
    out = Path(out_path) if out_path else note_path.with_suffix(".docx")

    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = BODY_EN
    style.font.size = Pt(12)
    _set_style_fonts(style)
    style.paragraph_format.line_spacing = 1.5
    style.paragraph_format.space_after = Pt(6)
    for name in ("Heading 1", "Heading 2", "Heading 3"):
        _set_style_fonts(doc.styles[name])

    lines = text.split("\n")
    i = 0
    in_code = False
    code_buf: list[str] = []
    code_lang = ""
    skip_code_text = False

    def closing_fence(start: int) -> int:
        for j in range(start + 1, len(lines)):
            if lines[j].strip().startswith("```"):
                return j
        return len(lines) - 1

    def image_after(start: int, marker: str, window: int = 8) -> tuple[int, str] | tuple[None, None]:
        for j in range(start, min(len(lines), start + window)):
            match = re.match(r"!\[.*?\]\(([^)\n]+)\)", lines[j].strip())
            if match and marker in match.group(1).replace("\\", "/"):
                return j, match.group(1)
        return None, None

    while i < len(lines):
        raw = lines[i]
        line = raw.rstrip()

        if line.startswith("```"):
            if in_code:
                if not skip_code_text:
                    _add_code(doc, "\n".join(code_buf), code_lang)
                code_buf = []
                in_code = False
                skip_code_text = False
            else:
                lang = line.strip("`").strip()
                close = closing_fence(i)
                code = "\n".join(lines[i + 1 : close])
                # The changed example is a two-column row: changed code and its
                # real output. Render it as one unit instead of two loose pictures.
                if lang == "go-change":
                    left_line, left_rel = image_after(close + 1, "figures/change_code_", 10)
                    right_line, right_rel = image_after(close + 1, "figures/change_run_", 20)
                    if left_line is not None and right_line is not None:
                        _add_image_table(doc, note_path.parent / left_rel, note_path.parent / right_rel)
                        i = right_line + 1
                        continue
                code_lang = lang
                in_code = True
                # A rendered code figure replaces the copyable text in Word: the
                # picture is the thing the example asks the reader to look at.
                if lang.lower() in {"go", "golang"}:
                    _, rel = image_after(close + 1, "figures/code_", 6)
                    skip_code_text = rel is not None
                elif lang.lower() in {"text", ""}:
                    _, rel = image_after(close + 1, "figures/run_", 6)
                    skip_code_text = rel is not None
            i += 1
            continue
        if in_code:
            code_buf.append(raw)
            i += 1
            continue

        if not line.strip():
            i += 1
            continue

        if line.startswith("# "):
            # Real Heading style, not a big normal paragraph: without it Word's
            # navigation pane is empty, headings can't collapse, and no TOC can
            # be inserted. The look is then overridden on the run.
            p = doc.add_paragraph(style="Heading 1")
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(14)
            run = p.add_run(line[2:].strip())
            run.bold = True
            run.font.size = Pt(18)
            run.font.color.rgb = INK
            _set_cjk(run)
            i += 1
            continue

        if line.startswith("### "):
            p = doc.add_paragraph(style="Heading 3")
            p.paragraph_format.space_before = Pt(10)
            p.paragraph_format.space_after = Pt(3)
            p.paragraph_format.keep_with_next = True
            run = p.add_run(line[4:].strip())
            run.bold = True
            run.font.size = Pt(12.5)
            run.font.color.rgb = INK
            _set_cjk(run)
            i += 1
            continue

        if line.startswith("## "):
            # Sections carry the lecture's structure: one per technique.
            p = doc.add_paragraph(style="Heading 2")
            p.paragraph_format.space_before = Pt(18)
            p.paragraph_format.space_after = Pt(6)
            p.paragraph_format.keep_with_next = True
            run = p.add_run(line[3:].strip())
            run.bold = True
            run.font.size = Pt(14)
            run.font.color.rgb = ACCENT
            _set_cjk(run)
            i += 1
            continue

        # A standalone bold line is a section heading, not emphasis.
        m = re.fullmatch(r"\*\*(.+?)\*\*", line.strip())
        if m:
            p = doc.add_paragraph(style="Heading 2")
            p.paragraph_format.space_before = Pt(14)
            p.paragraph_format.space_after = Pt(4)
            # A heading must never be the last thing on a page.
            p.paragraph_format.keep_with_next = True
            run = p.add_run(m.group(1).strip())
            run.bold = True
            run.font.size = Pt(12.5)
            run.font.color.rgb = ACCENT
            _set_cjk(run)
            i += 1
            continue

        if line.strip() in {"运行结果：", "改后运行结果："}:
            # The image already carries this label in its title bar.
            if image_after(i + 1, "figures/run_" if line.strip() == "运行结果：" else "figures/change_run_", 8)[0] is not None:
                i += 1
                continue

        m = re.match(r"!\[(.*?)\]\(([^)\n]+)\)", line.strip())
        if m:
            caption, rel = m.group(1), m.group(2)
            normalized = rel.replace("\\", "/")
            image_path = note_path.parent / rel
            if "figures/code_" in normalized or "figures/run_" in normalized:
                _add_image(doc, image_path, caption, width_in=6.0)
            elif "figures/change_code_" in normalized or "figures/change_run_" in normalized:
                _add_image(doc, image_path, caption, width_in=2.85)
            else:
                _add_image(doc, image_path, caption)
            i += 1
            continue

        if line.lstrip().startswith(">"):
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Pt(14)
            run = p.add_run(line.lstrip("> ").strip())
            run.italic = True
            run.font.size = Pt(10)
            run.font.color.rgb = MUTED
            _set_cjk(run)
            i += 1
            continue

        if re.match(r"^\s*[-*]\s+", line):
            p = doc.add_paragraph(style="List Bullet")
            p.paragraph_format.space_after = Pt(3)
            _inline_runs(p, re.sub(r"^\s*[-*]\s+", "", line))
            i += 1
            continue

        if re.match(r"^\s*\d+\.\s+", line):
            # Numbered by hand instead of with List Number: python-docx shares one
            # numbering definition across the document, so five separate lists
            # would run 1,2,3,4,5,6...16 instead of restarting at 1 each time.
            number = re.match(r"^\s*(\d+)\.\s+", line).group(1)
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Pt(21)
            p.paragraph_format.first_line_indent = Pt(-21)
            p.paragraph_format.space_after = Pt(3)
            p.add_run(f"{number}. ").bold = True
            _inline_runs(p, re.sub(r"^\s*\d+\.\s+", "", line))
            i += 1
            continue

        if line.strip() in {"---", "***"}:
            doc.add_paragraph()
            i += 1
            continue

        p = doc.add_paragraph()
        _inline_runs(p, line)
        # "什么时候用" introduces the figure right below it; splitting them is
        # what makes a note feel like loose fragments.
        if line.startswith("什么时候用"):
            p.paragraph_format.keep_with_next = True
        i += 1

    if in_code and code_buf:
        _add_code(doc, "\n".join(code_buf), code_lang)

    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out))
    return out


def docx_summary(path: Path) -> dict[str, Any]:
    return {"docx": str(path), "bytes": path.stat().st_size if path.exists() else 0}
