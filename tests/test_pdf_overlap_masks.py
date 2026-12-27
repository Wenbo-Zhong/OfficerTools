"""Opt-in, verified DeviceGray overlaps. The previous mode stays conservative."""
from pathlib import Path
import tempfile
import unittest

import fitz

from officertools.catalog import BY_ID
from officertools.engine.common import Job
from officertools.engine.pdf_layers import page_objects
from test_pdf_gray_masks import FALLBACK, HOLE, fixture

WIDE = b".6 g 20 180 120 140 re f"
OVER = b".4 g 80 180 120 140 re f"
CASES = (
    FALLBACK[0], FALLBACK[4],
    dict(left=WIDE, right=OVER, cb=.5),
    dict(left=OVER, right=WIDE, ca=.5),
    dict(left=WIDE, right=OVER, ca=.5, cb=.5),
    dict(left=WIDE, right=OVER, ca=.8, cb=.75),
    dict(left=WIDE, right=OVER, cb=.5, transfer=2),
    dict(left=HOLE, right=b".4 g 60 180 140 140 re f", cb=.5),
    dict(left=b".6 g 20 180 m 140 180 l 110 320 l 20 320 l h f", right=OVER, cb=.5),
    dict(left=b".6 g 20 180 m 140 180 l 140 240 l 140 290 90 320 20 320 c h f", right=OVER, cb=.5),
    dict(left=b"20 180 120 140 re W n .6 g 20 180 180 140 re f", right=OVER, cb=.5),
    dict(left=WIDE, right=OVER+b" .8 g 110 180 60 140 re f", cb=.5),
    dict(left=WIDE, right=b".4 g 20 180 180 140 re f"),
    dict(left=WIDE, right=b".4 g q .8 g 110 180 60 140 re f Q 80 180 120 140 re f", cb=.5),
    dict(left=WIDE, right=b"1 0 0 1 -10 0 cm .4 g 90 180 120 140 re f", cb=.5),
)
EXPECTED = (
    [102, 153], [102, 153], [51, 127, 153], [51, 153], [51, 76, 89],
    [76, 107, 122], [10, 63, 91], [51, 127, 153], [51, 127, 153],
    [51, 127, 153], [51, 127, 153], [51, 127, 153, 165], [102],
    [51, 102, 127, 140, 153], [51, 127, 153],
)
STRIPES = b".995 g " + b" ".join(
    f"{24.25+6*i} 180 3 140 re f".encode("ascii") for i in range(29))
# Keep the previous thin overlaps (including a sliver inside a hole) and
# all unverified mask types, then exercise the same guards on broad overlaps.
REJECT = FALLBACK[1:4] + FALLBACK[5:] + tuple(
    dict(left=WIDE, right=OVER, **options) for options in (
        dict(ca=0), dict(cb=0), dict(knockout=True), dict(blend="/Multiply"),
        dict(space="/DeviceRGB"), dict(alpha=.5), dict(bc=.5))
) + (dict(left=b".999 g 20 180 180 140 re f", right=STRIPES),
     dict(left=WIDE, right=b"0 g 80 180 120 140 re f"),
     dict(left=WIDE, right=OVER + b" .3 g 120 180 .25 140 re f", cb=.5))


class OverlapMaskTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.pdf = Path(temp.name) / "mask.pdf"

    def test_legacy_and_new_jobs_default_to_original_mode(self):
        for name in ("pdf-to-word", "pdf-to-ppt"):
            field, = (f for f in BY_ID[name].fields if f.key == "extended-edit")
            self.assertEqual((field.kind, field.default), ("check", "0"))
            self.assertFalse(Job(name, {}, self.pdf.parent).flag(field.key))

    def test_paint_order_clips_and_transfer_once_after_compositing(self):
        fixture(self.pdf, CASES)
        with fitz.open(self.pdf) as doc:
            self.assertEqual(len(doc), len(CASES))
            self.assertEqual(len(EXPECTED), len(CASES))
            for page in doc:
                for word in (False, True):
                    with self.subTest(page=page.number, word=word):
                        _, shapes, images, report = page_objects(page, word=word, extended=True)
                        self.assertEqual(images, [], report)
                        self.assertEqual(report["count"], 0)
                        fields = shapes[1:-1]
                        self.assertEqual(sorted(round(255*s["fill_opacity"]) for s in fields),
                                         EXPECTED[page.number])
                        self.assertTrue(all(tuple(s["fill"]) == (1, 0, 0) for s in fields))
                        if page.number in (2, 3, 6):
                            spans = sorted((s["rect"].x0, s["rect"].x1,
                                            round(255*s["fill_opacity"])) for s in fields)
                            self.assertEqual(spans, {
                                2: [(20, 80, 153), (80, 140, 127), (140, 200, 51)],
                                3: [(20, 140, 153), (140, 200, 51)],
                                6: [(20, 80, 91), (80, 140, 63), (140, 200, 10)],
                            }[page.number])

    def test_local_fallback_preserves_neighbours(self):
        for cases, extended in ((CASES, False), (REJECT, True)):
            fixture(self.pdf, cases)
            with fitz.open(self.pdf) as doc:
                self.assertEqual(len(doc), len(cases))
                for page in doc:
                    for word in (False, True):
                        with self.subTest(page=page.number, word=word, extended=extended):
                            _, shapes, images, report = page_objects(page, word=word, extended=extended)
                            self.assertEqual((len(shapes), len(images)), (2, 1))
                            self.assertEqual((report["scope"], report["count"]), ("objects", 1))

    def test_stripe_density_uses_visible_source_not_the_mask_bbox(self):
        from pypdf.generic import NameObject
        from test_pdf_gray_masks import mask_page
        from test_pdf_layers import PdfLayerTests, array

        source = PdfLayerTests()
        source.setUp()
        self.addCleanup(source.tearDown)
        mask_page(source, left=b".999 g 20 180 180 140 re f", right=STRIPES)
        mask_page(source, left=b".999 g 0 0 1000 1000 re f", right=STRIPES)
        resources = source.writer.pages[1]["/Resources"]
        form = resources["/ExtGState"]["/M"]["/SMask"]["/G"]
        form[NameObject("/BBox")] = array([0, 0, 1000, 1000])
        source.save()
        with fitz.open(source.pdf) as doc:
            self.assertEqual(doc[0].get_pixmap(dpi=144).digest, doc[1].get_pixmap(dpi=144).digest)
            for page in doc:
                for word in (False, True):
                    _, shapes, images, report = page_objects(page, word=word, extended=True)
                    self.assertEqual((len(shapes), len(images), report["scope"]), (2, 1, "objects"))
