"""Explicit Chinese column ordering, measured ink and actual PDF phrase searches."""
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import fitz
from PIL import Image, ImageDraw, ImageFont

from officertools.catalog import BY_ID
from officertools.engine import ocr, ocr_vertical as vr
from officertools.engine.common import Job
from officertools.engine.dispatch import run


STAGE = Path(os.environ.get("OFFICERTOOLS_OCR_STAGE", Path(__file__).resolve().parents[1]/".toolchain/release-ocr"))
HEADER = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
WORDS = ["中国人民银行", "中华人民共和国", "北京上海广州"]


def column(number, x, word):
    return (f"4\t1\t1\t1\t{number}\t0\t{x}\t10\t30\t180\t-1\t\n"
            f"5\t1\t1\t1\t{number}\t1\t{x}\t10\t30\t180\t90\t{word}\n")


def sample():
    # Same embedded open-source fallback glyphs on every OS.
    font = ImageFont.truetype(io.BytesIO(fitz.Font("china-s").buffer), 68)
    image = Image.new("RGB", (600, 780), "white")
    draw = ImageDraw.Draw(image)
    for i, word in enumerate(WORDS):
        for j, glyph in enumerate(word):
            draw.text((456-185*i, 55+94*j), glyph, font=font, fill="black")
    return image


class VerticalTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def test_default_and_conflicts(self):
        for tool in ("ocr-image", "ocr-pdf", "ocr-screen"):
            defaults = {f.key: f.default for f in BY_ID[tool].fields}
            self.assertEqual(defaults["reading-order"], "auto")
            self.assertEqual(defaults["qwen-extra-review"], "0")
        for more in ({"engine": "qwen"}, {"lang": "eng"}, {"reading-order": "unknown"}):
            job = Job("ocr-image", {"reading-order": "vertical-rtl", **more}, self.root)
            with self.assertRaises(ValueError):
                ocr.select_engine(job)

    def test_order_and_ambiguous_columns(self):
        tsv = HEADER+column(1, 30, "左边")+column(2, 120, "右边")
        for rtl, expected in ((True, ["右边", "左边"]), (False, ["左边", "右边"])):
            self.assertEqual([c["text"] for c in vr.columns(tsv, (200, 200), rtl)], expected)
        for invalid in (HEADER, tsv+column(3, 138, "重叠"), tsv+column(1, 20, "重复"),
                        tsv+column(3, 177, "越界")):
            with self.assertRaises(ValueError):
                vr.columns(invalid, (200, 200), True)

    def test_no_partition_of_joined_glyphs_or_extra_ink(self):
        image = Image.new("L", (60, 160), 255)
        image.paste(0, (6, 5, 51, 56))
        image.paste(0, (8, 84, 53, 138))
        self.assertEqual(vr.ink_boxes(image, (0, 0, 60, 160), 2),
                         [[6, 5, 51, 56], [8, 84, 53, 138]])
        self.assertEqual(vr.ink_boxes(image, (0, 0, 60, 160), 3), [])
        image.paste(0, (24, 54, 26, 86))
        self.assertEqual(vr.ink_boxes(image, (0, 0, 60, 160), 2), [])

    def test_literal_quote_does_not_swallow_the_following_column(self):
        text = HEADER + column(1, 30, '"') + column(2, 120, '"第二列"')
        self.assertEqual([c["text"] for c in vr.columns(text, (200, 200), False)], ['"', '"第二列"'])

    def test_vertical_cmap_preserves_punctuation_and_supplementary_ideographs(self):
        symbols = "中文—、−极国國𠀀。"
        image, pdf = self.root/"in.png", self.root/"out.pdf"
        Image.new("RGB", (90, 400), "white").save(image)
        chars = [{"text": c, "selection_box": [30, 20+30*n, 50, 40+30*n]} for n, c in enumerate(symbols)]
        for lang in ("chi_sim_vert", "chi_tra_vert"):
            vr._vertical_pdf(image, pdf, {"width": 90, "height": 400, "characters": chars, "model": lang}, 300)
            with fitz.open(pdf) as doc:
                self.assertEqual(doc[0].get_text().strip(), symbols)

    def test_disagreement_requires_both_models_and_isolated_glyphs(self):
        gray = Image.new("L", (40, 150), 255)
        boxes = [[1, i*50, 39, i*50+40] for i in range(3)]
        for confirm, primary, secondary, expected in (
                ("北京人", ("北", 95), ("北", 91), True),
                ("北京人", ("北", 95), ("北", 89.99), False),
                ("北京人", ("七", 96), ("北", 99), False),
                ("七京人", ("北", 98), ("北", 99), False)):
            col = {"text": "七京人", "review_text": "北京人"}
            with patch.object(vr, "_read", side_effect=[(confirm, -1), primary, secondary]):
                result = vr._resolve(gray, col, boxes, "first", ("second", "verified"), self.root/"crop.png")
            self.assertEqual(result, expected)
            self.assertEqual(col["text"], "北京人" if expected else "七京人")

    @unittest.skipUnless((STAGE/"vendor/tesseract/vertical/chi_sim_vert.traineddata").is_file(),
                         "Vertical model is not staged")
    def test_native_recognition_both_directions_text_search_and_pixel_equality(self):
        path = self.root/"竖排.png"
        image = sample()
        image.save(path, dpi=(300, 300))
        with patch("officertools.engine.common.application_root", return_value=STAGE), \
                patch.dict(os.environ, {"PATH": "", "TESSDATA_PREFIX": "missing"}):
            for order, words in (("vertical-rtl", WORDS), ("vertical-ltr", WORDS[::-1])):
                result = run(Job("ocr-image", {"files": str(path), "output": "both",
                                                "reading-order": order}, self.root/order))
                report = json.loads(next(p for p in result.files if p.suffix == ".json").read_bytes())
                self.assertEqual(report["transcript"].splitlines(), words)
                self.assertEqual("".join(c["text"] for c in report["characters"]), "".join(words))
                self.assertEqual(len(report["characters"]), 19)
                self.assertIn("level\tpage_num", report["raw_tsv"])
                self.assertEqual(report["model"], "chi_sim_vert")
                for c in report["characters"]:
                    self.assertEqual(report["transcript"][c["text_start"]:c["text_end"]], c["text"])
                    self.assertTrue(image.crop(c["box"]).convert("L").getextrema()[0] < 128)
                with fitz.open(next(p for p in result.files if p.suffix == ".pdf")) as doc:
                    page = doc[0]
                    self.assertEqual(page.get_pixmap(dpi=300).samples, image.tobytes())
                    self.assertEqual(page.get_text().splitlines(), words)
                    for word in words:
                        self.assertTrue(page.search_for(word), word)
                    glyphs = [c for b in page.get_text("rawdict")["blocks"]
                              for line in b.get("lines", []) for span in line["spans"] for c in span["chars"]]
                    self.assertEqual(len(glyphs), 19)
                    for actual, expected in zip(glyphs, report["characters"]):
                        self.assertEqual(actual["c"], expected["text"])
                        bounds = fitz.Rect(actual["bbox"])*(300/72)
                        ink = fitz.Rect(expected["box"])
                        self.assertTrue(bounds.contains((ink.tl+ink.br)/2))
                        self.assertGreater((ink & bounds).get_area()/ink.get_area(), .95)
