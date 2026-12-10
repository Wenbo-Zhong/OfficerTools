"""Uniform CMYK paints verified in their real source group and backdrop."""
import hashlib
import io
import unittest
from unittest.mock import patch

import fitz
from PIL import Image
from pypdf.generic import ArrayObject, BooleanObject, FloatObject, NameObject

import test_pdf_backdrop as fixtures
from officertools.engine.pdf_blend import SUPPORTED_MODES, _checked_stream
from officertools.engine.pdf_layers import PaintTree, page_objects
from test_pdf_layers import array, dictionary


class PdfCmykPathTests(unittest.TestCase):
    def setUp(self):
        self.check = fixtures.PdfBackdropTests()
        self.check.setUp()
        self.source = self.check.source

    def tearDown(self):
        self.check.tearDown()

    def form(self, commands, *, space="/DeviceRGB", isolated=False, resources=None):
        return self.source.stream(commands, dictionary(
            Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
            BBox=array([15, 175, 220, 320]),
            Group=dictionary(S=NameObject("/Transparency"), I=BooleanObject(isolated),
                             CS=NameObject(space)), Resources=resources or dictionary()))

    def verify(self):
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for page in document:
                with self.subTest(page=page.number):
                    blocks, paths, images, report = page_objects(page)
                    self.assertEqual(len(images), 0, report)
                    self.assertEqual(report["count"], 0)
                    self.assertTrue(paths)
                    self.assertFalse(any(span.get("appearance_preserved")
                                         for block in blocks for line in block.get("lines", [])
                                         for span in line["spans"]))
                    self.check.compare(page, paths)
        self.source.roundtrip(self.check.no_pictures,
                              [(10, 45, 245, 285)]*len(self.source.writer.pages))

    def test_uniform_cmyk_paths_keep_real_group_colors_and_root_backdrops(self):
        for space in ("/DeviceRGB", "/DeviceGray", "/DeviceCMYK"):
            for mode in ("/Normal", "/Multiply", "/Hue"):
                for isolated in (False, True):
                    for explicit in (False, True):
                        for root in (False, True):
                            self.check.fixture.group_page(
                                colorspace=space, blend=mode, isolated=isolated, external=.6,
                                internal=.5, transform=(.85, .1, -.05, .85, 20, 15))
                            page = self.source.writer.pages[-1]
                            form = page["/Resources"]["/XObject"]["/G"].get_object()
                            commands = form.get_data().replace(
                                b"1 0 0 rg", b".05 .9 .8 .1 k").replace(
                                b"0 0 1 rg", b".8 .1 .05 .2 k")
                            if explicit:
                                commands = b"/DeviceCMYK cs "+commands.replace(b" k", b" sc")
                            form.set_data(commands)
                            if root:
                                stream = page["/Contents"].get_object()
                                stream.set_data(stream.get_data().replace(
                                    b"0 1 0 rg", b".7 .05 .8 .1 k"))
        self.verify()

    def test_cmyk_narrow_intersections_preserve_exact_native_appearance(self):
        state = self.source.writer._add_object(dictionary(
            ca=FloatObject(.4), CA=FloatObject(.6), BM=NameObject("/SoftLight")))
        leaf = self.form(
            b"20 180 180 120 re 80 210 50 35 re W* n /A gs "
            b".1 .8 .3 .2 k .7 .1 .4 .05 K 8 w 30 190 120 100 re B "
            b"/DeviceCMYK CS .2 .3 .9 .1 SC 12 w 70 200 130 70 re S",
            space="/DeviceCMYK", resources=dictionary(ExtGState=dictionary(A=state)))
        for space in ("/DeviceRGB", "/DeviceGray", "/DeviceCMYK"):
            for isolated in (False, True):
                parent = self.form(
                    b".7 .1 .3 .2 k 20 185 175 120 re f /G Do "
                    b".1 .3 .8 .1 k 100 205 100 80 re f",
                    space=space, isolated=isolated,
                    resources=dictionary(XObject=dictionary(G=leaf)))
                self.source.page(
                    b"q .85 .1 -.05 .85 20 15 cm /G Do Q",
                    {"XObject": dictionary(G=parent)})
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for page in document:
                with self.subTest(page=page.number):
                    _, paths, images, report = page_objects(page)
                    self.assertFalse(paths, report)
                    self.assertEqual(len(images), 1, report)
                    self.assertIn("0.5 磅", report["reason"])
                    native = page.get_pixmap(dpi=150, alpha=True)
                    original = Image.open(io.BytesIO(native.tobytes("png"))).convert("RGBA")
                    expected = original.crop(original.getchannel("A").getbbox())
                    with Image.open(io.BytesIO(images[0]["image"])) as actual:
                        self.assertEqual(actual.size, expected.size)
                        self.assertEqual(hashlib.sha256(actual.tobytes()).hexdigest(),
                                         hashlib.sha256(expected.tobytes()).hexdigest())

    def test_cmyk_strokes_nested_groups_clips_and_holes_keep_native_pixels(self):
        state = self.source.writer._add_object(dictionary(
            ca=FloatObject(.4), CA=FloatObject(.6), BM=NameObject("/SoftLight")))
        for explicit in (False, True):
            commands = (b"20 180 180 120 re 80 210 50 35 re W* n /A gs "
                        b".1 .8 .3 .2 k .7 .1 .4 .05 K 18 w 2 M 30 190 120 100 re B")
            if explicit:
                commands = b"/DeviceCMYK cs /DeviceCMYK CS "+commands.replace(
                    b" k", b" sc").replace(b" K", b" SC")
            leaf = self.form(commands, space="/DeviceCMYK",
                             resources=dictionary(ExtGState=dictionary(A=state)))
            for isolated in (False, True):
                parent = self.form(b"/G Do", space="/DeviceGray", isolated=isolated,
                                   resources=dictionary(XObject=dictionary(G=leaf)))
                self.source.page(b"q 1 0 0 1 10 0 cm /G Do Q",
                                 {"XObject": dictionary(G=parent)})
        self.verify()

    def test_default_cmyk_special_spaces_and_independent_rgb_evaluation_are_rejected(self):
        state = self.source.writer._add_object(dictionary(BM=NameObject("/Multiply")))
        for commands, colors in (
                (b".1 .8 .3 .2 k 20 180 120 100 re f",
                 dictionary(DefaultCMYK=NameObject("/DeviceCMYK"))),
                (b"/C cs .1 .8 .3 .2 sc 20 180 120 100 re f",
                 dictionary(C=NameObject("/DeviceCMYK"))),
                (b"/DeviceCMYK cs .1 .8 .3 .2 scn 20 180 120 100 re f", dictionary()),
                (b"/C cs 40 20 -10 sc 20 180 120 100 re f",
                 dictionary(C=ArrayObject([NameObject("/Lab"),
                                           dictionary(WhitePoint=array([.9642, 1, .82491]))]))),
                (b".1 .8 .3 .2 k 20 180 .2 100 re f", dictionary())):
            form = self.form(b"/A gs "+commands, resources=dictionary(
                ExtGState=dictionary(A=state), ColorSpace=colors))
            self.source.page(b"/G Do", {"XObject": dictionary(G=form)})
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for page in document:
                with self.subTest(page=page.number):
                    _, paths, images, report = page_objects(page)
                    self.assertFalse(paths, report)
                    self.assertTrue(images, report)

    def test_direct_cmyk_blends_use_actual_colors_for_all_fifteen_modes(self):
        for mode in SUPPORTED_MODES:
            state = self.source.writer._add_object(dictionary(
                ca=FloatObject(.4), BM=NameObject("/"+mode)))
            for explicit in (False, True):
                commands = (b"q .3 .1 .8 .05 k 20 180 160 120 re f /A gs "
                            b".1 .8 .3 .2 k 80 220 120 100 re f Q")
                if explicit:
                    commands = b"/DeviceCMYK cs "+commands.replace(b" k", b" sc")
                self.source.page(commands, {"ExtGState": dictionary(A=state)})
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for page in document:
                # The geometry evaluator's RGB color is only a provisional
                # value. CMYK must be recolored from the real PDF afterwards.
                self.assertFalse(_checked_stream(PaintTree(page), allow_backdrop=False))
        self.verify()

    def test_cmyk_native_sampling_stays_bounded_and_supports_cancellation(self):
        state = self.source.writer._add_object(dictionary(ca=FloatObject(.6)))
        form = self.form(b".1 .8 .3 .2 k 20 180 180 120 re f", space="/DeviceCMYK")
        self.source.page(b"q /A gs /G Do Q",
                         {"ExtGState": dictionary(A=state), "XObject": dictionary(G=form)})
        self.source.save()
        render, sizes = fitz.DisplayList.get_pixmap, []

        def sample(display, *args, **kwargs):
            result = render(display, *args, **kwargs)
            sizes.append((result.width, result.height, result.n))
            return result

        with fitz.open(self.source.pdf) as document:
            with patch.object(fitz.DisplayList, "get_pixmap", sample):
                _, paths, images, report = page_objects(document[0])
            self.assertEqual(len(images), 0, report)
            self.assertTrue(paths)
            self.assertTrue(sizes)
            self.assertEqual(set(sizes), {(1, 1, 4)})
            self.assertLessEqual(len(sizes), 1024)

            def cancel(**kwargs):
                raise InterruptedError("cancelled")

            with self.assertRaisesRegex(InterruptedError, "cancelled"):
                page_objects(document[0], checkpoint=cancel)


if __name__ == "__main__":
    unittest.main()
