"""Whole-page backdrop colors with independent PDF and Office verification."""
import unittest
from unittest.mock import patch

import fitz
import numpy as np
from PIL import Image, ImageFilter
from pypdf.generic import BooleanObject, FloatObject, NameObject, NumberObject

from officertools.engine.pdf_blend import BLEND_MODES
from officertools.engine.pdf_layers import page_objects
from test_pdf_blend import native_regions
import test_pdf_groups as fixtures
from test_pdf_layers import array, dictionary


class PdfBackdropTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.PdfGroupTests()
        self.fixture.setUp()
        self.source = self.fixture.source

    def tearDown(self):
        self.fixture.tearDown()

    def compare(self, page, paths):
        with native_regions(paths) as native:
            before = page.get_pixmap(dpi=144, alpha=True)
            after = native[0].get_pixmap(dpi=144, alpha=True)
            first = np.frombuffer(before.samples, "uint8").reshape(before.height, before.width, 4)
            second = np.frombuffer(after.samples, "uint8").reshape(after.height, after.width, 4)
            image = Image.frombytes("RGBA", (before.width, before.height), before.samples)
            flat = np.all(np.asarray(image.filter(ImageFilter.MinFilter(5))) ==
                          np.asarray(image.filter(ImageFilter.MaxFilter(5))), axis=2)[120:620]
            error = np.abs(first[120:620].astype("int16")-second[120:620].astype("int16"))
            self.assertLessEqual(int(error[flat].max()), 4, page.number)
            self.assertLess(float(error.mean()), 1, page.number)

    @staticmethod
    def no_pictures(tool, xml, archive):
        assert not any(name.startswith(("word/media/", "ppt/media/")) for name in archive.namelist())

    def test_nonisolated_rgb_groups_use_actual_opaque_and_transparent_backdrops(self):
        for background in (True, False):
            for mode in BLEND_MODES:
                for external in (1, .5):
                    self.fixture.group_page(isolated=False, blend="/"+mode, external=external)
                    if not background:
                        stream = self.source.writer.pages[-1]["/Contents"].get_object()
                        stream.set_data(stream.get_data().replace(
                            b"q 0 1 0 rg 0 0 300 400 re f Q\n", b""))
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
                    self.compare(page, paths)
        self.source.roundtrip(self.no_pictures, [(15, 75, 210, 230)]*44)

    def test_nested_groups_keep_affine_clips_holes_and_different_backdrops(self):
        source = self.source
        blend = source.writer._add_object(dictionary(ca=FloatObject(.4), BM=NameObject("/SoftLight")))
        alpha = source.writer._add_object(dictionary(ca=FloatObject(.6)))
        leaf = source.stream(
            b"20 180 180 120 re 80 210 50 35 re W* n "
            b"/A gs .2 .5 .8 rg 20 180 130 100 re f .9 .3 .4 rg 65 205 140 100 re f",
            dictionary(Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
                       BBox=array([20, 180, 205, 305]),
                       Group=dictionary(S=NameObject("/Transparency"), I=BooleanObject(False)),
                       Resources=dictionary(ExtGState=dictionary(A=blend))))
        for isolation in (None, False, True):
            fields = dictionary(Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
                                BBox=array([15, 175, 220, 310]),
                                Resources=dictionary(ExtGState=dictionary(A=alpha),
                                                     XObject=dictionary(G=leaf)))
            if isolation is not None:
                fields[NameObject("/Group")] = dictionary(
                    S=NameObject("/Transparency"), I=BooleanObject(isolation))
            parent = source.stream(b"/A gs .3 .6 .1 rg 30 190 170 100 re f /G Do "
                                   b".5 .2 .7 rg 100 200 70 80 re f", fields)
            for matrix in ((1, 0, 0, 1, 0, 0), (.8, .15, -.1, .8, 35, 20)):
                source.page(("q "+" ".join(map(str, matrix))+" cm /A gs /G Do Q").encode(),
                            {"ExtGState": dictionary(A=alpha), "XObject": dictionary(G=parent)})
        source.save()
        with fitz.open(source.pdf) as document:
            for page in document:
                with self.subTest(page=page.number):
                    _, paths, images, report = page_objects(page)
                    self.assertEqual(len(images), 0, report)
                    self.compare(page, paths)
        source.roundtrip(self.no_pictures, [(5, 65, 245, 300)]*6)

    def test_nonuniform_colors_masks_text_and_small_regions_keep_original_appearance(self):
        source = self.source
        transfer = dictionary(FunctionType=NumberObject(2), Domain=array([0, 1]),
                              C0=array([0]), C1=array([1]), N=NumberObject(2))
        for commands, values in (
                (b"/DeviceCMYK cs 0 1 0 0 scn 20 180 120 100 re f", {}),
                (b"BT /F 20 Tf 30 220 Td (Group text) Tj ET", {}),
                (b"1 0 0 rg 20 180 .2 100 re f", {}),
                (b"1 0 0 RG .1 w 20 180 m 180 280 l S", {}),
                (b"1 0 0 rg 20 180 120 100 re f", {"TR": transfer}),
                (b"1 0 0 rg 20 180 120 100 re f", {"OP": BooleanObject(True)}),
                (b"1 0 0 rg 20 180 120 100 re f", {"AIS": BooleanObject(True)})):
            state = source.writer._add_object(dictionary(BM=NameObject("/Multiply"), **values))
            form = source.stream(b"/A gs "+commands, dictionary(
                Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
                BBox=array([15, 175, 205, 305]),
                Group=dictionary(S=NameObject("/Transparency"), I=BooleanObject(False)),
                Resources=dictionary(Font=dictionary(F=source.font), ExtGState=dictionary(A=state))))
            source.page(b"/G Do", {"XObject": dictionary(G=form)})
        source.save()
        with fitz.open(source.pdf) as document:
            for page in document:
                _, paths, images, report = page_objects(page)
                self.assertFalse(paths, (page.number, report))
                self.assertEqual(len(images), 1, (page.number, report))
                self.assertEqual(report["scope"], "page")

    def test_external_blend_has_bounded_native_samples_and_cancellation(self):
        source = self.source
        state = source.writer._add_object(dictionary(BM=NameObject("/Multiply"), ca=FloatObject(.6)))
        form = source.stream(b".7 .2 .9 rg 20 180 180 120 re f", dictionary(
            Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
            BBox=array([20, 180, 200, 300]),
            Group=dictionary(S=NameObject("/Transparency"), I=BooleanObject(False)),
            Resources=dictionary()))
        source.page(b"q /A gs /G Do Q", {"ExtGState": dictionary(A=state), "XObject": dictionary(G=form)})
        source.save()
        original, sizes = fitz.DisplayList.get_pixmap, []

        def render(display, *args, **kwargs):
            result = original(display, *args, **kwargs)
            sizes.append((result.width, result.height, result.n))
            return result

        with fitz.open(source.pdf) as document:
            with patch.object(fitz.DisplayList, "get_pixmap", render):
                _, paths, images, report = page_objects(document[0])
            self.assertEqual(len(images), 0, report)
            self.assertTrue(sizes)
            self.assertLessEqual(len(sizes), 1024)
            self.assertEqual(set(sizes), {(1, 1, 4)})
            self.compare(document[0], paths)

            def cancel(**kwargs):
                raise InterruptedError("cancelled")

            with self.assertRaisesRegex(InterruptedError, "cancelled"):
                page_objects(document[0], checkpoint=cancel)
        source.roundtrip(self.no_pictures, [(15, 75, 210, 230)])


if __name__ == "__main__":
    unittest.main()
