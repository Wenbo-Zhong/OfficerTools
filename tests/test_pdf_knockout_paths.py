"""Mixed normal and blended fills in an explicitly isolated RGB knockout group."""
from pathlib import Path
import tempfile
import unittest

import fitz
from pypdf.generic import BooleanObject, FloatObject, NameObject

import test_pdf_layers as fixtures
from test_pdf_layers import array, dictionary
from officertools.engine.pdf_layers import page_objects


RECT = b"20 180 120 100 re f"
TRAPEZOID = b"20 180 m 140 180 l 128 280 l 20 280 l h f"
BLUE = b"80 220 120 100 re f"
SLOPE = b"80 220 m 200 220 l 188 320 l 80 320 l f*"
CASES = (
    (RECT, BLUE, "/Normal", "/Multiply", 1, .5),
    (TRAPEZOID, BLUE, "/Normal", "/Screen", .6, .75),
    (TRAPEZOID, SLOPE, "/Multiply", "/Hue", 1, .5),
    (RECT, SLOPE, "/Normal", "/Screen", .6, .75),
)
FALLBACK = (
    (TRAPEZOID, BLUE, "/Screen", "/Normal", .6, .75),
    (TRAPEZOID.replace(b" h f", b" h B"), BLUE, "/Normal", "/Screen", .6, .75),
    (TRAPEZOID.replace(b"140 180 l", b"120 180 130 180 140 180 c"), BLUE, "/Normal", "/Screen", .6, .75),
    (TRAPEZOID.replace(b"h f", b"h 40 200 20 20 re f*"), SLOPE, "/Normal", "/Multiply", .6, .75),
    (RECT, b"139.75 220 60 100 re f", "/Normal", "/Multiply", 1, .5),
)


def fixture(path, cases=CASES):
    source = fixtures.PdfLayerTests()
    source.setUp()
    try:
        source.pdf = path
        for red, blue, first, second, group_alpha, blue_alpha in cases:
            body = b"q /R gs 1 0 0 rg " + red + b" Q q /B gs 0 0 1 rg " + blue + b" Q"
            group = dictionary(S=NameObject("/Transparency"), I=BooleanObject(True),
                               K=BooleanObject(True), CS=NameObject("/DeviceRGB"))
            states = dictionary(R=dictionary(BM=NameObject(first), ca=FloatObject(.5)),
                                B=dictionary(BM=NameObject(second), ca=FloatObject(blue_alpha)))
            form = source.stream(body, dictionary(
                Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
                BBox=array([20, 180, 200, 320]), Group=group, Resources=dictionary(ExtGState=states)))
            outer = dictionary(A=dictionary(ca=FloatObject(group_alpha)))
            source.page(b"q /A gs /G Do Q", {"ExtGState": outer, "XObject": dictionary(G=form)})
        source.save()
    finally:
        source.tearDown()


class KnockoutPathTests(unittest.TestCase):
    def test_explicit_opt_in_preserves_both_fill_alphas_and_visible_regions(self):
        from test_pdf_blend import native_regions

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "knockout.pdf"
            fixture(path)
            with fitz.open(path) as doc:
                self.assertEqual(len(doc), len(CASES))
                for page, case in zip(doc, CASES):
                    for word in (True, False):
                        with self.subTest(page=page.number, word=word):
                            _, paths, images, report = page_objects(page, word=word)
                            self.assertEqual((len(paths), len(images)), (2, 1), report)
                            _, paths, images, report = page_objects(page, word=word, extended=True)
                            self.assertEqual((len(paths), len(images)), (4, 0), report)
                            self.assertEqual(report["composited_regions"], 2)
                            _, _, _, _, opacity, second = case
                            self.assertAlmostEqual(paths[1]["fill_opacity"], .5 * opacity)
                            self.assertAlmostEqual(paths[2]["fill_opacity"], second * opacity)
                            with native_regions(paths) as rebuilt:
                                before = page.get_pixmap(dpi=144)
                                after = rebuilt[0].get_pixmap(dpi=144)
                                for x, y in ((40, 200), (100, 150), (175, 115), (60, 115)):
                                    diff = max(abs(a-b) for a, b in zip(
                                        before.pixel(x*2, y*2), after.pixel(x*2, y*2)))
                                    self.assertLessEqual(diff, 2, (x, y))

    def test_ambiguous_order_compound_curved_stroked_and_thin_regions_stay_local(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "fallback.pdf"
            fixture(path, FALLBACK)
            with fitz.open(path) as doc:
                self.assertEqual(len(doc), len(FALLBACK))
                for page in doc:
                    for word in (True, False):
                        with self.subTest(page=page.number, word=word):
                            _, paths, images, report = page_objects(page, word=word, extended=True)
                            self.assertEqual((len(paths), len(images)), (2, 1), report)
                            self.assertEqual(report, {"scope": "objects", "count": 1, "reasons": ["透明度组"]})

    def test_knockout_polygon_requires_native_color_confirmation(self):
        from unittest.mock import patch
        from officertools.engine.pdf_backdrop import native_region_colors

        def wrong_color(page, paths, checkpoint, **kwargs):
            self.assertTrue(kwargs["verify_fill"])
            paths[0]["fill"] = (0., 1., 0.)
            return native_region_colors(page, paths, checkpoint, **kwargs)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "mismatch.pdf"
            fixture(path, CASES[1:2])
            with fitz.open(path) as doc, patch(
                    "officertools.engine.pdf_backdrop.native_region_colors", side_effect=wrong_color) as check:
                _, paths, images, report = page_objects(doc[0], extended=True)
                check.assert_called_once()
                self.assertEqual((len(paths), len(images)), (2, 1), report)
                self.assertEqual(report, {"scope": "objects", "count": 1, "reasons": ["透明度组"]})
