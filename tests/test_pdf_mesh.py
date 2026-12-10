import io
import json
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import fitz
from PIL import Image, ImageChops, ImageStat
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, NameObject, NumberObject

from test_pdf_layers import array, dictionary
from officertools.engine.common import Job
from officertools.engine.dispatch import run
from officertools.engine.pdf_layers import page_objects
from officertools.engine.pdf_mesh import _triangles, editable_mesh
from officertools.engine.pdf_path_geometry import filled


def mesh(kind, records, coordinates=12, components=8, flags=2, gray=False, width=3):
    bits = []
    for record in records:
        if kind == 4:
            bits.append(format(record[0], f"0{flags}b"))
            record = record[1:]
        for value in record[:2]:
            bits.append(format(value, f"0{coordinates}b"))
        for value in record[2:]:
            bits.append(format(value, f"0{components}b"))
    code = "".join(bits)
    code += "0"*((-len(code)) % 8)
    source = DecodedStreamObject()
    source.set_data(bytes(int(code[i:i+8], 2) for i in range(0, len(code), 8)))
    source.update(dictionary(
        ShadingType=NumberObject(kind), ColorSpace=NameObject("/DeviceGray" if gray else "/DeviceRGB"),
        BitsPerCoordinate=NumberObject(coordinates), BitsPerComponent=NumberObject(components),
        Decode=array([0, (1 << coordinates)-1, 0, (1 << coordinates)-1]+[0, 1]*(1 if gray else 3))))
    source.update(dictionary(**({"BitsPerFlag": NumberObject(flags)} if kind == 4
                               else {"VerticesPerRow": NumberObject(width)})))
    return source


class PdfMeshTests(unittest.TestCase):
    def test_pinned_native_decoder_samples_match_float32_coordinates_and_colors(self):
        path = Path(__file__).parent/"fixtures/pdf_mesh_native.json"
        reference = json.loads(path.read_text("utf-8"))
        self.assertEqual(reference["renderer"], "MuPDF 1.24.10")
        for case in reference["cases"]:
            with self.subTest(name=case["name"]):
                source = DecodedStreamObject()
                source.set_data(bytes.fromhex(case["data_hex"]))
                source.update(dictionary(
                    ShadingType=NumberObject(case["kind"]), ColorSpace=NameObject(case["space"]),
                    BitsPerCoordinate=NumberObject(case["coordinates"]),
                    BitsPerComponent=NumberObject(case["components"]), Decode=array(case["decode"])))
                source.update(dictionary(**(
                    {"BitsPerFlag": NumberObject(case["flags"])} if case["kind"] == 4
                    else {"VerticesPerRow": NumberObject(case["width"])})))
                triangles = list(_triangles(source, fitz.Identity))
                self.assertEqual(len(triangles), len(case["triangles"]))
                for actual, expected in zip(triangles, case["triangles"]):
                    for (point, color), (source_point, source_color) in zip(actual, expected):
                        self.assertEqual([struct.pack("f", x) for x in (*point, *color)],
                                         [struct.pack("f", x) for x in (*source_point, *source_color)])

    def test_type4_flags_keep_original_triangle_and_shared_edge_order(self):
        records = [(0, 10, 20, 0, 0, 0), (2, 110, 20, 255, 0, 0), (1, 10, 120, 0, 255, 0),
                   (1, 110, 120, 0, 0, 255), (2, 210, 120, 255, 255, 0),
                   (0, 300, 20, 0, 0, 0), (0, 400, 20, 255, 0, 0), (0, 300, 120, 0, 255, 0)]
        triangles = list(_triangles(mesh(4, records), fitz.Matrix(1, 0, .5, 1, 7, 9)))
        expected = [((10, 20), (110, 20), (10, 120)), ((110, 20), (10, 120), (110, 120)),
                    ((110, 20), (110, 120), (210, 120)), ((300, 20), (400, 20), (300, 120))]
        for triangle, points in zip(triangles, expected):
            for value, (x, y) in zip(triangle, points):
                self.assertAlmostEqual(value[0].x, x+.5*y+7, places=4)
                self.assertAlmostEqual(value[0].y, y+9, places=4)
        self.assertEqual(len(triangles), 4)
        self.assertEqual(triangles[1][0][1], (1, 0, 0))
        self.assertEqual(triangles[2][0][1], (1, 0, 0))

    def test_type5_rows_keep_the_source_quad_diagonal(self):
        records = [(x, y, x, x, x) for y in (10, 100, 200) for x in (10, 100, 200)]
        triangles = list(_triangles(mesh(5, records), fitz.Identity))
        self.assertEqual(len(triangles), 8)
        for triangle, expected in [(triangles[0], [(10, 10), (100, 10), (10, 100)]),
                                   (triangles[1], [(10, 100), (100, 100), (100, 10)]),
                                   (triangles[-1], [(100, 200), (200, 200), (200, 100)])]:
            for value, point in zip(triangle, expected):
                for actual, target in zip(value[0], point):
                    self.assertAlmostEqual(actual, target, places=4)

    def test_invalid_reuse_truncated_records_rows_and_expansion_are_rejected(self):
        records = [(0, 10, 20, 0, 0, 0), (0, 110, 20, 255, 0, 0), (0, 10, 120, 0, 255, 0)]
        for invalid in ("initial-reuse", "flag", "triangle", "row", "color", "bits", "limit"):
            with self.subTest(invalid=invalid):
                selected = list(records)
                if invalid == "initial-reuse":
                    selected[0] = (1, *selected[0][1:])
                elif invalid == "flag":
                    selected.append((3, 110, 120, 0, 0, 255))
                elif invalid in ("triangle", "row"):
                    selected.pop()
                source = mesh(5, [r[1:] for r in selected], width=3) if invalid == "row" else mesh(4, selected)
                if invalid == "color":
                    source[NameObject("/Decode")] = array([0, 4095, 0, 4095]+[0, 2]*3)
                elif invalid == "bits":
                    source[NameObject("/BitsPerCoordinate")] = NumberObject(3)
                if invalid == "limit":
                    with patch("officertools.engine.pdf_mesh.MAX_PIECES", 3):
                        with self.assertRaisesRegex(ValueError, "limit"):
                            editable_mesh(source, fitz.Identity, [], 0, 1)
                else:
                    with self.assertRaises(ValueError):
                        list(_triangles(source, fitz.Identity))

    def test_rank_one_colors_use_one_native_gradient_instead_of_many_flat_shapes(self):
        source = mesh(4, [(0, 20, 20, 0, 20, 80), (0, 280, 20, 255, 220, 180),
                          (0, 100, 200, 85, 87, 113)], components=8)
        # These quantized RGB colors are not exactly collinear.
        self.assertGreater(len(editable_mesh(source, fitz.Identity, [], 0, 1)), 1)
        gray = mesh(4, [(0, 20, 20, 0), (0, 280, 20, 255), (0, 100, 200, 85)], gray=True)
        paths = editable_mesh(gray, fitz.Identity, [], 4, 1)
        self.assertEqual(len(paths), 1)
        self.assertIn("gradient", paths[0])
        self.assertEqual(paths[0]["seqno"], 4)
        self.assertLess(max(paths[0]["gradient"]["stops"][0][1]), 1/255)

    def test_only_disjoint_equal_fields_merge_and_opaque_overlaps_keep_paint_order(self):
        first = [(0, 20, 20, 255, 0, 0), (0, 120, 20, 255, 0, 0), (0, 20, 120, 255, 0, 0)]
        adjacent = [(0, 120, 20, 255, 0, 0), (0, 120, 120, 255, 0, 0),
                    (0, 20, 120, 255, 0, 0)]
        self.assertEqual(len(editable_mesh(mesh(4, first+adjacent), fitz.Identity, [], 0, 1)), 1)
        duplicate = editable_mesh(mesh(4, first+first), fitz.Identity, [], 0, 1)
        self.assertEqual(len(duplicate), 2)
        blue = [(flag, x, y, 0, 0, 255) for flag, x, y, *_ in first]
        overlapping = editable_mesh(mesh(4, first+blue), fitz.Identity, [], 0, 1)
        self.assertEqual([item["fill"] for item in overlapping], [(1, 0, 0), (0, 0, 1)])

    def test_native_mesh_fields_preserve_clip_holes_without_joining_hidden_regions(self):
        source = mesh(5, [(x, y, x) for y in (20, 120, 220) for x in (20, 120, 220)], gray=True)
        outer = [(0, 0), (240000, 0), (240000, 240000), (0, 240000)]
        hole = [(70000, 70000), (70000, 170000), (170000, 170000), (170000, 70000)]
        paths = editable_mesh(source, fitz.Identity, [[outer, hole]], 0, 1)
        polygons = [polygon for item in paths for polygon in filled(item["commands"])]
        import pyclipper
        inside = sum(pyclipper.Area(polygon)/abs(pyclipper.Area(polygon))
                     for polygon in polygons if pyclipper.PointInPolygon((120000, 120000), polygon) == 1)
        self.assertEqual(inside, 0)
        self.assertTrue(any(pyclipper.PointInPolygon((40000, 40000), polygon) == 1 for polygon in polygons))

    def test_real_rgb_mesh_and_lattice_remain_editable_and_roundtrip_through_office(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            original = root/"source.pdf"
            writer = PdfWriter()
            sources = [
                mesh(4, [(0, 30, 240, 255, 0, 0), (0, 270, 240, 0, 255, 0),
                         (0, 30, 80, 0, 0, 255)]),
                mesh(5, [(x, y, value) for y in (80, 160, 240)
                         for x, value in ((30, 0), (150, 128), (270, 255))], gray=True),
            ]
            for source in sources:
                page = writer.add_blank_page(300, 400)
                font = writer._add_object(dictionary(Type=NameObject("/Font"), Subtype=NameObject("/Type1"),
                                                     BaseFont=NameObject("/Helvetica")))
                page[NameObject("/Resources")] = dictionary(
                    Shading=dictionary(Sh=writer._add_object(source)), Font=dictionary(F=font))
                content = DecodedStreamObject()
                content.set_data(b"0 .6 .8 rg 0 0 300 400 re f\n"
                                 b"q 30 80 240 160 re W n /Sh sh Q\n"
                                 b"BT /F 14 Tf 20 375 Td (Editable title) Tj ET\n"
                                 b"0 0 1 rg 20 30 70 30 re f")
                page[NameObject("/Contents")] = writer._add_object(content)
            with original.open("wb") as stream:
                writer.write(stream)
            with fitz.open(original) as document:
                for page in document:
                    blocks, paths, images, report = page_objects(page)
                    self.assertEqual(images, [])
                    self.assertNotEqual(report.get("scope"), "page")
                    self.assertTrue(paths)
                    self.assertIn("Editable title", "".join(
                        span["text"] for block in blocks for line in block.get("lines", []) for span in line["spans"]))
            for tool, opts in (("pdf-to-word", {"word-mode": "positioned"}),
                               ("pdf-to-ppt", {"ppt-mode": "editable"})):
                result = run(Job(tool, {"file": str(original), **opts}, root/tool))
                with zipfile.ZipFile(result.files[0]) as archive:
                    self.assertFalse(any(name.startswith(("word/media/", "ppt/media/")) for name in archive.namelist()))
                    xml = b"\n".join(archive.read(name) for name in archive.namelist()
                                     if name == "word/document.xml"
                                     or name.startswith("ppt/slides/slide") and name.endswith(".xml"))
                    self.assertIn(b"a:custGeom", xml)
                    self.assertIn(b"a:gradFill", xml)
                    self.assertIn(b"Editable title", xml)
                converted = run(Job("office-convert", {"files": str(result.files[0]), "fmt": "pdf"},
                                    root/(tool+"-roundtrip"))).files[0]
                with fitz.open(original) as before, fitz.open(converted) as after:
                    self.assertEqual(len(after), 2)
                    for index in range(2):
                        a, b = before[index].get_pixmap(dpi=144), after[index].get_pixmap(dpi=144)
                        original_pixels = Image.open(io.BytesIO(a.tobytes("png"))).convert("RGB")
                        converted_pixels = Image.open(io.BytesIO(b.tobytes("png"))).convert("RGB")
                        # Dense region checks include triangle interiors and edges.
                        region = (50, 310, 550, 650)
                        difference = ImageChops.difference(original_pixels.crop(region), converted_pixels.crop(region))
                        self.assertLess(max(ImageStat.Stat(difference).mean), 3, (tool, index))
                        for x, y in ((10, 100), (250, 350), (40, 350)):
                            self.assertLessEqual(max(abs(u-v) for u, v in zip(a.pixel(x*2, y*2),
                                                                             b.pixel(x*2, y*2))), 3)


if __name__ == "__main__":
    unittest.main()
