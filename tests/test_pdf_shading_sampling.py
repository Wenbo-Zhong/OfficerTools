import gc
import io
import unittest
import weakref
import zipfile
from unittest.mock import patch

import fitz
from PIL import Image, ImageChops, ImageFilter, ImageStat
from pypdf.generic import ArrayObject, BooleanObject, NameObject, NumberObject

import test_pdf_functions as functions
import test_pdf_layers as layers
from test_pdf_calculator import calculator
from officertools.engine.common import Job
from officertools.engine.dispatch import run
from officertools.engine.pdf_layers import page_objects


class PdfShadingSamplingTests(unittest.TestCase):
    def setUp(self):
        self.case = layers.PdfLayerTests()
        self.case.setUp()
        self.root, self.pdf = self.case.root, self.case.pdf

    def tearDown(self):
        self.case.tearDown()

    def test_shading_releases_input_on_success_and_appearance_fallback(self):
        from reportlab.lib.colors import blue, red
        from reportlab.pdfgen.canvas import Canvas
        from officertools.engine.pdf_shading import editable_shadings

        acquire = fitz.mupdf.pdf_document_from_fz_document

        def track(document):
            native = acquire(document)
            handles.append(weakref.ref(native))
            return native

        for blended in (False, True):
            with self.subTest(blended=blended):
                canvas = Canvas(str(self.pdf), pagesize=(300, 400))
                if blended:
                    canvas.setBlendMode("Multiply")
                canvas.linearGradient(30, 40, 240, 40, (red, blue))
                canvas.save()
                handles = []
                enabled = gc.isenabled()
                gc.disable()
                try:
                    with fitz.open(self.pdf) as document, patch.object(
                            fitz.mupdf, "pdf_document_from_fz_document", track):
                        output = editable_shadings(document[0])
                        if blended:
                            self.assertIsNone(output)
                        else:
                            self.assertTrue(output)
                    self.assertTrue(handles)
                    self.assertTrue(all(handle() is None for handle in handles))
                    self.pdf.rename(self.root / f"closed-{blended}.pdf")
                finally:
                    if enabled:
                        gc.enable()

    def shade(self, function, kind=2):
        return self.case.writer._add_object(functions.dictionary(
            ShadingType=NumberObject(kind), ColorSpace=NameObject("/DeviceRGB"),
            Coords=functions.array([20, 250, 280, 250] if kind == 2 else [150, 250, 0, 150, 250, 110]),
            Function=self.case.writer._add_object(function),
            Extend=ArrayObject([BooleanObject(True), BooleanObject(True)])))

    def sinusoid(self, frequency):
        return calculator("{ "+str(360*frequency)+" mul sin 1 add 2 div .2 .7 }", ranges=(0, 1)*3)

    def specimen(self, function, kind=2):
        shade = self.shade(function, kind)
        self.case.page(b"q 20 160 260 170 re W n /Sh sh Q", {"Shading": functions.dictionary(Sh=shade)})
        self.case.save()

    def roundtrip(self, local, radial_pixels=False):
        for tool, opts in (("pdf-to-word", {"word-mode": "positioned"}),
                           ("pdf-to-ppt", {"ppt-mode": "editable"})):
            result = run(Job(tool, {"file": str(self.pdf), "dpi": "144", **opts}, self.root/tool))
            self.assertNotIn("整页外观", result.message)
            if local:
                self.assertIn("渐变颜色变化过快", result.message)
            with zipfile.ZipFile(result.files[0]) as archive:
                media = [name for name in archive.namelist() if name.startswith(("word/media/", "ppt/media/"))]
                self.assertEqual(bool(media), local)
                xml = b"\n".join(archive.read(name) for name in archive.namelist() if name.endswith(".xml"))
                self.assertIn(b"Editable title", xml)
                if not local:
                    self.assertIn(b"a:gradFill", xml)
            converted = run(Job("office-convert", {"files": str(result.files[0]), "fmt": "pdf"},
                                self.root/(tool+"-roundtrip"))).files[0]
            with fitz.open(self.pdf) as source, fitz.open(converted) as output:
                a, b = source[0].get_pixmap(dpi=144), output[0].get_pixmap(dpi=144)
                if not local:
                    for x in range(60, 540):
                        self.assertLessEqual(max(abs(m-n) for m, n in zip(a.pixel(x, 300), b.pixel(x, 300))),
                                             5, (tool, x, a.pixel(x, 300), b.pixel(x, 300)))
                elif radial_pixels:
                    # Office retained every source pixel. Its image placement
                    # and viewer filtering still change the high-frequency
                    # appearance; do not call that a pixel-perfect roundtrip.
                    pictures = output[0].get_images(full=True)
                    self.assertEqual(len(pictures), 1)
                    embedded = Image.open(io.BytesIO(output.extract_image(pictures[0][0])["image"])).convert("RGB")
                    original = Image.open(io.BytesIO(a.tobytes("png"))).convert("RGB").crop((40, 140, 560, 480))
                    self.assertEqual(embedded.size, original.size)
                    self.assertEqual(embedded.tobytes(), original.tobytes())
                    bounds = output[0].get_image_info()[0]["bbox"]
                    self.assertLess(max(abs(m-n) for m, n in zip(bounds, (20, 70, 280, 240))), .1)
                else:
                    # Preserve integrated color and the source's one-pixel
                    # neighborhood; do not forgive broad color/position errors.
                    aa = Image.open(io.BytesIO(a.tobytes("png"))).convert("RGB").crop((60, 200, 540, 430))
                    bb = Image.open(io.BytesIO(b.tobytes("png"))).convert("RGB").crop((60, 200, 540, 430))
                    def outside(first, second):
                        low, high = second.filter(ImageFilter.MinFilter(3)), second.filter(ImageFilter.MaxFilter(3))
                        return ImageChops.add(ImageChops.subtract(first, high), ImageChops.subtract(low, first))
                    error = ImageChops.lighter(outside(aa, bb), outside(bb, aa))
                    self.assertLess(max(ImageStat.Stat(error).mean), 2, tool)
                    self.assertLess(max(abs(m-n) for m, n in zip(ImageStat.Stat(aa).mean, ImageStat.Stat(bb).mean)),
                                    2, tool)

    def test_renderer_grid_prevents_256_cycle_gradient_becoming_flat(self):
        self.specimen(self.sinusoid(256))
        self.roundtrip(local=False)

    def test_fast_axial_gradient_preserves_source_appearance(self):
        self.specimen(self.sinusoid(64))
        self.roundtrip(local=True)

    def test_fast_radial_gradient_preserves_original_image_pixels(self):
        self.specimen(self.sinusoid(64), kind=3)
        self.roundtrip(local=True, radial_pixels=True)

    def test_stitching_discontinuity_preserves_source_appearance(self):
        def constant(values):
            return functions.dictionary(FunctionType=NumberObject(2), Domain=functions.array([0, 1]),
                                        C0=functions.array(values), C1=functions.array(values), N=NumberObject(1))
        function = functions.dictionary(
            FunctionType=NumberObject(3), Domain=functions.array([0, 1]),
            Functions=ArrayObject([constant([1, 0, .3]), constant([0, 1, .8])]),
            Bounds=functions.array([.500123]), Encode=functions.array([0, 1, 0, 1]))
        self.specimen(function)
        self.roundtrip(local=True)

    def test_only_fast_paint_is_rasterized_and_reason_is_reported(self):
        stable = calculator("{ .2 .7 }", ranges=(0, 1)*3)
        self.case.page(b"q 20 160 260 170 re W n /Stable sh Q "
                       b"q 150 160 130 170 re W n /Fast sh Q",
                       {"Shading": functions.dictionary(Stable=self.shade(stable), Fast=self.shade(self.sinusoid(64)))})
        self.case.save()
        with fitz.open(self.pdf) as source:
            text, paths, images, report = page_objects(source[0], dpi=144)
        self.assertEqual(report.get("scope"), "objects")
        self.assertEqual(report.get("count"), 1)
        self.assertEqual(len(images), 1)
        self.assertTrue(any("gradient" in path for path in paths))
        self.assertTrue(text)
        self.assertTrue(any("渐变颜色变化过快" in reason for reason in report["reasons"]))


if __name__ == "__main__":
    unittest.main()
