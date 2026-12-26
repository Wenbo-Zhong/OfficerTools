import math
import tempfile
import unittest
import zipfile
from pathlib import Path

import fitz

from officertools.engine.common import Job
from officertools.engine.dispatch import run


class PdfTextLayoutTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.pdf = self.root/"text.pdf"

    def tearDown(self):
        self.temp.cleanup()

    @staticmethod
    def spans(page):
        return {span["text"]: (line["dir"], span)
                for block in page.get_text("dict")["blocks"]
                for line in block.get("lines", []) for span in line["spans"]}

    def check_roundtrip(self, powerpoint_only=False):
        for tool, opts in (("pdf-to-word", {"word-mode": "positioned"}),
                           ("pdf-to-ppt", {"ppt-mode": "editable"})):
            if powerpoint_only and tool == "pdf-to-word":
                continue
            with self.subTest(tool=tool):
                result = run(Job(tool, {"file": str(self.pdf), **opts}, self.root/tool))
                with zipfile.ZipFile(result.files[0]) as archive:
                    self.assertFalse(any(name.startswith(("word/media/", "ppt/media/"))
                                         for name in archive.namelist()))
                converted = run(Job("office-convert", {"files": str(result.files[0]), "fmt": "pdf"},
                                    self.root/(tool+"-roundtrip"))).files[0]
                with fitz.open(self.pdf) as source, fitz.open(converted) as output:
                    self.assertEqual(len(source), len(output))
                    for original, rendered in zip(source, output):
                        before, after = self.spans(original), self.spans(rendered)
                        self.assertEqual(set(after), set(before))
                        for text, (direction, span) in before.items():
                            actual_direction, actual = after[text]
                            self.assertLess(math.dist(span["origin"], actual["origin"]), .4,
                                            (tool, text, span["origin"], actual["origin"]))
                            self.assertLess(math.dist(direction, actual_direction), .001, (tool, text))
                            self.assertAlmostEqual(span["size"], actual["size"], delta=.06)

    def test_embedded_chinese_and_standard_fonts_keep_measured_baselines(self):
        with fitz.open() as document:
            page = document.new_page(width=600, height=800)
            page.insert_font(fontname="CJK", fontbuffer=fitz.Font("cjk").buffer)
            for i, (font, text) in enumerate((("helv", "Helvetica Hgjy"), ("cour", "Courier Hgjy"),
                                              ("tiro", "Times Hgjy"), ("CJK", "中文行距 Hgjy"))):
                for j, size in enumerate((14, 24)):
                    page.insert_text((30+280*j, 70+150*i), text+str(size), fontsize=size, fontname=font)
            document.subset_fonts()
            document.save(self.pdf)
        self.check_roundtrip()

    def test_powerpoint_oblique_vertical_and_inverted_text_keep_baseline_and_direction(self):
        with fitz.open() as document:
            page = document.new_page(width=600, height=800)
            for i, rotation in enumerate((0, 30, -30, 90, 180, 270)):
                origin = fitz.Point(130+300*(i % 2), 130+240*(i//2))
                page.insert_text(origin, "Rotate "+str(rotation), fontsize=18,
                                 morph=(origin, fitz.Matrix(rotation)))
            document.save(self.pdf)
        self.check_roundtrip(powerpoint_only=True)
        # Writer imports Word textboxes into nonrotating text frames (tdf#82627).
        # Keep native Word text/rotation and report this interoperability limit;
        # do not quietly turn all rotated text into uneditable page images.
        result = run(Job("pdf-to-word", {"file": str(self.pdf), "word-mode": "positioned"},
                         self.root/"rotated-word"))
        self.assertIn("第 1 页保留原生旋转文本框，部分阅读器会忽略框内文字旋转，请在 Microsoft Word 中核对。",
                      result.message)
        self.assertNotIn("LibreOffice", result.message)
        with zipfile.ZipFile(result.files[0]) as archive:
            xml = archive.read("word/document.xml")
            self.assertIn(b"Rotate 90", xml)
            self.assertIn(b'rot="16200000"', xml)
            self.assertFalse(any(name.startswith("word/media/") for name in archive.namelist()))

    def test_pdf_character_spacing_kerning_and_word_spacing_keep_glyph_origins(self):
        with fitz.open() as document:
            page = document.new_page(width=400, height=500)
            page.insert_text((30, 50), "font resource", fontsize=20)
            document.update_stream(page.get_contents()[-1], b"""
                BT /helv 20 Tf 30 450 Td [(AV) -700 (gap)] TJ ET
                BT /helv 20 Tf 3 Tc 30 350 Td (Wide text) Tj ET
                BT /helv 20 Tf 0 Tc 10 Tw 30 250 Td (Word space) Tj ET
                BT /helv 20 Tf 0 Tw 30 150 Td [(T) 130 (ight)] TJ ET
            """)
            document.save(self.pdf)

        def characters(page):
            values = [(char["c"], char["origin"]) for block in page.get_text("rawdict")["blocks"]
                      for line in block.get("lines", []) for span in line["spans"]
                      for char in span["chars"] if not char["c"].isspace()]
            return sorted(values, key=lambda value: (round(value[1][1]), value[1][0]))

        for tool, opts in (("pdf-to-word", {"word-mode": "positioned"}),
                           ("pdf-to-ppt", {"ppt-mode": "editable"})):
            with self.subTest(tool=tool):
                result = run(Job(tool, {"file": str(self.pdf), **opts}, self.root/tool))
                with zipfile.ZipFile(result.files[0]) as archive:
                    self.assertFalse(any(name.startswith(("word/media/", "ppt/media/"))
                                         for name in archive.namelist()))
                converted = run(Job("office-convert", {"files": str(result.files[0]), "fmt": "pdf"},
                                    self.root/(tool+"-spaced"))).files[0]
                with fitz.open(self.pdf) as source, fitz.open(converted) as output:
                    before, after = characters(source[0]), characters(output[0])
                    self.assertEqual([char for char, _ in after], [char for char, _ in before])
                    for (char, origin), (_, actual) in zip(before, after):
                        self.assertLess(math.dist(origin, actual), .5, (tool, char, origin, actual))

    def test_word_nonuniform_scaling_keeps_true_font_height_and_readable_runs(self):
        from officertools.engine.pdf_text_geometry import text_blocks
        with fitz.open() as document:
            for font in ("helv", "Original"):
                page = document.new_page(width=600, height=600)
                if font == "Original":
                    page.insert_font(fontname=font, fontbuffer=fitz.Font("cjk").buffer)
                for index, matrix in enumerate((fitz.Matrix(1.6, 1), fitz.Matrix(.6, 1),
                                                 fitz.Matrix(1, 2), fitz.Matrix(1, 1.5))):
                    point = fitz.Point(100, 90+120*index)
                    text = ("Wide Hgjy" if font == "helv" else "中文宽高")+str(index)
                    page.insert_text(point, text, fontsize=24, fontname=font, morph=(point, matrix))
            document.subset_fonts()
            document.save(self.pdf)
        result = run(Job("pdf-to-word", {"file": str(self.pdf), "word-mode": "positioned"},
                         self.root/"scaled"))
        with zipfile.ZipFile(result.files[0]) as archive:
            self.assertFalse(any(name.startswith("word/media/") for name in archive.namelist()))
            xml = archive.read("word/document.xml")
            for percent in (160, 60, 50, 67):
                self.assertIn(('w:w w:val="{}"'.format(percent)).encode(), xml)
        converted = run(Job("office-convert", {"files": str(result.files[0]), "fmt": "pdf"},
                            self.root/"scaled-roundtrip")).files[0]
        with fitz.open(self.pdf) as source, fitz.open(converted) as output:
            for before, after in zip(source, output):
                def lines(page):
                    result = {}
                    for block in text_blocks(page):
                        for line in block.get("lines", []):
                            for span in line["spans"]:
                                key = round(span["origin"][1])
                                row = result.setdefault(key, {"text": "", "chars": [], "heights": []})
                                row["text"] += span["text"]
                                row["chars"].extend(span["chars"])
                                row["heights"].append(span.get("font_height", span["size"]))
                    for row in result.values():
                        row["chars"].sort(key=lambda char: char["origin"][0])
                        row["text"] = "".join(char["c"] for char in row["chars"])
                    return result
                actual, expected = lines(after), lines(before)
                self.assertEqual(set(actual), set(expected))
                for baseline, span in expected.items():
                    rendered = actual[baseline]
                    self.assertEqual(span["text"], rendered["text"])
                    for height in rendered["heights"]:
                        self.assertAlmostEqual(span["heights"][0], height, delta=.01)
                    # Whole-percent scaling is compensated with per-character
                    # spacing while source glyph positions remain measurable.
                    for wanted, got in zip(span["chars"], rendered["chars"]):
                        self.assertLess(math.dist(wanted["origin"], got["origin"]), .8, (span["text"], wanted, got))


if __name__ == "__main__":
    unittest.main()
