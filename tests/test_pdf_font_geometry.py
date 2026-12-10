import io
import math
import tempfile
import unittest
import zipfile
from pathlib import Path

import fitz
from fontTools.subset import Subsetter
from fontTools.ttLib import TTFont
from PIL import Image, ImageChops, ImageFilter, ImageStat

from officertools.engine.common import Job
from officertools.engine.dispatch import run
from officertools.engine.pdf_fonts import PdfFonts
from officertools.engine.pdf_layers import page_objects


class PdfFontGeometryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.pdf = self.root / "axes.pdf"
        font = TTFont(io.BytesIO(fitz.Font("cjk").buffer))
        subset = Subsetter()
        subset.populate(text="文字 Hgjy 0123456789")
        subset.subset(font)
        output = io.BytesIO()
        font.save(output)
        self.font = output.getvalue()

    def tearDown(self):
        self.temp.cleanup()

    def source(self, matrices, clip=False, font=None):
        with fitz.open() as document:
            for n, values in enumerate(matrices):
                page = document.new_page(width=500, height=400)
                page.insert_font(fontname="Original", fontbuffer=font or self.font)
                point = fitz.Point(250, 160)
                page.insert_text(point, "文字 Hgjy " + str(n), fontsize=24, fontname="Original",
                                 morph=(point, fitz.Matrix(*values, 0, 0)))
                if clip:
                    stream = page.get_contents()[-1]
                    document.update_stream(stream, b"q 250 200 45 80 re W n\n" +
                                           document.xref_stream(stream) + b"\nQ")
            document.save(self.pdf)

    @staticmethod
    def characters(page):
        return [(char["c"], char["origin"]) for block in page.get_text("rawdict")["blocks"]
                for line in block.get("lines", []) for span in line["spans"] for char in span["chars"]
                if not char["c"].isspace()]

    def roundtrip(self, tool, matrices):
        self.source(matrices)
        options = {"word-mode": "positioned"} if tool == "pdf-to-word" else {"ppt-mode": "editable"}
        result = run(Job(tool, {"file": str(self.pdf), **options}, self.root / tool))
        self.assertIn("文字变形字体", result.message)
        with zipfile.ZipFile(result.files[0]) as archive:
            self.assertFalse(any(name.startswith(("word/media/", "ppt/media/"))
                                 for name in archive.namelist()))
        rendered = run(Job("office-convert", {"files": str(result.files[0]), "fmt": "pdf"},
                           self.root / "roundtrip")).files[0]
        with fitz.open(self.pdf) as source, fitz.open(rendered) as output:
            self.assertEqual(len(source), len(output))
            for n, (before, after) in enumerate(zip(source, output)):
                wanted, actual = self.characters(before), self.characters(after)
                self.assertEqual([char for char, _ in wanted], [char for char, _ in actual])
                for (char, origin), (_, point) in zip(wanted, actual):
                    self.assertLess(math.dist(origin, point), .4, (tool, n, char, origin, point))
                a, b = before.get_pixmap(dpi=300), after.get_pixmap(dpi=300)
                first = Image.frombytes("RGB", (a.width, a.height), a.samples)
                second = Image.frombytes("RGB", (b.width, b.height), b.samples)
                bounds = ImageChops.difference(first, Image.new("RGB", first.size, "white")).getbbox()
                first, second = first.crop(bounds), second.crop(bounds)

                def outside_neighbours(left, right):
                    low = right.filter(ImageFilter.MinFilter(3))
                    high = right.filter(ImageFilter.MaxFilter(3))
                    return ImageChops.add(ImageChops.subtract(left, high), ImageChops.subtract(low, left))

                error = ImageChops.lighter(outside_neighbours(first, second), outside_neighbours(second, first))
                self.assertLess(max(ImageStat.Stat(error).mean), 1.5, (tool, n))
                self.assertLess(max(ImageStat.Stat(ImageChops.difference(first, second)).mean), 6, (tool, n))

    def test_powerpoint_shear_reflection_and_scaling_keep_editable_measured_glyphs(self):
        self.roundtrip("pdf-to-ppt", (
            (1, 0, .4, 1), (1.6, 0, .4, 1), (-1, 0, 0, 1), (1, 0, 0, -1),
            (-1, 0, .4, 1), (.6, 0, 0, 1), (1, 0, 0, 1.5), (1, .3, 0, 1)))

    def test_word_horizontal_shear_keeps_editable_measured_glyphs(self):
        self.roundtrip("pdf-to-word", ((1, 0, .4, 1), (1.6, 0, .4, 1)))

    def test_font_preparation_does_not_bypass_text_clip_or_word_mirror_appearance(self):
        for clip, word in ((True, False), (False, True)):
            with self.subTest(clip=clip, word=word):
                self.source(((1, 0, .4, 1),) if clip else ((-1, 0, 0, 1),), clip=clip)
                with fitz.open(self.pdf) as document:
                    fonts = PdfFonts(document, [0])
                    blocks, _, images, report = page_objects(
                        document[0], word=word,
                        prepare_text=lambda blocks: fonts.apply(
                            0, blocks, geometry="word" if word else "powerpoint"))
                    self.assertEqual(report["count"], 1)
                    self.assertEqual(len(images), 1)
                    self.assertTrue(all(span["appearance_preserved"] for block in blocks
                                        for line in block.get("lines", []) for span in line["spans"]))

    def test_reused_transform_is_idempotent_and_no_subsetting_font_keeps_appearance(self):
        self.source(((1, 0, .4, 1), (1, 0, .4, 1)))
        with fitz.open(self.pdf) as document:
            fonts = PdfFonts(document, [0, 1])
            families = []
            for n in range(2):
                blocks, _, images, _ = page_objects(
                    document[n], prepare_text=lambda blocks: fonts.apply(n, blocks, geometry="powerpoint"))
                self.assertFalse(images)
                span = blocks[0]["lines"][0]["spans"][0]
                family = span["office_font"]
                fonts.apply(n, blocks, geometry="powerpoint")
                self.assertEqual(span["office_font"], family)
                families.append(family)
            self.assertEqual(families[0], families[1])
            self.assertEqual(len(fonts.geometry_records), 1)
        font = TTFont(io.BytesIO(self.font))
        font["OS/2"].fsType = 0x0108
        output = io.BytesIO()
        font.save(output)
        self.source(((1, 0, .4, 1),), font=output.getvalue())
        with fitz.open(self.pdf) as document:
            fonts = PdfFonts(document, [0])
            _, _, images, report = page_objects(
                document[0], prepare_text=lambda blocks: fonts.apply(0, blocks, geometry="powerpoint"))
            self.assertEqual(len(images), 1)
            self.assertEqual(report["count"], 1)
            self.assertFalse(fonts.geometry_records)
            self.assertIn("字体禁止子集", fonts.report())


if __name__ == "__main__":
    unittest.main()
