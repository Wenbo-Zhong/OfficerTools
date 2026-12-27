"""XML-illegal glyph mappings must not abort export or turn into guessed text."""
import io
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from docx import Document
import fitz
from fontTools.subset import Subsetter
from fontTools.ttLib import TTFont
from lxml import etree
from pptx import Presentation

from officertools.engine.common import Job
from officertools.engine.dispatch import run
from officertools.engine.pdf_text_geometry import OfficeText


def missing_glyph(path):
    font = TTFont(io.BytesIO(fitz.Font("cjk").buffer), recalcTimestamp=False)
    subset = Subsetter()
    subset.populate(text="123")
    subset.subset(font)
    stream = io.BytesIO()
    font.save(stream)
    with fitz.open() as pdf:
        page = pdf.new_page(width=500, height=500)
        xref = page.insert_font(fontname="Vertical", fontbuffer=stream.getvalue(), wmode=1)
        page.insert_text((250, 80), "1234", fontsize=24, fontname="Vertical")
        ref = page.get_contents()[-1]
        pdf.update_stream(ref, pdf.xref_stream(ref).replace(b"BT\n", b"BT\n-3 Tc\n"))
        pdf.xref_set_key(xref, "Encoding", "/Identity-V")
        pdf.save(path, no_new_id=True)


class UnmappedTextTests(unittest.TestCase):
    def test_only_xml_forbidden_characters_change(self):
        text = OfficeText()
        clean = "\t中\r\n① 汉字，emoji \U0001F600 \U00020000 \uFFFD"
        self.assertEqual(text(clean), clean)
        self.assertEqual(text.report(), "")
        for c in ("\x00", "\v", "\x08", "\x0c", "\x1f", "\ud800", "\udfff", "\ufffe", "\uffff"):
            self.assertEqual(text("A"+c+"B"), "A\uFFFDB")
        self.assertIn("替代符号", text.report())
        self.assertEqual(OfficeText().report(), "")

    def test_word_and_powerpoint_keep_missing_glyph_local(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            pdf = root/"missing.pdf"
            missing_glyph(pdf)
            before = pdf.read_bytes()
            with fitz.open(pdf) as doc:
                self.assertEqual(doc[0].get_text().rstrip(), "123\x00")
            for word, mode in ((True, "flow"), (True, "positioned"), (False, "editable")):
                for extended in ("0", "1"):
                    with self.subTest(mode=mode, extended=extended):
                        opts = {"file": str(pdf), "extended-edit": extended,
                                "word-mode" if word else "ppt-mode": mode}
                        result = run(Job("pdf-to-word" if word else "pdf-to-ppt", opts, root))
                        self.assertIn("替代符号", result.message)
                        output, = result.files
                        if word:
                            Document(output)
                        else:
                            self.assertEqual(len(Presentation(output).slides), 1)
                        with ZipFile(output) as archive:
                            name = "word/document.xml" if word else "ppt/slides/slide1.xml"
                            part = etree.fromstring(archive.read(name))
                            self.assertEqual([node.text for node in part.findall(".//{*}t")], ["123\uFFFD"])
                            self.assertEqual(len(part.findall(".//{*}pic")), int(mode != "flow"))
                            if mode == "positioned":
                                self.assertEqual(len(part.findall(".//{*}vanish")), 1)
                            elif not word:
                                self.assertEqual(part.find(".//{*}rPr//{*}alpha").get("val"), "0")
                        self.assertEqual(pdf.read_bytes(), before)
