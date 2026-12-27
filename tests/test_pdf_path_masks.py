"""Verify overlapping soft-mask paths and post-composition alpha transfers."""
from pathlib import Path
import tempfile
import unittest

import fitz
from pypdf.generic import BooleanObject, FloatObject, NameObject, NumberObject

from officertools.engine.pdf_layers import page_objects
import test_pdf_layers as fixtures
from test_pdf_layers import array, dictionary


HOLE = b"20 180 120 100 re 55 198 54 48 re f*"
CASES = (
    dict(space="DeviceRGB"),
    dict(space="DeviceCMYK"),
    dict(path=HOLE),
    dict(space="DeviceRGB", path=b"20 180 m 140 180 l 140 238 l 60 280 l 20 280 l h f"),
    dict(space="DeviceRGB", second=b"80 220 120 100 re W n 10 0 0 2 -800 -280 cm 80 200 120 100 re f"),
    dict(transfer=2),
    dict(transfer=2, mode="Luminosity"),
    dict(space="DeviceRGB", suffix=b"q /A gs 1 1 0 rg 120 180 80 70 re f Q"),
    dict(space="DeviceRGB", path=b"20 180 m 140 180 l 140 225 l 140 254 80 280 20 280 c h f"),
    dict(space="DeviceRGB", path=HOLE, transfer=2),
)
FALLBACK = (
    dict(transfer=2, backdrop=.2),
    dict(space="DeviceRGB", mode="Luminosity"),
    dict(path=b"20 180 120 100 re S"),
    dict(alpha=.3),
    dict(space="DeviceRGB", second=b"139.75 220 60 100 re f"),
    dict(space="DeviceRGB", transfer=20),
    dict(space="DeviceRGB", suffix=b" 0 0 0 rg 30 200 50 20 re f" * 31),
    dict(space=None),
)


def mask_page(source, *, space="DeviceGray", path=b"20 180 120 100 re f",
              second=b"80 220 120 100 re f", transfer=0, suffix=b"", alpha=1,
              mode="Alpha", backdrop=0):
    group = dictionary(S=NameObject("/Transparency"), I=BooleanObject(True))
    if space:
        group[NameObject("/CS")] = NameObject("/"+space)
    states = dictionary(A=dictionary(ca=FloatObject(.6)), B=dictionary(ca=FloatObject(.8)))
    first, last = {"DeviceGray": (b"1 g", b"1 g"),
                   "DeviceRGB": (b"0.9 0.3 0.7 rg", b"0 0 0 rg"),
                   "DeviceCMYK": (b"0.9 0.1 0.8 0 k", b"0 0 0 1 k")}[space or "DeviceGray"]
    body = b" ".join([b"q /A gs", first, path, b"Q q /B gs", last, second, b"Q", suffix])
    form = source.stream(body, dictionary(Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
                         BBox=array([20, 180, 200, 320]), Group=group, Resources=dictionary(ExtGState=states)))
    mask = dictionary(S=NameObject("/"+mode), G=form)
    if transfer:
        mask[NameObject("/TR")] = dictionary(FunctionType=NumberObject(2), Domain=array([0, 1]),
                                             C0=array([backdrop]), C1=array([1]), N=FloatObject(transfer))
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


class PathMaskTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.pdf = Path(temp.name) / "masks.pdf"

    def test_solid_paths_are_partitioned_before_the_byte_transfer(self):
        fixture(self.pdf)
        with fitz.open(self.pdf) as doc:
            self.assertEqual(len(doc), len(CASES))
            for page, options in zip(doc, CASES):
                for word in (False, True):
                    _, shapes, images, report = page_objects(page, word=word)
                    self.assertEqual(images, [], (page.number, report))
                    self.assertEqual(report["count"], 0)
                    alpha = sorted(round(255*item["fill_opacity"]) for item in shapes[1:-1])
                    # A=.6 and B=.8. The overlap is .92 before /TR, never
                    # the source-over of .36 and .64 from separate transfers.
                    if "transfer" in options:
                        self.assertEqual(alpha, [91, 163, 214])
                    elif "suffix" in options:
                        self.assertEqual(alpha, [153, 204, 214, 234, 246])
                    else:
                        self.assertEqual(alpha, [153, 204, 234])
                    if options.get("path") == HOLE:
                        # Left side of the hole is empty, the right side
                        # contains only the second fill.
                        pix = page.get_pixmap()
                        self.assertEqual(pix.pixel(65, 170), (0, 255, 0))
                        self.assertEqual(pix.pixel(95, 170)[0], alpha[1])

    def test_unsupported_operators_transfers_and_narrow_regions_stay_local(self):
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

    def test_both_office_formats_preserve_original_coverage_and_title(self):
        test = fixtures.PdfLayerTests()
        test.setUp()
        self.addCleanup(test.tearDown)
        fixture(test.pdf)

        def check(tool, xml, archive):
            self.assertEqual(xml.count(b"<a:custGeom"), 52, tool)
            self.assertFalse(any(name.startswith(("word/media/", "ppt/media/")) for name in archive.namelist()))
            self.assertEqual(xml.count(b"Editable title"), len(CASES))

        test.roundtrip(check, [(15, 75, 210, 230)] * len(CASES))
