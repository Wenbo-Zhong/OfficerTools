"""Opt-in vertical Word columns with independently verified glyph ink."""
import io
import tempfile
import unittest
from pathlib import Path

import fitz
from fontTools.subset import Subsetter
from fontTools.ttLib import TTFont

from officertools.engine.pdf_fonts import PdfFonts
from officertools.engine.pdf_layers import page_objects
from officertools.engine.pdf_vertical import review_word_vertical


FIRST = (250, "文1字2文3")
SECOND = (229, "1字2文3字")
CASES = (
    ((FIRST, SECOND), 0),
    ((FIRST, SECOND, (208, "字2文3字1")), 0),
    (((250, "文字（）。、：！？123Agy"),), -3),
    ((FIRST, SECOND), -3),
    (((250, "123A123"), (231, "321A321")), -2),
    (((250, "1231"),), -3),
)
REJECT = ("touching", "compressed", "slight", "clip", "covered", "invisible",
          "white", "translucent", "fractional", "reverse", "too_large")


def fixture(path, negative=False, side=500):
    font = TTFont(io.BytesIO(fitz.Font("cjk").buffer), recalcTimestamp=False)
    subset = Subsetter()
    subset.populate(text="文字（）。、：！？123Agy")
    subset.subset(font)
    buf = io.BytesIO()
    font.save(buf)
    with fitz.open() as doc:
        for case in REJECT if negative else CASES:
            if negative:
                lines = ((250, "文字文字"), (230, "字文字文")) if case == "touching" else (FIRST,)
                spacing = {"touching": 0, "compressed": 2, "slight": -1, "reverse": 26}.get(case, -3)
            else:
                lines, spacing = case
            page = doc.new_page(width=1100 if case == "too_large" else side, height=side)
            page.insert_font(fontname="Vertical", fontbuffer=buf.getvalue(), wmode=1)
            for i, (x, text) in enumerate(lines):
                color = (1, 1, 1) if case == "white" else ((.2, .4, .6) if i % 2 else (0, 0, 0))
                page.insert_text((x, 80), text, fontname="Vertical", color=color,
                                 fontsize=24.25 if case == "fractional" else 24,
                                 fill_opacity=.5 if case == "translucent" else 1,
                                 render_mode=3 if case == "invisible" else 0)
                stream = page.get_contents()[-1]
                data = doc.xref_stream(stream)
                if spacing:
                    data = data.replace(b"BT\n", f"BT\n{spacing} Tc\n".encode("ascii"))
                if case == "clip":
                    data = b"q 250 250 12 180 re W n\n"+data+b"\nQ"
                doc.update_stream(stream, data)
            if case == "covered":
                page.draw_rect((200, 50, 290, 300), color=None, fill=(1, 1, 1))
            ref = next(x[0] for x in page.get_fonts() if x[4] == "Vertical")
            doc.xref_set_key(ref, "Encoding", "/Identity-V")
        doc.save(path, no_new_id=True)


def objects(page, fonts, extended):
    def prepare(blocks):
        fonts.apply(page.number, blocks, geometry="word")
        if extended:
            review_word_vertical(page, blocks, fonts)
    blocks, _, images, _ = page_objects(page, word=True, extended=extended, prepare_text=prepare)
    return [s for b in blocks for line in b.get("lines", ()) for s in line["spans"]], images


class VerticalOverlapTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)/"columns.pdf"

    def test_original_order_overlap_and_spaced_glyphs(self):
        fixture(self.path)
        with fitz.open(self.path) as doc:
            self.assertEqual(len(doc), len(CASES))
            fonts = PdfFonts(doc, list(range(len(doc))))
            for page, (lines, spacing) in zip(doc, CASES):
                with self.subTest(page=page.number):
                    if len(lines) > 1 and page.number != 4:
                        a, b = page.get_bboxlog()[:2]
                        self.assertTrue(fitz.Rect(a[1]).intersects(fitz.Rect(b[1])))
                    legacy, pictures = objects(page, fonts, False)
                    self.assertEqual(len(pictures), len(lines) if spacing else 0)
                    self.assertFalse(any(s.get("office_independent_ink") for s in legacy))
                    current, pictures = objects(page, fonts, True)
                    self.assertEqual(pictures, [])
                    expected = "".join(text for _, text in lines)
                    self.assertEqual("".join(s["text"] for s in current), expected)
                    self.assertEqual(len(current), len(expected) if spacing else len(lines))
                    self.assertTrue(all(s.get("office_independent_ink") for s in current))
                    self.assertFalse(any(s.get("appearance_preserved") for s in current))

    def test_ambiguous_or_hidden_paints_keep_legacy_result(self):
        fixture(self.path, negative=True)
        with fitz.open(self.path) as doc:
            self.assertEqual(len(doc), len(REJECT))
            fonts = PdfFonts(doc, list(range(len(doc))))
            for page, reason in zip(doc, REJECT):
                with self.subTest(reason=reason):
                    original, old_pictures = objects(page, fonts, False)
                    current, pictures = objects(page, fonts, True)
                    self.assertEqual(current, original)
                    self.assertEqual(pictures, old_pictures)
                    self.assertFalse(any(s.get("office_independent_ink") for s in current))
                    if reason in ("clip", "covered", "invisible", "translucent"):
                        self.assertTrue(all(s.get("appearance_preserved") for s in current))

    def test_missing_embedded_face_cannot_be_promoted(self):
        fixture(self.path)
        with fitz.open(self.path) as doc:
            fonts = PdfFonts(doc, [0], False)
            current, pictures = objects(doc[0], fonts, True)
            self.assertEqual(len(pictures), 2)
            self.assertTrue(all(s.get("appearance_preserved") for s in current))
