"""Enhanced export of three and four opposing grayscale ramps."""
from pathlib import Path
import tempfile
import unittest

import fitz

from officertools.engine.pdf_layers import page_objects
from test_pdf_stacked_masks import A, B, C, fixture


D = (.25, .75, 1, 1)
E = (.32, .7, 1, .5)
F = (.4, .8, 1, .25)
G = (.45, .65, 1, .5)
CASES = tuple(dict(layers=layers) for layers in (
    (A, B, C), (A, B, F), (A, B, E), (A, B, G),
    (D, B, G), (D, B, E), (A, B, C, B), (A, B, F, B),
))
FALLBACK = (
    dict(layers=(A, B, C, B, C)),
    dict(layers=(A, B, E, G)),
    dict(layers=(D, E, F)),
    dict(layers=(C, B, C)),
    dict(layers=(A, B, A)),
    dict(layers=(A, B, (.2, .9, 1, .4))),
    dict(layers=(A, B, (.3, .5, 2, .25))),
    dict(layers=(A, B, C), second=(21, 180, 201, 180)),
    dict(layers=(A, B, C), coords=(20, 180, 200, 320)),
    dict(layers=(A, B, C), transfer=True),
    dict(layers=(A, B, C), mode="/Alpha"),
    dict(layers=(A, B, C), blend="/Multiply"),
    dict(layers=(A, B, C), alpha=.7),
    dict(layers=(A, B, C), backdrop=.4),
)


class MultiRampTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.pdf = Path(temp.name) / "multi.pdf"

    def test_stops_keep_the_analytic_slope_and_do_not_change_default_export(self):
        fixture(self.pdf, CASES)
        with fitz.open(self.pdf) as doc:
            self.assertEqual(len(doc), len(CASES))
            for page, case in zip(doc, CASES):
                for word in (False, True):
                    _, shapes, images, report = page_objects(page, word=word)
                    self.assertEqual((len(shapes), len(images), report["count"]), (2, 1, 1))
                    _, shapes, images, report = page_objects(page, word=word, extended=True)
                    self.assertEqual((len(shapes), len(images), report["count"]), (3, 0, 0), page.number)
                    ramp = shapes[1]["gradient"]
                    self.assertEqual(len(ramp["stops"]), 256)
                    self.assertEqual(len(ramp["opacities"]), 256)
                    for i, ((position, color), opacity) in enumerate(zip(ramp["stops"], ramp["opacities"])):
                        self.assertAlmostEqual(position, i/255)
                        self.assertEqual(tuple(color), (1, 0, 0))
                        value = 0
                        for start, end, exponent, ca in case["layers"]:
                            value += ca*(start+(end-start)*position**exponent-value)
                        self.assertAlmostEqual(value-opacity, 1/255, places=6)

    def test_uncertain_coverage_stays_local_in_both_modes(self):
        fixture(self.pdf, FALLBACK)
        with fitz.open(self.pdf) as doc:
            self.assertEqual(len(doc), len(FALLBACK))
            for page in doc:
                for word in (False, True):
                    for extended in (False, True):
                        _, shapes, images, report = page_objects(page, word=word, extended=extended)
                        self.assertEqual((len(shapes), len(images), report["count"]), (2, 1, 1), page.number)
                        self.assertEqual(report["scope"], "objects")
