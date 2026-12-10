import hashlib
import io
import json
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path

import fitz
from PIL import Image, ImageChops, ImageStat
from pypdf import PdfWriter
from pypdf.generic import ArrayObject, BooleanObject, DecodedStreamObject, NameObject, NumberObject

from test_pdf_layers import array, dictionary
from officertools.engine.common import Job
from officertools.engine.dispatch import run
from officertools.engine.pdf_layers import page_objects
from officertools.engine.pdf_radial import _radial_triangles


def radial(coords, extend=(False, False), space="/DeviceRGB"):
    first, last = {"/DeviceRGB": ((1, .1, .2), (.1, .2, 1)),
                   "/DeviceGray": ((.1,), (.9,)),
                   "/DeviceCMYK": ((.1, .8, .1, .2), (.7, .1, .2, .1))}[space]
    return dictionary(ShadingType=NumberObject(3), ColorSpace=NameObject(space), Coords=array(coords),
                      Extend=ArrayObject([BooleanObject(value) for value in extend]),
                      Function=dictionary(FunctionType=NumberObject(2), Domain=array([0, 1]),
                                          C0=array(first), C1=array(last), N=NumberObject(1)))


def specimen(path):
    writer = PdfWriter()
    for coords, extend, space in (
            ((70, 230, 15, 160, 230, 40), (False, False), "/DeviceRGB"),
            ((70, 230, 40, 160, 230, 15), (False, False), "/DeviceRGB"),
            ((70, 230, 20, 160, 230, 20), (False, False), "/DeviceRGB"),
            ((70, 230, 0, 160, 230, 40), (True, True), "/DeviceRGB"),
            ((70, 230, 20, 160, 230, 20), (True, True), "/DeviceGray"),
            ((70, 230, 40, 160, 230, 15), (True, True), "/DeviceCMYK")):
        shading = radial(coords, extend, space)
        shading[NameObject("/BBox")] = array([20, 160, 250, 290])
        page = writer.add_blank_page(300, 400)
        font = writer._add_object(dictionary(Type=NameObject("/Font"), Subtype=NameObject("/Type1"),
                                             BaseFont=NameObject("/Helvetica")))
        page[NameObject("/Resources")] = dictionary(
            Shading=dictionary(Sh=writer._add_object(shading)), Font=dictionary(F=font))
        content = DecodedStreamObject()
        content.set_data(b"0 .6 .8 rg 0 0 300 400 re f\n"
                         b"q 20 160 230 130 re 100 210 30 30 re W* n /Sh sh Q\n"
                         b"BT /F 14 Tf 20 375 Td (Editable radial title) Tj ET")
        page[NameObject("/Contents")] = writer._add_object(content)
    with path.open("wb") as output:
        writer.write(output)


class PdfRadialTests(unittest.TestCase):
    def test_native_radial_float32_geometry_and_parameter_order(self):
        reference = json.loads((Path(__file__).parent/"fixtures/pdf_radial_native.json").read_text())
        self.assertEqual(reference["renderer"], "MuPDF 1.24.10")
        for case in reference["cases"]:
            with self.subTest(coords=case["coords"], matrix=case["matrix"], extend=case["extend"]):
                triangles = list(_radial_triangles(radial(case["coords"], case["extend"]),
                                                   fitz.Matrix(*case["matrix"])))
                self.assertEqual(len(triangles), case["triangles"])
                packed = b"".join(struct.pack("<f", value) for triangle in triangles
                                  for point, color in triangle for value in (*point, *color))
                self.assertEqual(hashlib.sha256(packed).hexdigest(), case["float32_sha256"])

    def test_invalid_radial_coordinates_extensions_and_matrix_are_rejected(self):
        for invalid in ("negative-radius", "truncated", "infinite", "extend", "matrix"):
            with self.subTest(invalid=invalid):
                source = radial((70, 230, 15, 160, 230, 40))
                matrix = fitz.Identity
                if invalid == "negative-radius":
                    source[NameObject("/Coords")] = array([70, 230, -1, 160, 230, 40])
                elif invalid == "truncated":
                    source[NameObject("/Coords")] = array([70, 230, 15])
                elif invalid == "infinite":
                    source[NameObject("/Coords")] = array([70, 230, float("inf"), 160, 230, 40])
                elif invalid == "extend":
                    source[NameObject("/Extend")] = ArrayObject([BooleanObject(True)])
                else:
                    matrix = fitz.Matrix(0, 0, 0, 0, 0, 0)
                with self.assertRaises(ValueError):
                    list(_radial_triangles(source, matrix))

    def test_nonnested_equal_reverse_extended_gray_and_cmyk_radials_roundtrip_as_shapes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root/"radial.pdf"
            specimen(source)
            with fitz.open(source) as document:
                for page in document:
                    blocks, paths, images, report = page_objects(page)
                    self.assertEqual(images, [])
                    self.assertNotEqual(report.get("scope"), "page")
                    self.assertTrue(paths)
                    self.assertTrue(blocks)
            for tool, options in (("pdf-to-word", {"word-mode": "positioned"}),
                                  ("pdf-to-ppt", {"ppt-mode": "editable"})):
                result = run(Job(tool, {"file": str(source), **options}, root/tool))
                with zipfile.ZipFile(result.files[0]) as archive:
                    self.assertFalse(any(name.startswith(("word/media/", "ppt/media/"))
                                         for name in archive.namelist()))
                    xml = b"\n".join(archive.read(name) for name in archive.namelist()
                                     if name.endswith(".xml"))
                    self.assertIn(b"a:gradFill", xml)
                    self.assertIn(b"Editable radial title", xml)
                converted = run(Job("office-convert", {"files": str(result.files[0]), "fmt": "pdf"},
                                    root/(tool+"-roundtrip"))).files[0]
                with fitz.open(source) as before, fitz.open(converted) as after:
                    self.assertEqual(len(after), 6)
                    for index in range(6):
                        a, b = before[index].get_pixmap(dpi=144), after[index].get_pixmap(dpi=144)
                        aa = Image.open(io.BytesIO(a.tobytes("png"))).convert("RGB")
                        bb = Image.open(io.BytesIO(b.tobytes("png"))).convert("RGB")
                        difference = ImageChops.difference(aa.crop((30, 210, 510, 490)),
                                                          bb.crop((30, 210, 510, 490)))
                        self.assertLess(max(ImageStat.Stat(difference).mean), 3, (tool, index))
                        # Both the hole and the BBox exterior retain the
                        # original background, even with unbounded extensions.
                        for x, y in ((115, 175), (270, 175)):
                            self.assertLessEqual(max(abs(u-v) for u, v in
                                                     zip(a.pixel(x*2, y*2), b.pixel(x*2, y*2))), 2)


if __name__ == "__main__":
    unittest.main()
