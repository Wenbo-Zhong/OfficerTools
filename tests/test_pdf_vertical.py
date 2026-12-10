import io
import math
import tempfile
import unittest
import zipfile
from pathlib import Path

import fitz
from fontTools.subset import Subsetter
from fontTools.ttLib import TTFont
from lxml import etree
from PIL import Image, ImageChops, ImageFilter, ImageStat

from officertools.engine.common import Job
from officertools.engine.dispatch import run
from officertools.engine.pdf_fonts import PdfFonts
from officertools.engine.pdf_layers import page_objects
from officertools.engine.pdf_text_geometry import text_blocks


class PdfVerticalTests(unittest.TestCase):
    text = "文字（）。、：！？123Agy"

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.pdf = self.root/"vertical.pdf"
        font = TTFont(io.BytesIO(fitz.Font("cjk").buffer))
        subset = Subsetter()
        subset.populate(text=self.text)
        subset.subset(font)
        output = io.BytesIO()
        font.save(output)
        self.font = output.getvalue()

    def tearDown(self):
        self.temp.cleanup()

    def source(self, angles=(0,), clip=False, reflect=False, spacing=False):
        points = {0: (250, 80), 90: (70, 250), 180: (250, 450), 270: (450, 250)}
        with fitz.open() as document:
            for angle in angles:
                page = document.new_page(width=500, height=500)
                page.insert_font(fontname="Vertical", fontbuffer=self.font, wmode=1)
                point = fitz.Point(points[angle])
                page.insert_text(point, self.text, fontsize=24, fontname="Vertical", rotate=angle,
                                 morph=(point, fitz.Matrix(-1, 1)) if reflect else None)
                reference = next(item[0] for item in page.get_fonts() if item[4] == "Vertical")
                # insert_text selects horizontal mode. Set the final actual PDF
                # resource to Identity-V, then reopen before measuring anything.
                document.xref_set_key(reference, "Encoding", "/Identity-V")
                stream = page.get_contents()[-1]
                data = document.xref_stream(stream)
                if clip:
                    data = b"q 230 250 20 150 re W n\n"+data+b"\nQ"
                if spacing:
                    data = data.replace(b"BT\n", b"BT\n3 Tc\n")
                document.update_stream(stream, data)
            document.save(self.pdf)

    @staticmethod
    def trace_chars(page):
        return [(chr(code), origin) for trace in page.get_texttrace()
                for code, glyph, origin, box in trace["chars"]]

    def assert_pixels(self, before, after):
        first, second = before.get_pixmap(dpi=300), after.get_pixmap(dpi=300)
        a = Image.frombytes("RGB", (first.width, first.height), first.samples)
        b = Image.frombytes("RGB", (second.width, second.height), second.samples)
        bounds = ImageChops.difference(a, Image.new("RGB", a.size, "white")).getbbox()
        a, b = a.crop(bounds), b.crop(bounds)

        def neighbours(left, right):
            return ImageChops.add(ImageChops.subtract(left, right.filter(ImageFilter.MaxFilter(3))),
                                  ImageChops.subtract(right.filter(ImageFilter.MinFilter(3)), left))

        error = ImageChops.lighter(neighbours(a, b), neighbours(b, a))
        self.assertLess(max(ImageStat.Stat(error).mean), 1.5)
        self.assertLess(max(ImageStat.Stat(ImageChops.difference(a, b)).mean), 6)

    def roundtrip(self, tool, angles):
        self.source(angles)
        options = {"word-mode": "positioned"} if tool == "pdf-to-word" else {"ppt-mode": "editable"}
        result = run(Job(tool, {"file": str(self.pdf), **options}, self.root/tool))
        with zipfile.ZipFile(result.files[0]) as archive:
            self.assertFalse(any(name.startswith(("word/media/", "ppt/media/")) for name in archive.namelist()))
            if tool == "pdf-to-word":
                root = etree.fromstring(archive.read("word/document.xml"))
                namespace = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
                self.assertEqual("".join(node.text or "" for node in root.findall(
                    ".//{"+namespace+"}t")), self.text)
                self.assertEqual(len(root.findall(".//{"+namespace+"}txbxContent")), 1)
        rendered = run(Job("office-convert", {"files": str(result.files[0]), "fmt": "pdf"},
                           self.root/"rendered")).files[0]
        with fitz.open(self.pdf) as source, fitz.open(rendered) as output:
            self.assertEqual(len(source), len(output))
            for before, after in zip(source, output):
                wanted, actual = self.trace_chars(before), self.trace_chars(after)
                self.assertEqual([char for char, _ in wanted], [char for char, _ in actual])
                self.assertEqual("".join(after.get_text().split()), self.text)
                for (char, origin), (_, point) in zip(wanted, actual):
                    self.assertLess(math.dist(origin, point), .4, (char, origin, point))
                self.assert_pixels(before, after)

    def test_powerpoint_four_true_vertical_directions_preserve_editable_glyphs_and_order(self):
        self.roundtrip("pdf-to-ppt", (0, 90, 180, 270))

    def test_word_vertical_column_preserves_measured_glyphs_and_source_reading_order(self):
        self.roundtrip("pdf-to-word", (0,))

    def test_word_multiple_segmented_vertical_columns_preserve_actual_reading_order(self):
        with fitz.open() as document:
            for count, split, horizontal in ((3, False, False), (3, True, False), (2, True, True)):
                page = document.new_page(width=500, height=500)
                page.insert_font(fontname="Vertical", fontbuffer=self.font, wmode=1)
                for column in range(count):
                    parts = (self.text[:6], self.text[6:]) if split else (self.text,)
                    if column:
                        parts = tuple(part[::-1] for part in parts)
                    y = 80
                    for index, part in enumerate(parts):
                        page.insert_text((400-column*100, y), part, fontname="Vertical", fontsize=24,
                                         color=(.2*index, .3*column, .2))
                        y += len(part)*24
                reference = next(item[0] for item in page.get_fonts() if item[4] == "Vertical")
                document.xref_set_key(reference, "Encoding", "/Identity-V")
                if horizontal:
                    page.insert_text((40, 35), "Horizontal heading", fontsize=16)
            document.save(self.pdf)
        result = run(Job("pdf-to-word", {"file": str(self.pdf), "word-mode": "positioned"},
                         self.root/"word"))
        with zipfile.ZipFile(result.files[0]) as archive:
            self.assertFalse(any(name.startswith("word/media/") for name in archive.namelist()))
        rendered = run(Job("office-convert", {"files": str(result.files[0]), "fmt": "pdf"},
                           self.root/"rendered")).files[0]
        with fitz.open(self.pdf) as source, fitz.open(rendered) as output:
            self.assertEqual(len(source), len(output))
            for before, after in zip(source, output):
                wanted, actual = self.trace_chars(before), self.trace_chars(after)
                self.assertEqual([char for char, _ in wanted], [char for char, _ in actual])
                for (char, origin), (_, point) in zip(wanted, actual):
                    self.assertLess(math.dist(origin, point), .4, (before.number, char, origin, point))
                self.assert_pixels(before, after)

    def test_native_horizontal_reencoding_matches_all_vertical_pixels_and_paint_origins(self):
        self.source((0, 90, 180, 270))
        with fitz.open(self.pdf) as document, fitz.open() as native:
            fonts = PdfFonts(document, list(range(4)))
            record = next(iter(fonts.records.values()))
            for n, page in enumerate(document):
                blocks = text_blocks(page)
                fonts.apply(n, blocks, geometry="powerpoint")
                target = native.new_page(width=500, height=500)
                target.insert_font(fontname="Horizontal", fontbuffer=record["data"])
                for trace in page.get_texttrace():
                    angle = round(-math.degrees(math.atan2(trace["dir"][1], trace["dir"][0])))
                    for code, glyph, origin, box in trace["chars"]:
                        target.insert_text(origin, chr(code), fontsize=trace["size"],
                                           fontname="Horizontal", rotate=angle)
                self.assertEqual(page.get_pixmap(dpi=144).samples, target.get_pixmap(dpi=144).samples)
                blocks, _, images, report = page_objects(
                    page, prepare_text=lambda blocks: fonts.apply(n, blocks, geometry="powerpoint"))
                self.assertFalse(images)
                self.assertFalse(report)
                span = blocks[0]["lines"][0]["spans"][0]
                self.assertEqual(span["seqno"], page.get_texttrace()[0]["seqno"])
                chars = span["chars"]
                for char, (code, origin) in zip(chars, self.trace_chars(page)):
                    self.assertEqual(char["c"], code)
                    self.assertLess(math.dist(char["origin"], origin), .001)
                    self.assertIn("pdf_origin", char)
                    self.assertIn("pdf_vertical_quad", char)
                    self.assertIn("pdf_advance", char)
                fonts.apply(n, blocks, geometry="powerpoint")
                self.assertIs(span["chars"], chars)

    def test_clip_reflection_and_irregular_word_advances_keep_actual_appearance(self):
        for word, clip, reflect, spacing, angles in (
                (False, True, False, False, (0,)),
                (False, False, True, False, (0,)),
                (True, False, False, True, (0,)),
                (True, False, False, False, (90,))):
            with self.subTest(word=word, clip=clip, reflect=reflect, spacing=spacing):
                self.source(angles, clip=clip, reflect=reflect, spacing=spacing)
                with fitz.open(self.pdf) as document:
                    fonts = PdfFonts(document, [0])
                    blocks, _, images, report = page_objects(
                        document[0], word=word,
                        prepare_text=lambda blocks: fonts.apply(0, blocks, geometry="word" if word else "powerpoint"))
                    self.assertEqual(len(images), 1)
                    self.assertEqual(report["count"], 1)
                    self.assertTrue(all(span["appearance_preserved"] for block in blocks
                                        for line in block.get("lines", []) for span in line["spans"]))


if __name__ == "__main__":
    unittest.main()
