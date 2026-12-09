"""把 experiments/REPORT.md 转成排版好的 Word 文档。

用途：论文附录 / 交给导师的正式版实验报告。
手工解析 Markdown 的子集：标题、表格、代码块、引用块、项目符号、加粗、行内代码。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

REPO = Path(__file__).resolve().parent.parent
SRC = REPO / "experiments" / "REPORT.md"
OUT = REPO / "experiments" / "RAG检索与生成实验报告.docx"

BODY_FONT = "宋体"
HEAD_FONT = "黑体"
MONO_FONT = "Consolas"


def set_font(run, name: str, size: float | None = None, bold: bool | None = None,
             color: RGBColor | None = None):
    run.font.name = name
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    if color is not None:
        run.font.color.rgb = color
    # 中文字形必须显式指定 eastAsia，否则会回退到默认字体
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:ascii"), name)
    rfonts.set(qn("w:hAnsi"), name)
    rfonts.set(qn("w:eastAsia"), name)


def shade(cell_or_par, hex_fill: str):
    el = cell_or_par._element
    pr = el.get_or_add_tcPr() if hasattr(el, "get_or_add_tcPr") else el.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_fill)
    pr.append(shd)


def add_inline(par, text: str, base_size: float = 10.5, base_bold: bool = False):
    """处理 **粗体** 与 `代码`。"""
    tokens = re.split(r"(\*\*[^*]+\*\*|`[^`]+`)", text)
    for tok in tokens:
        if not tok:
            continue
        if tok.startswith("**") and tok.endswith("**"):
            r = par.add_run(tok[2:-2])
            set_font(r, BODY_FONT, base_size, bold=True)
        elif tok.startswith("`") and tok.endswith("`"):
            r = par.add_run(tok[1:-1])
            set_font(r, MONO_FONT, base_size - 0.5)
        else:
            r = par.add_run(tok)
            set_font(r, BODY_FONT, base_size, bold=base_bold)


def is_table_sep(line: str) -> bool:
    return bool(re.fullmatch(r"\|[\s:|-]+\|", line.strip()))


def split_row(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def main():
    md = SRC.read_text(encoding="utf-8")
    lines = md.split("\n")

    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.left_margin = sec.right_margin = Cm(2.6)
    sec.top_margin = sec.bottom_margin = Cm(2.4)

    # 默认样式
    normal = doc.styles["Normal"]
    normal.font.name = BODY_FONT
    normal.font.size = Pt(10.5)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), BODY_FONT)

    i = 0
    n = len(lines)
    first_h1_done = False

    while i < n:
        line = lines[i]
        stripped = line.strip()

        # 代码块
        if stripped.startswith("```"):
            i += 1
            buf = []
            while i < n and not lines[i].strip().startswith("```"):
                buf.append(lines[i])
                i += 1
            i += 1
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Cm(0.5)
            p.paragraph_format.space_before = Pt(4)
            p.paragraph_format.space_after = Pt(4)
            shade(p, "F2F2F2")
            for k, code_line in enumerate(buf):
                if k:
                    p.add_run("\n")
                r = p.add_run(code_line)
                set_font(r, MONO_FONT, 9)
            continue

        # 表格
        if stripped.startswith("|") and i + 1 < n and is_table_sep(lines[i + 1]):
            header = split_row(stripped)
            i += 2
            rows = []
            while i < n and lines[i].strip().startswith("|"):
                rows.append(split_row(lines[i]))
                i += 1
            cols = len(header)
            table = doc.add_table(rows=1, cols=cols)
            table.style = "Table Grid"
            table.alignment = WD_TABLE_ALIGNMENT.CENTER
            for c, txt in enumerate(header):
                cell = table.rows[0].cells[c]
                cell.text = ""
                par = cell.paragraphs[0]
                par.alignment = WD_ALIGN_PARAGRAPH.CENTER
                add_inline(par, txt, 9.5, base_bold=True)
                shade(cell, "DCE6F1")
            for row in rows:
                cells = table.add_row().cells
                for c in range(cols):
                    txt = row[c] if c < len(row) else ""
                    cells[c].text = ""
                    add_inline(cells[c].paragraphs[0], txt, 9.5)
            doc.add_paragraph()
            continue

        # 标题
        m = re.match(r"^(#{1,4})\s+(.*)$", stripped)
        if m:
            level = len(m.group(1))
            text = m.group(2).strip()
            if level == 1 and not first_h1_done:
                first_h1_done = True
                p = doc.add_paragraph()
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                r = p.add_run(text)
                set_font(r, HEAD_FONT, 20, bold=True)
                p.paragraph_format.space_after = Pt(6)
            elif level == 2:
                p = doc.add_paragraph()
                p.paragraph_format.space_before = Pt(14)
                p.paragraph_format.space_after = Pt(6)
                r = p.add_run(text)
                set_font(r, HEAD_FONT, 14, bold=True, color=RGBColor(0x1F, 0x3B, 0x63))
            elif level == 3:
                p = doc.add_paragraph()
                p.paragraph_format.space_before = Pt(10)
                p.paragraph_format.space_after = Pt(4)
                r = p.add_run(text)
                set_font(r, HEAD_FONT, 12, bold=True)
            else:
                p = doc.add_paragraph()
                r = p.add_run(text)
                set_font(r, HEAD_FONT, 11, bold=True)
            i += 1
            continue

        # 引用块
        if stripped.startswith(">"):
            buf = []
            while i < n and lines[i].strip().startswith(">"):
                buf.append(lines[i].strip().lstrip(">").strip())
                i += 1
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Cm(0.8)
            p.paragraph_format.space_before = Pt(6)
            p.paragraph_format.space_after = Pt(6)
            shade(p, "F7F7F7")
            for k, bl in enumerate(buf):
                if not bl:
                    continue
                if k:
                    p.add_run("\n")
                add_inline(p, bl, 10)
            continue

        # 分隔线
        if re.fullmatch(r"-{3,}", stripped):
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(2)
            p.paragraph_format.space_after = Pt(2)
            pPr = p._element.get_or_add_pPr()
            pbdr = OxmlElement("w:pBdr")
            bottom = OxmlElement("w:bottom")
            bottom.set(qn("w:val"), "single")
            bottom.set(qn("w:sz"), "6")
            bottom.set(qn("w:color"), "AAAAAA")
            pbdr.append(bottom)
            pPr.append(pbdr)
            i += 1
            continue

        # 项目符号 / 编号
        m = re.match(r"^(\s*)[-*]\s+(.*)$", line)
        if m:
            indent = len(m.group(1)) // 2
            p = doc.add_paragraph(style="List Bullet" if indent == 0 else "List Bullet 2")
            add_inline(p, m.group(2))
            i += 1
            continue

        m = re.match(r"^(\s*)\d+\.\s+(.*)$", line)
        if m:
            p = doc.add_paragraph(style="List Number")
            add_inline(p, m.group(2))
            i += 1
            continue

        # 空行
        if not stripped:
            i += 1
            continue

        # 普通段落
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(4)
        p.paragraph_format.line_spacing = 1.25
        add_inline(p, stripped)
        i += 1

    OUT.parent.mkdir(parents=True, exist_ok=True)
    doc.save(OUT)
    print(f"已生成 {OUT}")

    # 校验：重新打开确认段落数、表格数与关键内容（表格文字也要扫，否则会误报）
    check = Document(OUT)
    paras = len(check.paragraphs)
    tables = len(check.tables)
    chunks = [p.text for p in check.paragraphs]
    for t in check.tables:
        for row in t.rows:
            for cell in row.cells:
                chunks.append(cell.text)
    text = "\n".join(chunks)
    keys = ["96.83", "0.9103", "98.21", "4.286", "数据修订说明"]
    missing = [k for k in keys if k not in text]
    print(f"校验：段落 {paras}，表格 {tables}")
    print(f"关键数字缺失：{missing if missing else '无'}")
    if missing:
        sys.exit(1)


if __name__ == "__main__":
    main()
