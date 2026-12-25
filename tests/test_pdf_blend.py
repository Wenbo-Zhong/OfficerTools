import io
import random
import unittest

import fitz
import numpy as np
from PIL import Image, ImageFilter
from pypdf import PdfWriter
from pypdf.generic import BooleanObject, DecodedStreamObject, FloatObject, NameObject

import test_pdf_layers as fixtures
from test_pdf_layers import array, dictionary
from officertools.engine.pdf_blend import BLEND_MODES
from officertools.engine.pdf_layers import page_objects
from officertools.engine.pdf_shapes import path_commands


def native_regions(paths, width=300, height=400):
    """Independent PDF encoding of exported region geometry/color/alpha."""
    writer = PdfWriter()
    page = writer.add_blank_page(width, height)
    states, commands = {}, []
    for index, path in enumerate(paths):
        name = "A"+str(index)
        states[name] = writer._add_object(dictionary(ca=FloatObject(path["fill_opacity"])))
        commands.append(f"/{name} gs {' '.join(map(str, path['fill']))} rg")
        for kind, points in path_commands(path):
            commands.append("h" if kind == "z" else
                            " ".join(f"{p.x:.9f} {height-p.y:.9f}" for p in points)+" "+kind)
        commands.append("f")
    stream = DecodedStreamObject()
    stream.set_data(" ".join(commands).encode())
    page[NameObject("/Contents")] = writer._add_object(stream)
    page[NameObject("/Resources")] = dictionary(ExtGState=dictionary(**states))
    output = io.BytesIO()
    writer.write(output)
    return fitz.open(stream=output.getvalue(), filetype="pdf")


class PdfBlendTests(unittest.TestCase):
    def setUp(self):
        self.source = fixtures.PdfLayerTests()
        self.source.setUp()

    def tearDown(self):
        self.source.tearDown()

    def page(self, mode, alpha=.5, extra=b"", background=True):
        state = self.source.writer._add_object(dictionary(
            ca=FloatObject(alpha), CA=FloatObject(.7), BM=NameObject("/"+mode)))
        self.source.page(
            b"q .2 .5 .8 rg 20 180 140 120 re f "
            b"/A gs .9 .3 .4 rg 80 220 120 100 re f "
            b".4 .8 .2 RG 8 w 30 200 160 80 re B Q "+extra,
            {"ExtGState": dictionary(A=state)})
        if not background:
            page = self.source.writer.pages[-1]
            reference = page["/Contents"].get_object()
            reference.set_data(reference.get_data().replace(b"q 0 1 0 rg 0 0 300 400 re f Q\n", b""))

    def test_separable_rgb_blends_keep_native_color_regions_and_office_editability(self):
        for mode in BLEND_MODES:
            self.page(mode)
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for index, page in enumerate(document):
                with self.subTest(mode=BLEND_MODES[index]):
                    blocks, paths, images, report = page_objects(page)
                    self.assertFalse(images, report)
                    self.assertEqual(report["scope"], "objects")
                    self.assertEqual(report["composited_regions"], len(paths))
                    self.assertTrue(paths)
                    self.assertTrue(blocks)
                    with native_regions(paths) as native:
                        before, after = page.get_pixmap(dpi=144, alpha=True), native[0].get_pixmap(dpi=144, alpha=True)
                        for x, y in ((50, 110), (110, 130), (180, 90), (180, 180), (30, 150), (30, 195)):
                            self.assertLessEqual(max(abs(a-b) for a, b in zip(
                                before.pixel(x*2, y*2), after.pixel(x*2, y*2))), 4, (index, x, y))
        def check(tool, xml, archive):
            self.assertFalse(any(name.startswith(("word/media/", "ppt/media/"))
                                 for name in archive.namelist()))
        self.source.roundtrip(check, [(5, 65, 270, 285)]*len(BLEND_MODES))

    def test_device_gray_and_cmyk_page_groups_use_native_page_colors(self):
        for space in ("/DeviceGray", "/DeviceCMYK"):
            for mode in ("Multiply", "Screen"):
                self.page(mode)
                self.source.writer.pages[-1][NameObject("/Group")] = dictionary(
                    S=NameObject("/Transparency"), I=BooleanObject(True), CS=NameObject(space))
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for page in document:
                _, paths, images, report = page_objects(page)
                self.assertFalse(images, report)
                self.assertGreater(report["composited_regions"], 1)
                with native_regions(paths) as native:
                    original, reconstructed = (p.get_pixmap(dpi=144) for p in (page, native[0]))
                    for x, y in ((50, 110), (110, 130), (180, 90), (180, 180), (30, 150), (30, 195)):
                        self.assertLessEqual(max(abs(a-b) for a, b in zip(
                            original.pixel(x*2, y*2), reconstructed.pixel(x*2, y*2))), 2)
        self.source.roundtrip(lambda tool, xml, archive: self.assertFalse(any(
            name.startswith(("word/media/", "ppt/media/")) for name in archive.namelist())),
            [(5, 65, 270, 285)]*4)

    def test_transparent_backdrops_and_partial_source_alpha_keep_all_channels(self):
        for mode in ("Multiply", "Screen", "SoftLight", "Difference"):
            for alpha in (.15, .3, .7, 1):
                self.page(mode, alpha, background=False)
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for index, page in enumerate(document):
                _, paths, images, report = page_objects(page)
                self.assertFalse(images, report)
                with native_regions(paths) as native:
                    before, after = page.get_pixmap(dpi=144, alpha=True), native[0].get_pixmap(dpi=144, alpha=True)
                    for x, y in ((10, 110), (50, 110), (110, 130), (180, 90), (180, 180), (30, 150)):
                        self.assertLessEqual(max(abs(a-b) for a, b in zip(
                            before.pixel(x*2, y*2), after.pixel(x*2, y*2))), 4, (index, x, y))

    def test_repeated_blends_retain_raw_pixels_on_transparent_backdrops(self):
        randomizer = random.Random(202612100340)
        for index in range(10):
            states, commands = {}, ["q"]
            for paint in range(3+index % 10):
                name = "A"+str(paint)
                mode = BLEND_MODES[(index+paint) % len(BLEND_MODES)]
                alpha = randomizer.choice((.05, .15, .3, .5, .7, .9, 1))
                states[name] = self.source.writer._add_object(dictionary(ca=FloatObject(alpha), BM=NameObject("/"+mode)))
                color = [randomizer.randint(0, 10)/10 for _ in range(3)]
                x, y = randomizer.randint(20, 160), randomizer.randint(150, 250)
                w, h = randomizer.randint(30, 120), randomizer.randint(30, 90)
                commands.append(f"/{name} gs {' '.join(map(str, color))} rg {x} {y} {w} {h} re f")
            commands.append("Q")
            self.source.page(" ".join(commands).encode(), {"ExtGState": dictionary(**states)})
            if index % 2:
                reference = self.source.writer.pages[-1]["/Contents"].get_object()
                reference.set_data(reference.get_data().replace(b"q 0 1 0 rg 0 0 300 400 re f Q\n", b""))
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for page in document:
                _, paths, images, report = page_objects(page)
                self.assertFalse(images, report)
                with native_regions(paths) as native:
                    before, after = page.get_pixmap(dpi=144, alpha=True), native[0].get_pixmap(dpi=144, alpha=True)
                    first = np.frombuffer(before.samples, "uint8").reshape(before.height, before.width, 4)
                    second = np.frombuffer(after.samples, "uint8").reshape(after.height, after.width, 4)
                    image = Image.frombytes("RGBA", (before.width, before.height), before.samples)
                    flat = np.all(np.asarray(image.filter(ImageFilter.MinFilter(5))) ==
                                  np.asarray(image.filter(ImageFilter.MaxFilter(5))), axis=2)[120:620]
                    error = np.abs(first[120:620].astype("int16")-second[120:620].astype("int16"))
                    self.assertLessEqual(int(error[flat].max()), 4, page.number)
                    self.assertLess(float(error.mean()), 1, page.number)

    def test_cmyk_colors_are_verified_and_special_paints_keep_original_page(self):
        self.page("Hue", extra=b"0 1 0 0 k 80 220 120 100 re f")
        self.page("Multiply", extra=b"1 0 0 rg 15 370 130 25 re f")
        group = dictionary(S=NameObject("/Transparency"), I=BooleanObject(False))
        form = self.source.stream(b"1 0 0 rg 80 220 120 100 re f "
                                  b"BT /F 20 Tf 85 250 Td (Group text) Tj ET", dictionary(
            Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
            BBox=array([80, 220, 200, 320]), Group=group,
            Resources=dictionary(Font=dictionary(F=self.source.font))))
        state = self.source.writer._add_object(dictionary(BM=NameObject("/Multiply")))
        self.source.page(b"q /A gs /G Do Q",
                         {"ExtGState": dictionary(A=state), "XObject": dictionary(G=form)})
        mask = self.source.stream(b"1 g 80 220 120 100 re f", dictionary(
            Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
            BBox=array([80, 220, 200, 320]), Group=group, Resources=dictionary()))
        state = self.source.writer._add_object(dictionary(
            BM=NameObject("/Multiply"), SMask=dictionary(S=NameObject("/Alpha"), G=mask)))
        self.source.page(b"/A gs 1 0 0 rg 80 220 120 100 re f", {"ExtGState": dictionary(A=state)})
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for page in document:
                blocks, paths, images, report = page_objects(page)
                if page.number == 0:
                    from test_pdf_backdrop import PdfBackdropTests
                    self.assertEqual(report["scope"], "objects")
                    self.assertEqual(report["count"], 0)
                    self.assertEqual(len(images), 0)
                    self.assertTrue(paths)
                    PdfBackdropTests().compare(page, paths)
                    continue
                self.assertEqual(report["scope"], "page")
                self.assertFalse(paths)
                self.assertEqual(len(images), 1)
                self.assertTrue(all(span["appearance_preserved"] for block in blocks
                                    for line in block.get("lines", []) for span in line["spans"]))


if __name__ == "__main__":
    unittest.main()
