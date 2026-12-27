"""Black regions in opt-in luminosity masks must be checked before removal."""
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import fitz

from officertools.engine.pdf_layers import page_objects
from officertools.engine.pdf_black_masks import black_mask_regions
from test_pdf_gray_masks import fixture
from test_pdf_overlap_masks import OVER, WIDE

BASE = b".8 g 20 180 180 140 re f"
BLACK = b"0 g 20 180 180 140 re f"
ERASE = b"0 g 80 220 60 60 re f"
RING = b"0 g 70 210 80 80 re 85 225 50 50 re f*"
CASES = (
    dict(left=BASE, right=ERASE),
    dict(left=BASE, right=ERASE, cb=.5),
    dict(left=BASE, right=ERASE, ca=.75, cb=.5),
    dict(left=BASE, right=ERASE, cb=.5, transfer=2),
    dict(left=BASE, right=ERASE+b" .6 g 90 230 40 40 re f"),
    dict(left=BASE, right=RING),
    dict(left=BASE, right=b"0 g 70 210 m 145 210 l 120 290 l 70 290 l h f"),
    dict(left=BASE, right=b"0 g 70 210 m 145 210 l 145 250 l 145 280 110 290 70 290 c h f"),
    dict(left=BASE, right=b"80 220 60 60 re W n "+BLACK),
    dict(left=BASE, right=b"1 0 0 1 -20 0 cm 0 g 100 220 60 60 re f"),
    dict(left=BLACK, right=WIDE),
    dict(left=BLACK, right=WIDE+b" "+OVER, cb=.5),
    dict(left=BASE, right=ERASE+b" .6 g 110 220 60 60 re f"),
    dict(left=BASE, right=ERASE+b" 0 g 110 220 60 60 re f", cb=.5),
)
FALLBACK = (
    dict(left=WIDE, right=b"0 g 80 180 120 140 re f"),
    dict(left=WIDE, right=b"0 g 80 180 120 140 re f", cb=.5),
    dict(left=BLACK, right=WIDE, ca=.5),
    dict(left=ERASE, right=WIDE),
    dict(left=b".8 g 20 180 180 140 re 90 230 40 40 re f*", right=ERASE),
    dict(left=BASE, right=b"0 g 100 200 .25 80 re f"),
    dict(left=BASE, right=ERASE+b" 0 g 110 220 60 60 re f"),
    dict(left=BASE, right=ERASE, alpha=.5),
    dict(left=BASE, right=ERASE, knockout=True),
    dict(left=BASE, right=ERASE, blend="/Multiply"),
    dict(left=BASE, right=ERASE, bc=.5),
    dict(left=BASE, right=ERASE, transfer=20),
    dict(left=BASE, right=b"0 g "+b" ".join(f"{25+6*i} 190 3 120 re f".encode() for i in range(28))),
)
EXPECTED = (
    [204], [102, 204], [76, 153], [40, 163], [153, 204], [204], [204],
    [204], [204], [204], [153], [51, 76, 89], [153, 204], [51, 102, 204],
)


class BlackMaskTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.pdf = Path(temp.name) / "black.pdf"

    def test_transparent_holes_and_partial_reductions_have_expected_alpha(self):
        fixture(self.pdf, CASES)
        with fitz.open(self.pdf) as doc:
            self.assertEqual(len(doc), len(CASES))
            self.assertEqual(len(CASES), len(EXPECTED))
            for page in doc:
                for word in (False, True):
                    with self.subTest(page=page.number, word=word):
                        _, shapes, images, report = page_objects(page, word=word, extended=True)
                        self.assertEqual((len(images), report["count"]), (0, 0))
                        self.assertEqual(sorted(round(255*p["fill_opacity"]) for p in shapes[1:-1]),
                                         EXPECTED[page.number])
                        self.assertTrue(all(tuple(p["fill"]) == (1, 0, 0) for p in shapes[1:-1]))

    def test_default_and_unverified_erasures_use_local_fallback(self):
        for cases, extended in ((CASES, False), (FALLBACK, True)):
            fixture(self.pdf, cases)
            with fitz.open(self.pdf) as doc:
                self.assertEqual(len(doc), len(cases))
                for page in doc:
                    for word in (False, True):
                        with self.subTest(page=page.number, word=word, extended=extended):
                            _, shapes, images, report = page_objects(page, word=word, extended=extended)
                            self.assertEqual((len(shapes), len(images)), (2, 1))
                            self.assertEqual((report["scope"], report["count"]), ("objects", 1))

    def test_native_pixels_veto_a_false_transparent_hole(self):
        # Force the geometry proposal to treat a half-opacity black fill as
        # opaque. Checking only the remaining visible contours would pass.
        fixture(self.pdf, [dict(left=BASE, right=ERASE, cb=.5)])

        def wrong_coverage(paints):
            return black_mask_regions([paints[0], replace(paints[1], alpha=1)])

        with fitz.open(self.pdf) as doc:
            self.assertGreater(doc[0].get_pixmap().pixel(110, 150)[0], 0)
            with patch("officertools.engine.pdf_black_masks.black_mask_regions",
                       side_effect=wrong_coverage) as proposed:
                for word in (False, True):
                    _, shapes, images, report = page_objects(doc[0], word=word, extended=True)
                    self.assertEqual((len(shapes), len(images)), (2, 1))
                    self.assertEqual((report["scope"], report["count"]), ("objects", 1))
                self.assertEqual(proposed.call_count, 2)
