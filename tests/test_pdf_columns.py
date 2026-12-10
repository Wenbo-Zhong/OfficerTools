import tempfile
import unittest
import zipfile
from pathlib import Path

import fitz
from docx import Document
from docx.oxml.ns import qn

from officertools.engine.common import Job
from officertools.engine.dispatch import run


class PdfReadingColumnsTests(unittest.TestCase):
    def test_real_eight_and_twelve_columns_keep_complete_column_reading_order(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for count in (8, 12):
                with self.subTest(columns=count):
                    source = root/("columns-"+str(count)+".pdf")
                    expected = []
                    with fitz.open() as document:
                        page = document.new_page(width=1200, height=600)
                        for column in range(count):
                            for row in range(8):
                                text = "Col{:02d}-{:02d}".format(column, row)
                                expected.append(text)
                                page.insert_text((24+1150*column/count, 100+42*row), text, fontsize=8)
                        document.save(source)
                    before = source.read_bytes()
                    result = run(Job("pdf-to-word", {"file": str(source), "word-mode": "flow",
                                                   "table-strategy": "lines"}, root/str(count)))
                    converted = Document(result.files[0])
                    values = [paragraph.text.strip() for paragraph in converted.paragraphs if paragraph.text.strip()]
                    self.assertEqual(values, expected)
                    self.assertIn(count, [int(section._sectPr.find(qn("w:cols")).get(qn("w:num"), 1))
                                          for section in converted.sections])
                    with zipfile.ZipFile(result.files[0]) as archive:
                        self.assertFalse(any(name.startswith("word/media/") for name in archive.namelist()))
                    back = run(Job("office-convert", {"files": str(result.files[0]), "fmt": "pdf"},
                                   root/("roundtrip-"+str(count))))
                    with fitz.open(back.files[0]) as document:
                        self.assertEqual(len(document), 1)
                        self.assertEqual(" ".join(page.get_text() for page in document).split(), expected)
                    self.assertEqual(source.read_bytes(), before)

    def test_explicit_text_strategy_preserves_an_entire_borderless_text_table(self):
        values = [
            ["Item", "Owner", "Stage"],
            ["Atlas", "Nora", "Ready"],
            ["Birch", "Oscar", "Review"],
            ["Cedar", "Paula", "Draft"],
            ["Dahlia", "Quinn", "Done"],
            ["Elm", "Rosa", "Queued"],
        ]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root/"borderless.pdf"
            with fitz.open() as document:
                page = document.new_page(width=500, height=400)
                for row, fields in enumerate(values):
                    for column, text in enumerate(fields):
                        page.insert_text((40+140*column, 80+30*row), text, fontsize=12)
                document.save(source)
            result = run(Job("pdf-to-word", {"file": str(source), "word-mode": "flow",
                                           "table-strategy": "text"}, root/"word"))
            converted = Document(result.files[0])
            self.assertEqual(len(converted.tables), 1)
            self.assertEqual([[cell.text for cell in row.cells] for row in converted.tables[0].rows], values)
            with zipfile.ZipFile(result.files[0]) as archive:
                self.assertFalse(any(name.startswith("word/media/") for name in archive.namelist()))
            back = run(Job("office-convert", {"files": str(result.files[0]), "fmt": "pdf"}, root/"roundtrip"))
            with fitz.open(back.files[0]) as document:
                text = " ".join(page.get_text() for page in document)
            self.assertEqual(text.split(), [value for row in values for value in row])


if __name__ == "__main__":
    unittest.main()
