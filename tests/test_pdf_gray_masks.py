"""Solid DeviceGray luminosity masks with separate painted supports."""
from pathlib import Path
import tempfile
import unittest

import fitz
from pypdf.generic import BooleanObject, FloatObject, NameObject, NumberObject

from officertools.engine.pdf_layers import page_objects
import test_pdf_layers as fixtures
from test_pdf_layers import array, dictionary


LEFT = b".6 g 20 180 80 140 re f"
RIGHT = b".4 g 120 180 80 140 re f"
HOLE = b".6 g 20 180 80 140 re 44 222 32 55 re f*"
INSET = b".4 g 48 230 23 41 re f"
RESTORE = b".6 g q .4 g 120 180 80 140 re f Q 20 180 80 140 re f"
CASES = (
    dict(right=None),
    dict(),
    dict(left=HOLE),
    dict(left=b".6 g 20 180 m 100 180 l 100 255 l 60 320 l 20 320 l h f"),
    dict(left=b".6 g 20 180 m 100 180 l 100 250 l 100 290 75 320 20 320 c h f"),
    dict(left=HOLE, right=INSET),
    dict(ca=.8, cb=.75),
    dict(transfer=2, left=b".8 g 20 180 80 140 re f", right=b".6 g 120 180 80 140 re f"),
    dict(left=b"20 180 80 140 re W n .6 g 20 180 180 140 re f"),
    dict(right=b"1 0 0 1 100 0 cm .4 g 20 180 80 140 re f"),
    dict(left=RESTORE, right=None),
    dict(left=b"1 g 20 180 80 140 re f", right=None, ca=.5),
)
EXPECTED = (
    [153], [102, 153], [102, 153], [102, 153], [102, 153], [102, 153],
    [76, 122], [91, 163], [102, 153], [102, 153], [102, 153], [127],
)
FALLBACK = (
    dict(right=b".4 g 80 180 80 140 re f"),
    dict(right=b".4 g 99.75 180 80 140 re f"),
    dict(left=HOLE, right=b".4 g 43.75 230 23 41 re f"),
    dict(right=b".4 g 110 180 .25 140 re f"),
    dict(right=b"1 0 0 1 -40 0 cm "+RIGHT),
    dict(right=b".4 G 120 180 80 140 re S"),
    dict(left=b"1 0 0 rg 20 180 80 140 re f"),
    dict(space="/DeviceRGB"),
    dict(alpha=.7),
    dict(blend="/Multiply"),
    dict(knockout=True),
    dict(bc=.5),
    dict(transfer=20, left=b".95 g 20 180 80 140 re f"),
    dict(left=b".6 g 20 180 80 140 re f " * 33, right=None),
)


def mask_page(source, *, left=LEFT, right=RIGHT, ca=1, cb=1, space="/DeviceGray",
              alpha=1, transfer=0, bc=0, blend=None, knockout=False):
    group = dictionary(S=NameObject("/Transparency"), CS=NameObject(space),
                       I=BooleanObject(True), K=BooleanObject(knockout))
    first = dictionary(ca=FloatObject(ca))
    if blend:
        first[NameObject("/BM")] = NameObject(blend)
    states = dictionary(A=first, B=dictionary(ca=FloatObject(cb)))
    content = b"q /A gs "+left+b" Q"
    if right:
        content += b" q /B gs "+right+b" Q"
    form = source.stream(content, dictionary(Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
                         Group=group, BBox=array([20, 180, 200, 320]), Resources=dictionary(ExtGState=states)))
    mask = dictionary(S=NameObject("/Luminosity"), G=form, BC=array([bc] * (3 if space == "/DeviceRGB" else 1)))
    if transfer:
        mask[NameObject("/TR")] = dictionary(FunctionType=NumberObject(2), Domain=array([0, 1]),
                                             C0=array([0]), C1=array([1]), N=FloatObject(transfer))
    state = dictionary(SMask=mask, ca=FloatObject(alpha))
    source.page(b"q /M gs 1 0 0 rg 20 180 180 140 re f Q", {"ExtGState": dictionary(M=state)})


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


class GrayMaskTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.pdf = Path(temp.name) / "masks.pdf"

    def test_gray_before_transfer_and_clipped_support(self):
        fixture(self.pdf)
        with fitz.open(self.pdf) as doc:
            self.assertEqual(len(doc), len(CASES))
            self.assertEqual(len(EXPECTED), len(CASES))
            for page, expected in zip(doc, EXPECTED):
                for word in (False, True):
                    _, shapes, images, report = page_objects(page, word=word)
                    self.assertEqual(images, [], (page.number, report))
                    self.assertEqual(report["count"], 0)
                    actual = sorted(round(255*p["fill_opacity"]) for p in shapes[1:-1])
                    self.assertEqual(actual, expected, page.number)
                    for path in shapes[1:-1]:
                        self.assertEqual(tuple(path["fill"]), (1, 0, 0))

    def test_overlap_and_uncertain_coverage_stay_local(self):
        fixture(self.pdf, FALLBACK)
        with fitz.open(self.pdf) as doc:
            self.assertEqual(len(doc), len(FALLBACK))
            for page in doc:
                for word in (False, True):
                    _, shapes, images, report = page_objects(page, word=word)
                    self.assertEqual(len(images), 1, (page.number, report))
                    self.assertEqual(len(shapes), 2, page.number)
                    self.assertEqual(report["count"], 1)
                    self.assertEqual(report["scope"], "objects")

    def test_resource_free_disjoint_paints_at_limit(self):
        source = fixtures.PdfLayerTests()
        source.setUp()
        self.addCleanup(source.tearDown)
        for count in (1, 32, 33):
            body = b" ".join(f"{(35+i)/100:.2f} g {20+5*i} 180 4 140 re f".encode() for i in range(count))
            group = dictionary(S=NameObject("/Transparency"), CS=NameObject("/DeviceGray"), I=BooleanObject(True))
            form = source.stream(body, dictionary(Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
                                 Group=group, BBox=array([20, 180, 200, 320]), Resources=dictionary()))
            mask = dictionary(S=NameObject("/Luminosity"), G=form)
            source.page(b"q /M gs 1 0 0 rg 20 180 180 140 re f Q",
                        {"ExtGState": dictionary(M=dictionary(SMask=mask))})
        source.save()
        with fitz.open(source.pdf) as doc:
            self.assertEqual(len(doc), 3)
            for page, count in zip(doc, (1, 32, 33)):
                for word in (False, True):
                    _, shapes, images, report = page_objects(page, word=word)
                    if count <= 32:
                        self.assertFalse(images)
                        self.assertEqual(report["count"], 0)
                        self.assertEqual([round(255*p["fill_opacity"]) for p in shapes[1:-1]],
                                         [(35+i)*255//100 for i in range(count)])
                    else:
                        self.assertEqual(len(images), 1)
                        self.assertEqual(len(shapes), 2)
                        self.assertEqual(report["scope"], "objects")

    def test_native_shapes_and_titles_survive_both_office_round_trips(self):
        source = fixtures.PdfLayerTests()
        source.setUp()
        self.addCleanup(source.tearDown)
        fixture(source.pdf)

        def check(tool, xml, archive):
            self.assertFalse(any(n.startswith(("word/media/", "ppt/media/")) for n in archive.namelist()))
            self.assertEqual(xml.count(b"<a:custGeom"), 2*len(CASES)+sum(map(len, EXPECTED)), tool)
            self.assertEqual(xml.count(b"Editable title"), len(CASES), tool)

        source.roundtrip(check, [(15, 75, 210, 230)] * len(CASES))
