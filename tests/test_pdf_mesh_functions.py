import io
import json
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path

import fitz
from PIL import Image, ImageChops, ImageStat
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DecodedStreamObject, NameObject, NumberObject

from test_pdf_functions import array, dictionary, sampled
from test_pdf_mesh import mesh
from officertools.engine.common import Job
from officertools.engine.dispatch import run
from officertools.engine.pdf_layers import page_objects
from officertools.engine.pdf_mesh import _triangles, editable_mesh


def exponential(first, last, domain=(-1, 1)):
    return dictionary(FunctionType=NumberObject(2), Domain=array(domain),
                      C0=array(first), C1=array(last), N=NumberObject(2),
                      Range=array([0, 1]*len(first)))


def specimen(path, cases):
    writer = PdfWriter()
    for kind, function in cases:
        records = ([(0, 30, 240, 0), (0, 270, 240, 255), (0, 30, 80, 128)]
                   if kind == 4 else [(x, y, value) for y in (80, 160, 240)
                                     for x, value in ((30, 0), (150, 128), (270, 255))])
        source = mesh(kind, records, gray=True)
        source[NameObject("/ColorSpace")] = NameObject("/DeviceRGB")
        source[NameObject("/Decode")] = array([0, 4095, 0, 4095, -1, 1])
        source[NameObject("/Function")] = (
            ArrayObject([writer._add_object(item) for item in function])
            if isinstance(function, list) else writer._add_object(function))
        page = writer.add_blank_page(300, 400)
        font = writer._add_object(dictionary(Type=NameObject("/Font"), Subtype=NameObject("/Type1"),
                                             BaseFont=NameObject("/Helvetica")))
        page[NameObject("/Resources")] = dictionary(
            Shading=dictionary(Sh=writer._add_object(source)), Font=dictionary(F=font))
        content = DecodedStreamObject()
        content.set_data(b"0 .6 .8 rg 0 0 300 400 re f\nq 30 80 240 160 re W n /Sh sh Q\n"
                         b"BT /F 14 Tf 20 375 Td (Editable function title) Tj ET")
        page[NameObject("/Contents")] = writer._add_object(content)
    with path.open("wb") as output:
        writer.write(output)


def native_reference(page):
    native = fitz.mupdf.pdf_document_from_fz_document(page.parent.this)
    resources = fitz.mupdf.pdf_dict_gets(fitz.mupdf.pdf_lookup_page_obj(native, page.number), "Resources")
    return native, fitz.mupdf.pdf_dict_gets(fitz.mupdf.pdf_dict_gets(resources, "Shading"), "Sh")


class PdfMeshFunctionTests(unittest.TestCase):
    def test_pinned_native_scalar_samples_match_float32_values(self):
        reference = json.loads((Path(__file__).parent / "fixtures/pdf_mesh_function_native.json").read_text())
        self.assertEqual(reference["renderer"], "MuPDF 1.24.10")
        for case in reference["cases"]:
            with self.subTest(kind=case["kind"], coordinates=case["coordinates"],
                              components=case["components"], decode=case["decode"]):
                source = DecodedStreamObject()
                source.set_data(bytes.fromhex(case["data_hex"]))
                source.update(dictionary(
                    ShadingType=NumberObject(case["kind"]), ColorSpace=NameObject(case["space"]),
                    BitsPerCoordinate=NumberObject(case["coordinates"]),
                    BitsPerComponent=NumberObject(case["components"]), Decode=array(case["decode"]),
                    Function=exponential((0, 0, 0), (1, 1, 1), domain=case["decode"][4:])))
                source.update(dictionary(**(
                    {"BitsPerFlag": NumberObject(case["flags"])} if case["kind"] == 4
                    else {"VerticesPerRow": NumberObject(case["width"])})))
                actual = list(_triangles(source, fitz.Identity))
                self.assertEqual(len(actual), len(case["triangles"]))
                for triangle, expected in zip(actual, case["triangles"]):
                    for (point, value), (source_point, source_value) in zip(triangle, expected):
                        self.assertEqual([struct.pack("f", x) for x in (*point, *value)],
                                         [struct.pack("f", x) for x in (*source_point, *source_value)])

    def test_scalar_decode_keeps_nondefault_domain_and_shared_geometry(self):
        source = mesh(4, [(0, 30, 240, 0), (0, 270, 240, 255), (0, 30, 80, 128)], gray=True)
        source[NameObject("/ColorSpace")] = NameObject("/DeviceRGB")
        source[NameObject("/Decode")] = array([0, 4095, 0, 4095, -1, 1])
        source[NameObject("/Function")] = exponential((.1, .2, .4), (.9, .6, .2))
        triangles = list(_triangles(source, fitz.Identity))
        self.assertEqual(len(triangles), 1)
        self.assertEqual(triangles[0][0][1], (-1,))
        self.assertAlmostEqual(triangles[0][1][1][0], 1, places=6)
        self.assertAlmostEqual(triangles[0][2][1][0], 1/255, places=6)

    def test_nonlinear_lookup_and_individual_functions_remain_editable_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "functions.pdf"
            specimen(source, [(4, exponential((.1, .2, .4), (.9, .6, .2))),
                              (5, [exponential((a,), (b,)) for a, b in
                                   ((.1, .9), (.2, .6), (.4, .2))])])
            with fitz.open(source) as document:
                for page in document:
                    _, paths, images, report = page_objects(page)
                    self.assertEqual(images, [])
                    self.assertNotEqual(report.get("scope"), "page")
                    gradients = [item["gradient"] for item in paths if "gradient" in item]
                    self.assertTrue(gradients)
                    # Both ends of the parameter range are red; its center is
                    # dark blue. Interpolating endpoint colors would lose this.
                    self.assertTrue(any(min(color[0] for _, color in item["stops"]) < .11
                                        and max(color[0] for _, color in item["stops"]) > .88
                                        for item in gradients))
            for tool, options in (("pdf-to-word", {"word-mode": "positioned"}),
                                  ("pdf-to-ppt", {"ppt-mode": "editable"})):
                result = run(Job(tool, {"file": str(source), **options}, root / tool))
                with zipfile.ZipFile(result.files[0]) as archive:
                    self.assertFalse(any(name.startswith(("word/media/", "ppt/media/"))
                                         for name in archive.namelist()))
                    xml = b"\n".join(archive.read(name) for name in archive.namelist()
                                     if name.endswith(".xml"))
                    self.assertIn(b"a:gradFill", xml)
                    self.assertIn(b"Editable function title", xml)
                converted = run(Job("office-convert", {"files": str(result.files[0]), "fmt": "pdf"},
                                    root / (tool+"-roundtrip"))).files[0]
                with fitz.open(source) as before, fitz.open(converted) as after:
                    self.assertEqual(len(after), 2)
                    for index in range(2):
                        a, b = before[index].get_pixmap(dpi=144), after[index].get_pixmap(dpi=144)
                        aa = Image.open(io.BytesIO(a.tobytes("png"))).convert("RGB")
                        bb = Image.open(io.BytesIO(b.tobytes("png"))).convert("RGB")
                        difference = ImageChops.difference(aa.crop((50, 310, 550, 650)),
                                                          bb.crop((50, 310, 550, 650)))
                        self.assertLess(max(ImageStat.Stat(difference).mean), 3, (tool, index))

    def test_unsupported_function_appearance_and_translucency_are_rejected(self):
        for invalid in ("component-count", "zero-domain", "cubic-samples", "sharp-lookup", "opacity"):
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as temporary:
                source = Path(temporary) / "invalid.pdf"
                function = exponential((.1, .2, .4), (.9, .6, .2))
                if invalid == "component-count":
                    function = exponential((0,), (1,))
                elif invalid in ("sharp-lookup", "cubic-samples"):
                    function = sampled(8, [(0, 0, 0), (0, 0, 0), (255, 255, 255)],
                                       Domain=array([-1, 1]), Order=NumberObject(3 if
                                                                              invalid == "cubic-samples" else 1))
                    if invalid == "sharp-lookup":
                        # Constant children with a discontinuous stitching bound.
                        function = dictionary(
                            FunctionType=NumberObject(3), Domain=array([-1, 1]),
                            Functions=ArrayObject([exponential((0, 0, 0), (0, 0, 0)),
                                                   exponential((1, 1, 1), (1, 1, 1))]),
                            Bounds=array([0]), Encode=array([0, 1, 0, 1]))
                specimen(source, [(4, function)])
                shading = PdfReader(source).pages[0]["/Resources"]["/Shading"]["/Sh"]
                if invalid == "zero-domain":
                    shading[NameObject("/Decode")] = array([0, 4095, 0, 4095, 0, 0])
                with fitz.open(source) as document:
                    with self.assertRaises(ValueError):
                        editable_mesh(shading, document[0].transformation_matrix, [], 0,
                                      .5 if invalid == "opacity" else 1, native_reference(document[0]))


if __name__ == "__main__":
    unittest.main()
