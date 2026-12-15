"""把 Markdown 说明文档转成排版规整的 DOCX（仅覆盖本项目用到的语法子集）。

支持：# 标题（1-4 级）、段落（含 **粗体** 与 `代码`）、无序/有序列表、表格、``` 代码块、> 引用、--- 分隔线。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

HEAD_FONT = "微软雅黑"
BODY_FONT = "宋体"
CODE_FONT = "Consolas"
INK = RGBColor(0x1F, 0x29, 0x37)
MUTED = RGBColor(0x5B, 0x66, 0x77)


def set_run_font(run, name: str, size: float | None = None, bold: bool | None = None, color=None, italic=None):
    run.font.name = name
    run._element.rPr.rFonts.set(qn("w:eastAsia"), name)
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.font.bold = bold
    if italic is not None:
        run.font.italic = italic
    if color is not None:
        run.font.color.rgb = color


def shade(cell, hex_fill: str) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_fill)
    tcPr.append(shd)


def setup(doc: Document) -> None:
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21.0), Cm(29.7)
    sec.left_margin = sec.right_margin = Cm(2.6)
    sec.top_margin = sec.bottom_margin = Cm(2.4)
    normal = doc.styles["Normal"]
    normal.font.name = BODY_FONT
    normal.font.size = Pt(10.5)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), BODY_FONT)
    normal.paragraph_format.line_spacing = 1.45
    normal.paragraph_format.space_after = Pt(5)


INLINE = re.compile(r"(\*\*[^*]+\*\*|`[^`]+`)")


def rich(par, text: str, size: float = 10.5, color=INK) -> None:
    for part in INLINE.split(text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            run = par.add_run(part[2:-2])
            set_run_font(run, BODY_FONT, size, bold=True, color=color)
        elif part.startswith("`") and part.endswith("`") and len(part) > 2:
            run = par.add_run(part[1:-1])
            set_run_font(run, CODE_FONT, size - 1, color=RGBColor(0xB3, 0x2D, 0x2D))
        else:
            run = par.add_run(part)
            set_run_font(run, BODY_FONT, size, color=color)


def add_heading(doc: Document, level: int, text: str) -> None:
    sizes = {1: 20, 2: 15, 3: 12.5, 4: 11}
    par = doc.add_paragraph()
    par.paragraph_format.space_before = Pt(14 if level <= 2 else 10)
    par.paragraph_format.space_after = Pt(6)
    par.paragraph_format.keep_with_next = True
    run = par.add_run(text)
    set_run_font(run, HEAD_FONT, sizes.get(level, 11), bold=True, color=INK)
    if level == 1:
        par.alignment = WD_ALIGN_PARAGRAPH.CENTER


def add_table(doc: Document, rows: list[list[str]]) -> None:
    head, body = rows[0], rows[1:]
    table = doc.add_table(rows=1, cols=len(head))
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    trPr = table.rows[0]._tr.get_or_add_trPr()
    th = OxmlElement("w:tblHeader")
    th.set(qn("w:val"), "true")
    trPr.append(th)
    for i, h in enumerate(head):
        cell = table.rows[0].cells[i]
        cell.text = ""
        par = cell.paragraphs[0]
        par.paragraph_format.space_after = Pt(2)
        rich(par, h, size=9.5, color=INK)
        for run in par.runs:
            run.font.bold = True
        shade(cell, "EEF2F7")
    for row in body:
        cells = table.add_row().cells
        cant = OxmlElement("w:cantSplit")
        table.rows[-1]._tr.get_or_add_trPr().append(cant)
        for i, val in enumerate(row[: len(head)]):
            par = cells[i].paragraphs[0]
            par.paragraph_format.space_after = Pt(2)
            par.paragraph_format.line_spacing = 1.2
            rich(par, val, size=9.5)
    doc.add_paragraph().paragraph_format.space_after = Pt(2)


def add_code(doc: Document, lines: list[str]) -> None:
    for line in lines:
        par = doc.add_paragraph()
        par.paragraph_format.space_after = Pt(0)
        par.paragraph_format.left_indent = Cm(0.5)
        par.paragraph_format.line_spacing = 1.1
        run = par.add_run(line if line else " ")
        set_run_font(run, CODE_FONT, 9, color=RGBColor(0x33, 0x3B, 0x48))
        pPr = par._p.get_or_add_pPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:fill"), "F5F7FA")
        pPr.append(shd)
    doc.add_paragraph().paragraph_format.space_after = Pt(2)


def convert(md_text: str, out_path: Path, title: str) -> None:
    doc = Document()
    setup(doc)
    lines = md_text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("```"):
            block = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                block.append(lines[i])
                i += 1
            add_code(doc, block)
            i += 1
            continue
        if stripped.startswith("|") and i + 1 < len(lines) and set(lines[i + 1].strip()) <= set("|-: "):
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                raw = lines[i].strip().strip("|")
                if not set(raw) <= set("-: |"):
                    rows.append([c.strip() for c in raw.split("|")])
                i += 1
            if rows:
                add_table(doc, rows)
            continue
        if stripped.startswith("#"):
            level = len(stripped) - len(stripped.lstrip("#"))
            add_heading(doc, min(level, 4), stripped[level:].strip())
            i += 1
            continue
        if stripped in ("---", "***"):
            par = doc.add_paragraph()
            pPr = par._p.get_or_add_pPr()
            pbdr = OxmlElement("w:pBdr")
            bottom = OxmlElement("w:bottom")
            bottom.set(qn("w:val"), "single")
            bottom.set(qn("w:sz"), "6")
            bottom.set(qn("w:color"), "D6DDE6")
            pbdr.append(bottom)
            pPr.append(pbdr)
            i += 1
            continue
        if stripped.startswith(">"):
            par = doc.add_paragraph()
            par.paragraph_format.left_indent = Cm(0.6)
            rich(par, stripped.lstrip("> ").strip(), size=10, color=MUTED)
            i += 1
            continue
        m = re.match(r"^(\s*)([-*])\s+(.*)$", line)
        if m:
            par = doc.add_paragraph()
            par.paragraph_format.left_indent = Cm(0.75)
            par.paragraph_format.first_line_indent = Cm(-0.3)
            rich(par, "• " + m.group(3))
            i += 1
            continue
        m = re.match(r"^(\s*)(\d+)\.\s+(.*)$", line)
        if m:
            par = doc.add_paragraph()
            par.paragraph_format.left_indent = Cm(0.75)
            par.paragraph_format.first_line_indent = Cm(-0.45)
            rich(par, f"{m.group(2)}. {m.group(3)}")
            i += 1
            continue
        if stripped:
            par = doc.add_paragraph()
            par.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            rich(par, stripped)
        i += 1

    doc.core_properties.title = title
    doc.core_properties.author = "姓名已脱敏"
    doc.save(out_path)
    print("已生成", out_path, len(doc.paragraphs), "段", len(doc.tables), "表")


def main() -> None:
    src = Path(sys.argv[1] if len(sys.argv) > 1 else "项目全景说明.md")
    out = Path(sys.argv[2] if len(sys.argv) > 2 else src.with_suffix(".docx"))
    convert(src.read_text(encoding="utf-8"), out, src.stem)


if __name__ == "__main__":
    main()
