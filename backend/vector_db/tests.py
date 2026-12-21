"""文档文本解析的单元测试（不依赖数据库）。"""
from __future__ import annotations

import tempfile
import zipfile
from pathlib import Path

from django.test import SimpleTestCase

from services.document_parser import DocumentParseError, extract_text

DOCX_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    <w:p><w:r><w:t>第一段</w:t></w:r></w:p>
    <w:p><w:r><w:t>第二段</w:t></w:r></w:p>
    <w:tbl>
      <w:tr>
        <w:tc><w:p><w:r><w:t>模型</w:t></w:r></w:p></w:tc>
        <w:tc><w:p><w:r><w:t>准确率</w:t></w:r></w:p></w:tc>
      </w:tr>
      <w:tr>
        <w:tc><w:p><w:r><w:t>SVM</w:t></w:r></w:p></w:tc>
        <w:tc><w:p><w:r><w:t>0.92</w:t></w:r></w:p></w:tc>
      </w:tr>
    </w:tbl>
    <w:p><w:r><w:t>结尾段落</w:t></w:r></w:p>
  </w:body>
</w:document>
"""


class DocumentParserTests(SimpleTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_plain_text_utf8(self):
        p = self.dir / "a.txt"
        p.write_text("你好，世界", encoding="utf-8")
        self.assertEqual(extract_text(str(p)), "你好，世界")

    def test_plain_text_gb18030_fallback(self):
        p = self.dir / "b.txt"
        p.write_bytes("中文编码回退".encode("gb18030"))
        self.assertEqual(extract_text(str(p)), "中文编码回退")

    def test_docx_paragraphs_and_tables(self):
        p = self.dir / "c.docx"
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("word/document.xml", DOCX_XML)
        text = extract_text(str(p))
        self.assertIn("第一段", text)
        self.assertIn("第二段", text)
        self.assertIn("模型 | 准确率", text)
        self.assertIn("SVM | 0.92", text)
        self.assertIn("结尾段落", text)
        self.assertEqual(text.splitlines()[0], "第一段")
        self.assertEqual(text.splitlines()[-1], "结尾段落")

    def test_pptx_text_frames_only(self):
        from pptx import Presentation
        from pptx.util import Inches

        p = self.dir / "d.pptx"
        prs = Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[5])
        box = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(4), Inches(1))
        box.text_frame.text = "第一页标题"
        slide2 = prs.slides.add_slide(prs.slide_layouts[5])
        box2 = slide2.shapes.add_textbox(Inches(1), Inches(1), Inches(4), Inches(1))
        box2.text_frame.text = "第二页内容"
        table = slide2.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(4), Inches(1)).table
        table.cell(0, 0).text = "表格内容"
        prs.save(str(p))

        text = extract_text(str(p))
        self.assertIn("第一页标题", text)
        self.assertIn("第二页内容", text)
        # 约定：与既有知识库一致，只抽文本框，不抽表格
        self.assertNotIn("表格内容", text)

    def test_legacy_ppt_rejected(self):
        p = self.dir / "old.ppt"
        p.write_bytes(b"binary")
        with self.assertRaises(DocumentParseError) as ctx:
            extract_text(str(p))
        self.assertIn(".pptx", str(ctx.exception))

    def test_unknown_extension_rejected(self):
        p = self.dir / "x.bin"
        p.write_bytes(b"binary")
        with self.assertRaises(DocumentParseError):
            extract_text(str(p))

    def test_missing_file(self):
        with self.assertRaises(DocumentParseError):
            extract_text(str(self.dir / "nope.txt"))
