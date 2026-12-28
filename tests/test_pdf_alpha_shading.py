"""An Alpha soft mask uses a shading's painted extent, not its brightness."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import fitz
from pypdf.generic import ArrayObject, BooleanObject, FloatObject, NameObject, NumberObject

from officertools.engine.pdf_alpha_shading import axial_alpha_fields
from officertools.engine.pdf_layers import page_objects
import test_pdf_layers as fixtures
from test_pdf_layers import array, dictionary


RECT = b"0 g 80 180 120 140 re f"
SLOPE = b"1 0 0 rg 80 180 m 200 180 l 200 320 l 110 320 l h f"
HOLE = b"20 180 180 140 re 60 210 50 70 re W* n"
CURVE = b"0 1 1 0 k 80 180 m 200 180 l 200 320 l 115 320 l 90 320 80 270 80 180 c h f"
CASES = (
    dict(),
    dict(space="/DeviceRGB"),
    dict(space="/DeviceCMYK"),
    dict(coords=(100, 180, 100, 300)),
    dict(coords=(20, 180, 140, 300)),
    dict(before=b"1 0 0 1 10 0 cm"),
    dict(before=HOLE, extend=(True, True)),
    dict(path=RECT),
    dict(space="/DeviceRGB", path=RECT, reverse=True),
    dict(path=RECT, ca=.8, cb=.6, transfer=2),
    dict(path=SLOPE),
    dict(space="/DeviceRGB", path=CURVE),
    dict(space="/DeviceRGB", path=RECT, before=HOLE),
    dict(bbox=(20, 200, 120, 310), extend=(True, True)),
    dict(coords=(70, 250, 140, 250), extend=(True, False)),
    dict(coords=(20, 250, 140, 250), extend=(False, True), ca=.5),
    dict(path=RECT+b" .3 g 105 180 60 140 re f"),
)
FALLBACK = (
    dict(repeat=True),
    dict(path=RECT, mode="/Luminosity"),
    dict(path=b"0 G 80 180 120 140 re S"),
    dict(path=RECT, blend="/Multiply"),
    dict(path=RECT, knockout=True),
    dict(path=RECT, alpha=.5),
    dict(path=RECT, transfer=20),
    dict(path=RECT, background=True),
    dict(path=b"0 g 139.75 180 60 140 re f"),
    dict(path=RECT, radial=True),
    dict(path=b".8 g "+b" ".join(f"{22+4*i} 190 2 120 re f".encode() for i in range(28))),
)


def mask_page(source, *, space="/DeviceGray", coords=(20, 250, 140, 250), before=b"",
              path=b"", extend=(False, False), ca=.6, cb=.5, reverse=False, bbox=None,
              mode="/Alpha", blend=None, transfer=0, repeat=False, knockout=False,
              alpha=1, background=False, radial=False):
    start, end = {"/DeviceGray": ([0], [1]), "/DeviceRGB": ([0, .4, 1], [1, .8, 0]),
                  "/DeviceCMYK": ([.8, .1, 0, .2], [.1, 0, .6, .5])}[space]
    function = dictionary(FunctionType=NumberObject(2), Domain=array([0, 1]),
                          C0=array(start), C1=array(end), N=FloatObject(1))
    shading = dictionary(ShadingType=NumberObject(3 if radial else 2), ColorSpace=NameObject(space),
                         Coords=array((90, 240, 0, 90, 240, 70) if radial else coords),
                         Function=function, Extend=ArrayObject([BooleanObject(v) for v in extend]))
    if bbox:
        shading[NameObject("/BBox")] = array(bbox)
    if background:
        shading[NameObject("/Background")] = array(start)
    state = dictionary(ca=FloatObject(ca))
    if blend:
        state[NameObject("/BM")] = NameObject(blend)
    resources = dictionary(Shading=dictionary(Sh=source.writer._add_object(shading)),
                           ExtGState=dictionary(A=state, B=dictionary(ca=FloatObject(cb))))
    shade = b"q /A gs "+before+b" /Sh sh Q"
    fill = b"q /B gs "+path+b" Q" if path else b""
    if repeat:
        fill = shade
    content = fill+b" "+shade if reverse else shade+b" "+fill
    group = dictionary(S=NameObject("/Transparency"), CS=NameObject("/DeviceRGB"),
                       I=BooleanObject(True), K=BooleanObject(knockout))
    form = source.stream(content, dictionary(Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
                         BBox=array([20, 180, 200, 320]), Group=group, Resources=resources))
    mask = dictionary(S=NameObject(mode), G=form)
    if transfer:
        mask[NameObject("/TR")] = dictionary(FunctionType=NumberObject(2), Domain=array([0, 1]),
                                             C0=array([0]), C1=array([1]), N=FloatObject(transfer))
    gs = dictionary(SMask=mask, ca=FloatObject(alpha))
    source.page(b"q /M gs 1 0 0 rg 20 180 180 140 re f Q", {"ExtGState": dictionary(M=gs)})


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


EXPECTED = (
    [153], [153], [153], [153], [153], [153], [153],
    [127, 153, 204], [127, 153, 204], [91, 163, 214],
    [127, 153, 204], [127, 153, 204], [127, 153, 204],
    [153], [153], [127], [127, 153, 191, 204, 229],
)


class AlphaShadingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.pdf = Path(temp.name) / "alpha.pdf"

    def test_gradient_color_is_independent_of_coverage_and_transfer_is_last(self):
        fixture(self.pdf)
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
                        self.assertTrue(all(tuple(p["fill"]) == (1, 0, 0) and "gradient" not in p
                                            for p in shapes[1:-1]))
                        if page.number in (7, 8, 9):
                            areas = sorted((p["rect"].x0, p["rect"].x1, round(255*p["fill_opacity"]))
                                           for p in shapes[1:-1])
                            levels = (163, 214, 91) if page.number == 9 else (153, 204, 127)
                            self.assertEqual(areas, [(20, 80, levels[0]), (80, 140, levels[1]), (140, 200, levels[2])])

    def test_default_and_unsupported_effects_keep_local_appearance(self):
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

    def test_reference_rendering_vetoes_wrong_overlap_opacity(self):
        fixture(self.pdf, [dict(path=RECT)])

        def missed_overlap(current, ops):
            fields, check = axial_alpha_fields(current, ops)
            # Simulate a converter taking the top opacity instead of the
            # coverage union. The surrounding two lobes remain unchanged.
            return [(poly, .5 if opacity > .7 else opacity) for poly, opacity in fields], check

        with fitz.open(self.pdf) as doc:
            self.assertGreater(doc[0].get_pixmap().pixel(110, 150)[0], 190)
            with patch("officertools.engine.pdf_alpha_shading.axial_alpha_fields",
                       side_effect=missed_overlap) as proposal:
                for word in (False, True):
                    _, shapes, images, report = page_objects(doc[0], word=word, extended=True)
                    self.assertEqual((len(shapes), len(images)), (2, 1))
                    self.assertEqual((report["scope"], report["count"]), ("objects", 1))
                self.assertEqual(proposal.call_count, 2)
