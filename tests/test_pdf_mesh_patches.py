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
from pypdf.generic import DecodedStreamObject, NameObject, NumberObject

from test_pdf_layers import array, dictionary
from test_pdf_mesh_functions import exponential
from officertools.engine.common import Job
from officertools.engine.dispatch import run
from officertools.engine.pdf_layers import page_objects
from officertools.engine.pdf_mesh import _triangles


def patch_mesh(kind, records, coordinates=12, components=8, flags=2,
               space="/DeviceRGB", decode=None, function=None):
    bits = []
    for flag, points, colors in records:
        bits.append(format(flag, f"0{flags}b"))
        bits.extend(format(value, f"0{coordinates}b") for point in points for value in point)
        bits.extend(format(value, f"0{components}b") for color in colors for value in color)
    code = "".join(bits)
    code += "0"*((-len(code)) % 8)
    source = DecodedStreamObject()
    source.set_data(bytes(int(code[i:i+8], 2) for i in range(0, len(code), 8)))
    channels = 1 if function is not None else {"/DeviceRGB": 3, "/DeviceGray": 1, "/DeviceCMYK": 4}[space]
    source.update(dictionary(
        ShadingType=NumberObject(kind), ColorSpace=NameObject(space),
        BitsPerCoordinate=NumberObject(coordinates), BitsPerComponent=NumberObject(components),
        BitsPerFlag=NumberObject(flags),
        Decode=array(decode or [0, (1 << coordinates)-1, 0, (1 << coordinates)-1]+[0, 1]*channels)))
    if function is not None:
        source[NameObject("/Function")] = function
    return source


def specimen(path):
    boundary = [(30, 240), (95, 255), (205, 225), (270, 240),
                (285, 190), (255, 130), (270, 80), (205, 65),
                (95, 95), (30, 80), (15, 130), (45, 190)]
    writer = PdfWriter()
    for kind in (6, 7):
        points = boundary+([(100, 195), (200, 190), (205, 130), (95, 125)] if kind == 7 else [])
        for function in (False, True):
            colors = [(0,), (255,), (255,), (0,)] if function else [
                (26, 51, 102), (230, 153, 51), (230, 153, 51), (26, 51, 102)]
            source = patch_mesh(kind, [(0, points, colors)],
                                function=exponential((.1, .2, .4), (.9, .6, .2))
                                if function else None,
                                decode=[0, 4095, 0, 4095, -1, 1] if function else None)
            page = writer.add_blank_page(300, 400)
            font = writer._add_object(dictionary(Type=NameObject("/Font"), Subtype=NameObject("/Type1"),
                                                 BaseFont=NameObject("/Helvetica")))
            page[NameObject("/Resources")] = dictionary(
                Shading=dictionary(Sh=writer._add_object(source)), Font=dictionary(F=font))
            content = DecodedStreamObject()
            content.set_data(b"0 .6 .8 rg 0 0 300 400 re f\nq 20 70 260 190 re W n /Sh sh Q\n"
                             b"BT /F 14 Tf 20 375 Td (Editable patch title) Tj ET")
            page[NameObject("/Contents")] = writer._add_object(content)
    with path.open("wb") as output:
        writer.write(output)


class PdfMeshPatchTests(unittest.TestCase):
    def test_native_patch_reference_keeps_all_float32_samples_and_order(self):
        reference = json.loads((Path(__file__).parent/"fixtures/pdf_mesh_patch_native.json").read_text())
        self.assertEqual(reference["renderer"], "MuPDF 1.24.10")
        for case in reference["cases"]:
            with self.subTest(kind=case["kind"], space=case["space"], matrix=case["matrix"],
                              coordinates=case["coordinates"], components=case["components"]):
                source = DecodedStreamObject()
                source.set_data(bytes.fromhex(case["data_hex"]))
                source.update(dictionary(
                    ShadingType=NumberObject(case["kind"]), ColorSpace=NameObject(case["space"]),
                    BitsPerCoordinate=NumberObject(case["coordinates"]),
                    BitsPerComponent=NumberObject(case["components"]),
                    BitsPerFlag=NumberObject(case["flags"]), Decode=array(case["decode"])))
                if case["function"]:
                    channels = {"/DeviceRGB": 3, "/DeviceGray": 1, "/DeviceCMYK": 4}[case["space"]]
                    source[NameObject("/Function")] = exponential([0]*channels, [1]*channels,
                                                                 domain=case["decode"][4:])
                triangles = list(_triangles(source, fitz.Matrix(*case["matrix"])))
                self.assertEqual(len(triangles), case["triangles"])
                digest = hashlib.sha256()
                for triangle in triangles:
                    for point, color in triangle:
                        digest.update(b"".join(struct.pack("<f", value) for value in (*point, *color)))
                self.assertEqual(digest.hexdigest(), case["float32_sha256"])

    def test_incomplete_patch_and_invalid_reused_edges_are_rejected(self):
        points = [(i*10, i*5) for i in range(16)]
        for kind in (6, 7):
            for invalid in ("initial-reuse", "flag", "points", "colors", "bits", "padding"):
                with self.subTest(kind=kind, invalid=invalid):
                    flag, selected, colors = 0, points[:12 if kind == 6 else 16], [(0, 0, 0)]*4
                    if invalid == "initial-reuse":
                        flag, selected, colors = 1, selected[4:], colors[2:]
                    elif invalid == "flag":
                        flag = 4
                    elif invalid == "points":
                        selected = selected[:-1]
                    elif invalid == "colors":
                        colors = colors[:-1]
                    source = patch_mesh(kind, [(flag, selected, colors)], flags=4)
                    if invalid == "bits":
                        source[NameObject("/BitsPerFlag")] = NumberObject(3)
                    elif invalid == "padding":
                        source.set_data(source.get_data()+b"\x01")
                    with self.assertRaises(ValueError):
                        list(_triangles(source, fitz.Identity))

    def test_curved_coons_and_tensor_patches_and_functions_roundtrip_as_office_shapes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root/"patches.pdf"
            specimen(source)
            with fitz.open(source) as document:
                for page in document:
                    blocks, paths, images, report = page_objects(page)
                    self.assertEqual(images, [])
                    self.assertNotEqual(report.get("scope"), "page")
                    self.assertTrue(any("gradient" in item for item in paths))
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
                    self.assertIn(b"Editable patch title", xml)
                converted = run(Job("office-convert", {"files": str(result.files[0]), "fmt": "pdf"},
                                    root/(tool+"-roundtrip"))).files[0]
                with fitz.open(source) as before, fitz.open(converted) as after:
                    self.assertEqual(len(after), 4)
                    for index in range(4):
                        a, b = before[index].get_pixmap(dpi=144), after[index].get_pixmap(dpi=144)
                        aa = Image.open(io.BytesIO(a.tobytes("png"))).convert("RGB")
                        bb = Image.open(io.BytesIO(b.tobytes("png"))).convert("RGB")
                        difference = ImageChops.difference(aa.crop((30, 290, 570, 675)),
                                                          bb.crop((30, 290, 570, 675)))
                        self.assertLess(max(ImageStat.Stat(difference).mean), 3, (tool, index))


if __name__ == "__main__":
    unittest.main()
