"""课程文档文本抽取：把上传的课件统一解析成纯文本。

上传白名单包含 pdf / docx / doc / pptx / ppt / md / txt，但索引时此前是
直接按 UTF-8 读取文件 —— 对二进制格式只会读出乱码。这里按扩展名分发到
对应解析器，供 ``vector_db.views.reindex`` 分块与向量化。

各格式约定：
- ``.pptx``：python-pptx 逐页抽取文本框（``shape.has_text_frame``），按页内
  顺序以换行拼接，**不包含**表格与演讲者备注 —— 与现有 course_2 知识库
  （23 篇讲义 → 112 个分块、49,552 字符）的构建方式一致，重新索引可复现原语料。
- ``.docx``：zipfile + ElementTree 直接读 ``word/document.xml``，抽取段落与
  表格文本，不依赖 python-docx。
- ``.pdf``：pypdf 逐页 ``extract_text()``；未安装时给出明确提示。
- ``.txt`` / ``.md``：按 UTF-8 读取，失败回退 GB18030。
- ``.ppt`` / ``.doc``：旧版二进制格式暂不支持，提示另存为新格式。
"""
from __future__ import annotations

import os
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

SUPPORTED_EXTENSIONS = {".pptx", ".docx", ".pdf", ".txt", ".md"}
LEGACY_EXTENSIONS = {".ppt", ".doc"}


class DocumentParseError(Exception):
    """文档无法解析：格式不支持、解析库缺失或文件损坏。"""


def extract_text(path: str) -> str:
    """按扩展名抽取文档纯文本；失败抛 :class:`DocumentParseError`。"""
    ext = os.path.splitext(path)[1].lower()
    if not os.path.isfile(path):
        raise DocumentParseError("文件不存在")
    if ext in (".txt", ".md"):
        return _extract_text_file(path)
    if ext == ".pptx":
        return _extract_pptx(path)
    if ext == ".docx":
        return _extract_docx(path)
    if ext == ".pdf":
        return _extract_pdf(path)
    if ext in LEGACY_EXTENSIONS:
        raise DocumentParseError(
            f"暂不支持旧版二进制格式 {ext}，请另存为 {ext}x 后再上传"
        )
    raise DocumentParseError(f"不支持的文档格式：{ext or '(无扩展名)'}")


# ── 纯文本 ───────────────────────────────────────────────
def _extract_text_file(path: str) -> str:
    raw = Path(path).read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="ignore")


# ── PPTX ────────────────────────────────────────────────
def _extract_pptx(path: str) -> str:
    try:
        from pptx import Presentation
    except ImportError as exc:  # pragma: no cover - 依赖缺失时的兜底
        raise DocumentParseError("PPTX 解析需要安装 python-pptx（pip install python-pptx）") from exc

    try:
        presentation = Presentation(path)
    except Exception as exc:  # noqa: BLE001 - pptx 抛异常类型较多
        raise DocumentParseError(f"PPTX 解析失败：{exc}") from exc

    parts: list[str] = []
    for slide in presentation.slides:
        for shape in slide.shapes:
            # 只取顶层文本框，不含表格与备注（与既有知识库保持一致）
            if shape.has_text_frame:
                text = (shape.text_frame.text or "").strip()
                if text:
                    parts.append(text)
    return "\n".join(parts)


# ── DOCX ────────────────────────────────────────────────
def _docx_paragraph_text(paragraph) -> str:
    return "".join(node.text or "" for node in paragraph.iter(W_NS + "t"))


def _extract_docx(path: str) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            document_xml = archive.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError) as exc:
        raise DocumentParseError("DOCX 文件损坏或不是有效的 Word 文档") from exc

    try:
        root = ET.fromstring(document_xml)
    except ET.ParseError as exc:
        raise DocumentParseError(f"DOCX XML 解析失败：{exc}") from exc

    body = root.find(W_NS + "body")
    if body is None:
        return ""

    lines: list[str] = []
    for child in body:
        if child.tag == W_NS + "p":
            text = _docx_paragraph_text(child).strip()
            if text:
                lines.append(text)
        elif child.tag == W_NS + "tbl":
            for row in child.findall(W_NS + "tr"):
                cells = []
                for cell in row.findall(W_NS + "tc"):
                    cell_text = " ".join(
                        _docx_paragraph_text(p) for p in cell.findall(W_NS + "p")
                    ).strip()
                    cells.append(cell_text)
                if any(cells):
                    lines.append(" | ".join(cells))
    return "\n".join(lines)


# ── PDF ─────────────────────────────────────────────────
def _extract_pdf(path: str) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise DocumentParseError("PDF 解析需要安装 pypdf（pip install pypdf）") from exc

    try:
        reader = PdfReader(path)
        pages = [(page.extract_text() or "").strip() for page in reader.pages]
    except Exception as exc:  # noqa: BLE001 - pypdf 抛异常类型较多
        raise DocumentParseError(f"PDF 解析失败：{exc}") from exc
    return "\n".join(page for page in pages if page)
