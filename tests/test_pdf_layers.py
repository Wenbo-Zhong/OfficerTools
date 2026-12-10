import io
import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path

import fitz
from PIL import Image, ImageChops, ImageFilter, ImageStat
from pypdf import PdfWriter
from pypdf.generic import (ArrayObject, BooleanObject, DecodedStreamObject,
                           DictionaryObject, FloatObject, NameObject, NumberObject)

from officertools.engine.common import Job
from officertools.engine.dispatch import run
from officertools.engine.pdf_layers import page_objects


def array(values):
    return ArrayObject([FloatObject(value) for value in values])


def dictionary(**values):
    return DictionaryObject({NameObject("/"+key): value for key, value in values.items()})


class PdfLayerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.pdf = self.root/"source.pdf"
        self.writer = PdfWriter()
        self.font = self.writer._add_object(dictionary(Type=NameObject("/Font"), Subtype=NameObject("/Type1"),
                                                       BaseFont=NameObject("/Helvetica")))

    def tearDown(self):
        self.temp.cleanup()

    def stream(self, data, fields=None):
        stream = DecodedStreamObject()
        stream.set_data(data)
        stream.update(fields or {})
        return self.writer._add_object(stream)

    def page(self, content, resources=None):
        page = self.writer.add_blank_page(300, 400)
        page[NameObject("/Resources")] = dictionary(Font=dictionary(F=self.font), **(resources or {}))
        page[NameObject("/Contents")] = self.stream(
            b"q 0 1 0 rg 0 0 300 400 re f Q\n"
            b"BT /F 14 Tf 20 375 Td (Editable title) Tj ET\n"+content+
            b"\nq 0 0 1 rg 20 30 70 50 re f Q")

    def save(self):
        with self.pdf.open("wb") as output:
            self.writer.write(output)

    def roundtrip(self, check, regions, resampled_text=False):
        for tool, opts in (("pdf-to-word", {"word-mode": "positioned"}), ("pdf-to-ppt", {"ppt-mode": "editable"})):
            result = run(Job(tool, {"file": str(self.pdf), "dpi": "144", **opts}, self.root/tool))
            self.assertNotIn("整页外观", result.message)
            with zipfile.ZipFile(result.files[0]) as archive:
                xmls = ([archive.read("word/document.xml")] if tool == "pdf-to-word" else
                        [archive.read("ppt/slides/slide{}.xml".format(i+1)) for i in range(len(regions))])
                combined = b"\n".join(xmls)
                self.assertIn(b"a:custGeom", combined)
                self.assertIn(b"Editable title", combined)
                check(tool, combined, archive)
            converted = run(Job("office-convert", {"files": str(result.files[0]), "fmt": "pdf"},
                                self.root/(tool+"-roundtrip"))).files[0]
            with fitz.open(self.pdf) as original, fitz.open(converted) as output:
                self.assertEqual(len(output), len(original))
                for index, region in enumerate(regions):
                    before = original[index].get_pixmap(dpi=144)
                    after = output[index].get_pixmap(dpi=144)
                    bounds = tuple(round(value*2) for value in region)
                    a = Image.open(io.BytesIO(before.tobytes("png"))).convert("RGB").crop(bounds)
                    b = Image.open(io.BytesIO(after.tobytes("png"))).convert("RGB").crop(bounds)
                    # Raster placement is rounded on Office PDF export. Permit
                    # at most one pixel (0.5 pt here), not arbitrary relocation
                    # or font replacement, when comparing antialiased glyphs.
                    def outside_neighbours(first, second):
                        low, high = second.filter(ImageFilter.MinFilter(3)), second.filter(ImageFilter.MaxFilter(3))
                        return ImageChops.add(ImageChops.subtract(first, high), ImageChops.subtract(low, first))
                    error = ImageChops.lighter(outside_neighbours(a, b), outside_neighbours(b, a))
                    delta = max(ImageStat.Stat(error).mean)
                    self.assertLess(delta, 2, (tool, index, delta))
                    if resampled_text:
                        # Re-rendering a text alpha mask changes antialiasing,
                        # even when its position and encoded pixels are intact.
                        # Besides the one-pixel edge bound above, require the
                        # integrated ink/color to differ by less than 1/255.
                        self.assertLess(max(abs(x-y) for x, y in zip(
                            ImageStat.Stat(a).mean, ImageStat.Stat(b).mean)), 1, (tool, index))
                    else:
                        self.assertLess(max(ImageStat.Stat(ImageChops.difference(a, b)).mean), 6, (tool, index))
                    for x, y in ((10, 100), (250, 250), (40, 340)):
                        self.assertTrue(all(abs(a-b) <= 3 for a, b in zip(before.pixel(x*2, y*2), after.pixel(x*2, y*2))),
                                        (tool, index, x, y))

    def test_simple_masks_and_alpha_group_regions_remain_editable(self):
        function = dictionary(FunctionType=NumberObject(2), Domain=array([0, 1]),
                              C0=array([0]), C1=array([1]), N=NumberObject(1))
        shade = self.writer._add_object(dictionary(ShadingType=NumberObject(2), ColorSpace=NameObject("/DeviceGray"),
                    Coords=array([20, 0, 200, 0]), Function=function,
                    Extend=ArrayObject([BooleanObject(True), BooleanObject(True)])))
        group = dictionary(S=NameObject("/Transparency"), CS=NameObject("/DeviceGray"), I=BooleanObject(True))
        mask = self.stream(b"/Sh sh", dictionary(Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
                BBox=array([20, 180, 200, 300]), Group=group, Resources=dictionary(Shading=dictionary(Sh=shade))))
        gs = self.writer._add_object(dictionary(SMask=dictionary(S=NameObject("/Luminosity"), G=mask)))
        self.page(b"q /GS gs 1 0 0 rg 20 180 180 120 re f Q", {"ExtGState": dictionary(GS=gs)})
        alpha = self.writer._add_object(dictionary(ca=FloatObject(.5)))
        mask = self.stream(b"/A gs 1 g 20 180 180 120 re f", dictionary(Type=NameObject("/XObject"),
            Subtype=NameObject("/Form"), BBox=array([20, 180, 200, 300]), Group=group,
            Resources=dictionary(ExtGState=dictionary(A=alpha))))
        gs = self.writer._add_object(dictionary(SMask=dictionary(S=NameObject("/Alpha"), G=mask)))
        self.page(b"q /GS gs 1 0 0 rg 20 180 180 120 re f Q", {"ExtGState": dictionary(GS=gs)})
        form = self.stream(b"1 0 0 rg 20 180 120 100 re f 0 0 1 rg 80 220 120 100 re f",
                          dictionary(Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
                          BBox=array([20, 180, 200, 320]), Group=dictionary(S=NameObject("/Transparency"),
                          I=BooleanObject(True)), Resources=dictionary()))
        self.page(b"q /A gs /G Do Q", {"ExtGState": dictionary(A=alpha), "XObject": dictionary(G=form)})
        self.save()
        with fitz.open(self.pdf) as document:
            for index, page in enumerate(document):
                blocks, paths, images, report = page_objects(page)
                self.assertEqual(report["scope"], "objects")
                self.assertEqual(len(paths), 5 if index == 2 else 3)
                self.assertEqual(len(images), 0)
                self.assertEqual(report["count"], 0)
                if index == 2:
                    self.assertEqual([path["fill_opacity"] for path in paths[1:-1]], [.5]*3)
        self.roundtrip(lambda tool, xml, archive: self.assertEqual(
            len([name for name in archive.namelist() if name.startswith(("word/media/", "ppt/media/"))]), 0),
            [(15, 75, 210, 230)]*3)

    def test_text_clip_glyph_mask_and_partial_occlusion_preserve_full_source_text(self):
        self.page(b"q 20 180 90 100 re W n BT /F 42 Tf 20 210 Td (CLIPPED TEXT) Tj ET Q")
        self.page(b"q BT /F 48 Tf 20 220 Td 7 Tr [(MA) 10 (SK)] TJ ET 1 0 0 rg 0 0 300 400 re f Q")
        self.page(b"BT /F 42 Tf 20 210 Td (OVERLAPPED TEXT) Tj ET\n"
                  b"q 1 0 0 rg 75 180 70 55 re f Q")
        self.page(b"q 0 0 1 RG 1 0 0 rg 1.5 w BT /F 42 Tf 20 210 Td 2 Tr (OUTLINE) Tj ET Q")
        self.save()

        def check(tool, xml, archive):
            for text in (b"CLIPPED TEXT", b"MASK", b"OVERLAPPED TEXT", b"OUTLINE"):
                self.assertIn(text, xml)
            self.assertIn(b"w:vanish" if tool == "pdf-to-word" else b'<a:alpha val="0"', xml)
        self.roundtrip(check, [(15, 120, 290, 210)]*4)

    def test_translucent_non_nested_radial_is_local_and_preserves_other_vectors(self):
        shade = self.writer._add_object(dictionary(ShadingType=NumberObject(3), ColorSpace=NameObject("/DeviceRGB"),
            Coords=array([70, 230, 15, 160, 230, 40]),
            Function=dictionary(FunctionType=NumberObject(2), Domain=array([0, 1]), C0=array([1, 0, 0]),
                                C1=array([0, 0, 1]), N=NumberObject(1)),
            Extend=ArrayObject([BooleanObject(False), BooleanObject(False)])))
        alpha = self.writer._add_object(dictionary(ca=FloatObject(.5)))
        self.page(b"q /A gs /Sh sh Q", {"ExtGState": dictionary(A=alpha), "Shading": dictionary(Sh=shade)})
        self.save()
        with fitz.open(self.pdf) as document:
            _, paths, images, report = page_objects(document[0])
            self.assertEqual(report["scope"], "objects")
            self.assertEqual(len(paths), 2)
            self.assertEqual(len(images), 1)
        self.roundtrip(lambda *args: None, [(40, 120, 210, 220)])

    def test_unbounded_radial_with_real_image_keeps_text_and_each_paint(self):
        shade = self.writer._add_object(dictionary(
            ShadingType=NumberObject(3), ColorSpace=NameObject("/DeviceRGB"),
            Coords=array([100, 250, 0, 100, 250, 70]),
            Function=dictionary(FunctionType=NumberObject(2), Domain=array([0, 1]),
                                C0=array([1, 0, 0]), C1=array([0, 0, 1]), N=NumberObject(1)),
            Extend=ArrayObject([BooleanObject(True), BooleanObject(True)])))
        self.page(b"/Sh sh", {"Shading": dictionary(Sh=shade)})
        self.save()
        picture = Image.new("RGB", (8, 8), (240, 180, 10))
        buffer = io.BytesIO()
        picture.save(buffer, format="PNG")
        combined = self.root / "combined.pdf"
        with fitz.open(self.pdf) as document:
            document[0].insert_image((210, 280, 250, 330), stream=buffer.getvalue())
            document.save(combined)
        self.pdf = combined
        with fitz.open(self.pdf) as document:
            blocks, paths, images, report = page_objects(document[0])
            self.assertNotEqual(report.get("scope"), "page")
            self.assertEqual(len(images), 1)
            self.assertTrue(paths)
            self.assertIn("Editable title", "".join(
                span["text"] for block in blocks for line in block.get("lines", []) for span in line["spans"]))
            self.assertEqual(Image.open(io.BytesIO(images[0]["image"])).convert("RGB").tobytes(), picture.tobytes())
        self.roundtrip(lambda *args: None, [(200, 270, 260, 340)])

    def test_reused_nested_forms_keep_embedded_clipped_glyphs_and_transforms(self):
        with fitz.open() as source, fitz.open() as nested, fitz.open() as document:
            page = source.new_page(width=120, height=90)
            page.insert_font(fontname="Original", fontbuffer=fitz.Font("cjk").buffer)
            page.insert_text((5, 45), "裁剪文字", fontname="Original", fontsize=24)
            stream = page.get_contents()[-1]
            source.update_stream(stream, b"q 0 0 65 90 re W n\n"+source.xref_stream(stream)+b"\nQ")
            page.draw_rect((5, 60, 100, 80), color=None, fill=(0, 0, 1))
            source.subset_fonts()
            nested.new_page(width=120, height=90).show_pdf_page(fitz.Rect(0, 0, 120, 90), source, 0)
            page = document.new_page(width=300, height=400)
            page.draw_rect(page.rect, color=None, fill=(0, 1, 0))
            page.insert_text((20, 25), "Editable title", fontsize=14)
            page.show_pdf_page(fitz.Rect(20, 100, 140, 190), nested, 0)
            page.show_pdf_page(fitz.Rect(170, 160, 260, 280), nested, 0, rotate=90)
            page.draw_rect((20, 320, 90, 370), color=None, fill=(0, 0, 1))
            document.save(self.pdf)
        with fitz.open(self.pdf) as document:
            blocks, paths, images, report = page_objects(document[0])
            self.assertEqual(report["scope"], "objects")
            self.assertEqual(len(images), 2)
            text = [span["text"] for block in blocks for line in block.get("lines", []) for span in line["spans"]]
            self.assertEqual(text.count("裁剪文字"), 2)
            self.assertGreaterEqual(len(paths), 4)

        def check(tool, xml, archive):
            self.assertEqual(xml.count("裁剪文字".encode()), 2)
            self.assertEqual(len([name for name in archive.namelist()
                                  if name.startswith(("word/media/", "ppt/media/"))]), 2)
        self.roundtrip(check, [(15, 90, 270, 290)])

    def test_image_opacity_preserves_backdrop_and_independent_shapes(self):
        image = self.stream(bytes((255, 0, 0))*40*30, dictionary(Type=NameObject("/XObject"),
            Subtype=NameObject("/Image"), Width=NumberObject(40), Height=NumberObject(30),
            ColorSpace=NameObject("/DeviceRGB"), BitsPerComponent=NumberObject(8)))
        alpha = self.writer._add_object(dictionary(ca=FloatObject(.4)))
        self.page(b"q 120 0 0 90 30 190 cm /A gs /Im Do Q",
                  {"XObject": dictionary(Im=image), "ExtGState": dictionary(A=alpha)})
        self.save()
        self.roundtrip(lambda *args: None, [(20, 100, 170, 230)])

    def test_nonisolated_blend_keeps_actual_backdrop_and_visible_editable_text(self):
        blend = self.writer._add_object(dictionary(BM=NameObject("/Multiply")))
        form = self.stream(b"/B gs .8 .3 1 rg 20 180 180 120 re f",
            dictionary(Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
                       BBox=array([20, 180, 200, 300]),
                       Group=dictionary(S=NameObject("/Transparency"), I=BooleanObject(False)),
                       Resources=dictionary(ExtGState=dictionary(B=blend))))
        self.page(b"/G Do", {"XObject": dictionary(G=form)})
        self.save()
        with fitz.open(self.pdf) as source:
            blocks, paths, images, report = page_objects(source[0])
            self.assertEqual(report["scope"], "objects")
            self.assertEqual(report["count"], 0)
            self.assertTrue(paths)
            self.assertEqual(len(images), 0)
            self.assertFalse(any(span.get("appearance_preserved") for block in blocks
                                 for line in block.get("lines", []) for span in line["spans"]))
        for tool, opts in (("pdf-to-word", {"word-mode": "positioned"}), ("pdf-to-ppt", {"ppt-mode": "editable"})):
            result = run(Job(tool, {"file": str(self.pdf), **opts}, self.root/tool))
            self.assertNotIn("整页外观", result.message)
            with zipfile.ZipFile(result.files[0]) as archive:
                self.assertFalse(any(name.startswith(("word/media/", "ppt/media/"))
                                     for name in archive.namelist()))
            converted = run(Job("office-convert", {"files": str(result.files[0]), "fmt": "pdf"},
                                self.root/(tool+"-blend"))).files[0]
            with fitz.open(self.pdf) as source, fitz.open(converted) as output:
                before, after = source[0].get_pixmap(), output[0].get_pixmap()
                for x, y in ((10, 100), (70, 150), (170, 200), (40, 340)):
                    self.assertTrue(all(abs(a-b) <= 3 for a, b in zip(before.pixel(x, y), after.pixel(x, y))),
                                    (tool, x, y, before.pixel(x, y), after.pixel(x, y)))

    def test_text_shear_mirror_and_powerpoint_scaling_keep_native_pdf_appearance(self):
        expected_images = []
        def fingerprint(image):
            rgba = image.convert("RGBA")
            return rgba.size, hashlib.sha256(rgba.tobytes()).hexdigest()
        with fitz.open() as document:
            for matrix in (fitz.Matrix(1.6, 1), fitz.Matrix(.6, 1), fitz.Matrix(1, 1.5),
                           fitz.Matrix(1, 0, .35, 1, 0, 0), fitz.Matrix(1, .3, 0, 1, 0, 0),
                           fitz.Matrix(-1, 1)):
                page = document.new_page(width=300, height=400)
                page.draw_rect(page.rect, color=None, fill=(0, 1, 0))
                page.insert_text((20, 25), "Editable title", fontsize=14)
                page.insert_font(fontname="Original", fontbuffer=fitz.Font("cjk").buffer)
                origin = fitz.Point(80 if matrix.a > 0 else 180, 180)
                page.insert_text(origin, "Affine Hgjy", fontname="Original", fontsize=20,
                                 morph=(origin, matrix))
                page.draw_rect((20, 320, 90, 370), color=None, fill=(0, 0, 1))
                # Independently render just the input glyphs, without using
                # the production paint-isolation or appearance-export code.
                with fitz.open() as reference:
                    only_text = reference.new_page(width=300, height=400)
                    only_text.insert_font(fontname="Original", fontbuffer=fitz.Font("cjk").buffer)
                    only_text.insert_text(origin, "Affine Hgjy", fontname="Original", fontsize=20,
                                          morph=(origin, matrix))
                    image = Image.open(io.BytesIO(only_text.get_pixmap(dpi=144, alpha=True).tobytes("png")))
                    expected_images.append(fingerprint(image.crop(image.getchannel("A").getbbox())))
            document.subset_fonts()
            document.save(self.pdf)

        def check(tool, xml, archive):
            self.assertIn(b"Affine Hgjy", xml)
            images = [fingerprint(Image.open(io.BytesIO(archive.read(name)))) for name in archive.namelist()
                      if name.startswith(("word/media/", "ppt/media/"))]
            self.assertCountEqual(images, expected_images[3:] if tool == "pdf-to-word" else expected_images)
        # Compare special appearances and also check that the ordinary title
        # and both independent vectors remain native editable objects.
        self.roundtrip(check, [(65, 150, 260, 190)]*3+[(15, 110, 260, 210)]*3, resampled_text=True)


if __name__ == "__main__":
    unittest.main()
