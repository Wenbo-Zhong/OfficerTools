"""Same-axis overlapping luminosity masks, including the order of painting."""
from pathlib import Path
import tempfile
import unittest

import fitz
from pypdf.generic import ArrayObject, BooleanObject, FloatObject, NameObject, NumberObject

from officertools.engine.pdf_layers import page_objects
import test_pdf_layers as fixtures
from test_pdf_layers import array, dictionary


# Gray endpoints, exponent and paint opacity, in PDF painting order.
A = (.1, .9, 1, 1)
B = (.8, .2, 1, .5)
C = (.2, .6, 1, .25)
FULL = b"20 180 180 140 re f"
HOLE = b"20 180 180 140 re 75 220 60 65 re f*"
CROP = b"50 200 120 80 re f"
CASES = (
    dict(),
    dict(layers=(B, A)),
    dict(layers=(A, (.4, .9, 2, .4))),
    dict(path=HOLE),
    dict(path=CROP),
)
FALLBACK = (
    dict(layers=(A, C)),
    dict(layers=(A, C), path=HOLE),
    dict(layers=(A, C), path=CROP),
    dict(layers=(B, C)),
    dict(layers=(A, B, C)),
    dict(coords=(20, 180, 20, 320)),
    dict(coords=(20, 180, 200, 320)),
    dict(second=(20, 180, 20, 320)),
    dict(second=(21, 180, 201, 180)),
    dict(coords=(40, 180, 180, 180)),
    dict(layers=(A, (.2, .8, 4, .7))),
    dict(path=b"20 180 180 140 re S"),
    dict(mode="/Alpha"),
    dict(backdrop=.4),
    dict(alpha=.7),
    dict(extra=b" 1 g 40 210 50 80 re f"),
    dict(layers=(A, B, C, B)),
    dict(blend="/Multiply"),
    dict(extend=False),
    dict(transfer=True),
)


def mask_page(source, *, layers=(A, B), coords=(20, 180, 200, 180), second=None,
              mode="/Luminosity", path=FULL, alpha=1, backdrop=0, extra=b"",
              blend=None, extend=True, transfer=False):
    shades, states, ops = dictionary(), dictionary(), []
    for i, (start, end, exponent, ca) in enumerate(layers):
        function = dictionary(FunctionType=NumberObject(2), Domain=array([0, 1]),
                              C0=array([start]), C1=array([end]), N=FloatObject(exponent))
        shading = dictionary(ShadingType=NumberObject(2), ColorSpace=NameObject("/DeviceGray"),
                             Coords=array(second if i == 1 and second else coords), Function=function,
                             Extend=ArrayObject([BooleanObject(extend), BooleanObject(True)]))
        shades[NameObject(f"/S{i}")] = source.writer._add_object(shading)
        state = dictionary(ca=FloatObject(ca))
        if blend and i == 1:
            state[NameObject("/BM")] = NameObject(blend)
        states[NameObject(f"/A{i}")] = state
        ops.append(f"q /A{i} gs /S{i} sh Q".encode())
    group = dictionary(S=NameObject("/Transparency"), CS=NameObject("/DeviceGray"), I=BooleanObject(True))
    form = source.stream(b" ".join(ops)+extra, dictionary(Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
                         BBox=array([20, 180, 200, 320]), Group=group,
                         Resources=dictionary(ExtGState=states, Shading=shades)))
    mask = dictionary(S=NameObject(mode), G=form, BC=array([backdrop]))
    if transfer:
        mask[NameObject("/TR")] = dictionary(FunctionType=NumberObject(2), Domain=array([0, 1]),
                                             C0=array([0]), C1=array([1]), N=FloatObject(2))
    state = dictionary(SMask=mask, ca=FloatObject(alpha))
    source.page(b"q /M gs 1 0 0 rg "+path+b" Q", {"ExtGState": dictionary(M=state)})


def fixture(path, cases=CASES):
    test = fixtures.PdfLayerTests()
    test.setUp()
    try:
        test.pdf = path
        for options in cases:
            mask_page(test, **options)
        test.save()
    finally:
        test.tearDown()


class StackedMaskTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.pdf = Path(temp.name) / "masks.pdf"

    def test_ordered_gray_over_black_is_the_opacity_at_every_stop(self):
        fixture(self.pdf)
        with fitz.open(self.pdf) as doc:
            self.assertEqual(len(doc), len(CASES))
            for page, options in zip(doc, CASES):
                for word in (False, True):
                    _, shapes, images, report = page_objects(page, word=word)
                    self.assertEqual(images, [], (page.number, report))
                    self.assertEqual(report["count"], 0)
                    self.assertEqual(len(shapes), 3)
                    ramp = shapes[1]["gradient"]
                    self.assertEqual(len(ramp["stops"]), len(ramp["opacities"]))
                    self.assertGreaterEqual(len(ramp["stops"]), 172)
                    for (x, color), alpha in zip(ramp["stops"], ramp["opacities"]):
                        self.assertEqual(tuple(color), (1, 0, 0))
                        if options.get("path") == CROP:
                            x = (30 + x*120)/180
                        expected = 0
                        for start, end, exponent, ca in options.get("layers", (A, B)):
                            gray = start + (end-start)*x**exponent
                            expected = ca*gray + (1-ca)*expected
                        self.assertAlmostEqual(alpha, expected, places=6, msg=(page.number, x))

    def test_near_misses_stay_local(self):
        fixture(self.pdf, FALLBACK)
        with fitz.open(self.pdf) as doc:
            self.assertEqual(len(doc), len(FALLBACK))
            for page in doc:
                for word in (False, True):
                    _, shapes, images, report = page_objects(page, word=word)
                    self.assertEqual(len(images), 1, (page.number, report))
                    self.assertEqual(len(shapes), 2)
                    self.assertEqual(report["count"], 1)
                    self.assertEqual(report["scope"], "objects")
