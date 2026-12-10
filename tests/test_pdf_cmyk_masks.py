"""CMYK mask groups retain exact backdrop semantics and native alpha fields."""
import hashlib
import io
import unittest

import fitz
from PIL import Image
from pypdf.generic import NameObject, NumberObject

import test_pdf_masks as fixtures
from officertools.engine.pdf_layers import PaintTree, page_objects
from test_pdf_layers import array, dictionary


class PdfCmykMaskTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.PdfMaskTests()
        self.fixture.setUp()
        self.source = self.fixture.source

    def tearDown(self):
        self.fixture.tearDown()

    def mask_page(self, *, backdrop=(1, 1, 1, 1), **options):
        self.fixture.mask_page(colorspace="/DeviceCMYK", **options)
        if backdrop is not None:
            page = self.source.writer.pages[-1]
            mask = page["/Resources"]["/ExtGState"]["/GS"]["/SMask"].get_object()
            mask[NameObject("/BC")] = array(backdrop)

    def vectors(self, matrices=()):
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for page in document:
                with self.subTest(page=page.number):
                    _, paths, images, report = page_objects(page)
                    self.assertEqual(len(images), 0, report)
                    self.assertEqual(len(paths), 3, report)
                    self.assertEqual(report["count"], 0)
                    if page.number in matrices:
                        continue
                    item = paths[1]
                    with PaintTree(page).isolated(2) as original:
                        pixels = original[0].get_pixmap(dpi=144, alpha=True)
                    for x in (40, 65, 110, 155, 195):
                        alpha = item["fill_opacity"]
                        if "gradient" in item:
                            position = (x-item["rect"].x0)/item["rect"].width
                            gradient = item["gradient"]
                            stops = gradient["stops"]
                            pair = next(i for i in range(len(stops)-1)
                                        if stops[i][0] <= position <= stops[i+1][0])
                            first, last = stops[pair][0], stops[pair+1][0]
                            low, high = gradient["opacities"][pair:pair+2]
                            alpha = low+(high-low)*(position-first)/(last-first)
                        self.assertLessEqual(abs(pixels.pixel(x*2, 300)[-1]-alpha*255),
                                             4, (page.number, x))
        self.source.roundtrip(lambda tool, xml, archive: self.assertFalse(any(
            name.startswith(("word/media/", "ppt/media/")) for name in archive.namelist())),
            [(5, 65, 255, 285)]*len(self.source.writer.pages))

    def test_explicit_native_black_cmyk_luminosity_keeps_source_color_conversion(self):
        square = dictionary(FunctionType=NumberObject(2), Domain=array([0, 1]),
                            C0=array([0]), C1=array([1]), N=NumberObject(2))
        for space, colors in (
                ("/DeviceGray", ([0], [1])),
                ("/DeviceRGB", ([1, 0, 0], [0, 1, 0])),
                ("/DeviceCMYK", ([1, 0, 0, 0], [0, 1, 0, .4]))):
            for mask_alpha in (.6, 1):
                for exponent in (1, 2):
                    self.mask_page(shade_colorspace=space, colors=colors,
                                   exponent=exponent, source_alpha=.7, mask_alpha=mask_alpha,
                                   transfer=square if exponent == 2 else None)
        self.vectors()

    def test_cmyk_alpha_masks_do_not_require_a_luminosity_backdrop(self):
        for source_alpha in (.4, 1):
            for mask_alpha in (.25, .5, 1):
                self.mask_page(mode="/Alpha", backdrop=None,
                               source_alpha=source_alpha, mask_alpha=mask_alpha)
        self.vectors()

    def test_visible_and_default_cmyk_backdrops_keep_exact_original_appearance(self):
        for backdrop, options in (
                (None, {}), ((0, 0, 0, 0), {}), ((0, 0, 0, 1), {}),
                ((1, 1, 1, 0), {}), ((1, 1, 1, 1), {"knockout": True}),
                ((1, 1, 1, 1), {"multiple": True})):
            self.mask_page(backdrop=backdrop, **options)
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for page in document:
                with self.subTest(page=page.number):
                    _, paths, images, report = page_objects(page)
                    self.assertEqual(len(images), 1, report)
                    self.assertEqual(len(paths), 2, report)
                    self.assertEqual(report["scope"], "objects")
                    with PaintTree(page).isolated(2) as original:
                        pixels = original[0].get_pixmap(dpi=150, alpha=True)
                        reference = Image.open(io.BytesIO(pixels.tobytes("png"))).convert("RGBA")
                        expected = reference.crop(reference.getchannel("A").getbbox())
                    with Image.open(io.BytesIO(images[0]["image"])) as actual:
                        self.assertEqual(actual.size, expected.size)
                        self.assertEqual(hashlib.sha256(actual.tobytes()).hexdigest(),
                                         hashlib.sha256(expected.tobytes()).hexdigest())

    def test_black_cmyk_mask_keeps_affine_bbox_holes_and_outside_transparency(self):
        for options in (
                dict(source_path=b"10 160 220 180 re f"),
                dict(source_path=b"20 180 180 120 re 80 220 60 40 re f*"),
                dict(matrix=(.8, .15, -.1, .8, 35, 20)),
                dict(mask_matrix=(.8, .15, -.1, .8, 35, 20))):
            self.mask_page(shade_colorspace="/DeviceRGB",
                           colors=([1, 0, 0], [0, 1, 0]), **options)
        self.vectors(matrices=(1, 2, 3))
        with fitz.open(self.source.pdf) as document:
            _, paths, images, report = page_objects(document[0])
            self.assertEqual(len(images), 0, report)
            self.assertEqual(tuple(paths[1]["rect"]), (20, 100, 200, 220))
            with PaintTree(document[0]).isolated(2) as original:
                pixels = original[0].get_pixmap(dpi=144, alpha=True)
                for x, y in ((15, 150), (210, 150), (110, 90), (110, 230)):
                    self.assertEqual(pixels.pixel(x*2, y*2)[-1], 0)

    def test_default_colorspace_overrides_keep_original_mask_appearance(self):
        for space in ("/DefaultRGB", "/DefaultGray", "/DefaultCMYK"):
            for indirect in (False, True):
                self.mask_page()
                page = self.source.writer.pages[-1]
                form = page["/Resources"]["/ExtGState"]["/GS"]["/SMask"]["/G"].get_object()
                colors = dictionary(**{
                    space[1:]: NameObject({"/DefaultRGB": "/DeviceRGB",
                                          "/DefaultGray": "/DeviceGray",
                                          "/DefaultCMYK": "/DeviceCMYK"}[space])})
                resources = form["/Resources"]
                resources[NameObject("/ColorSpace")] = (
                    self.source.writer._add_object(colors) if indirect else colors)
                if indirect:
                    form[NameObject("/Resources")] = self.source.writer._add_object(resources)
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for page in document:
                _, paths, images, report = page_objects(page)
                self.assertEqual(len(paths), 2, report)
                self.assertEqual(len(images), 1, report)
                self.assertEqual(report["count"], 1)


if __name__ == "__main__":
    unittest.main()
