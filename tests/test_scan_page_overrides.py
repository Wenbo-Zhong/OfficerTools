"""Synthetic mixed orientation and low-detail pages; no OCR engine required."""
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import fitz
from PIL import Image, ImageDraw

from officertools.engine.common import Job
from officertools.engine.dispatch import run
from officertools.engine.pdf.analysis import estimate_angle, page_angles
from officertools.engine.pdf.scan import scan_preview


class MixedScanTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_page_syntax_is_unambiguous(self):
        self.assertEqual(page_angles("1：-5.1， 3-4:0", 4), {0: -5.1, 2: 0, 3: 0})
        for bad in ("1:NaN", ":3", "1:3.01", "1:91", "1:1,1:2", "1-2:4,2:1", "1:1,"):
            with self.assertRaises(ValueError, msg=bad):
                page_angles(bad, 4)
        with self.assertRaises(ValueError):
            page_angles("1:89", 4, quarter_turns=True)
        with self.assertRaises(RuntimeError):
            page_angles("1-5:90", 4, quarter_turns=True)

    def test_one_batch_and_preview_retain_original_page_numbers(self):
        path = self.root / "混排.tif"
        image = Image.new("RGB", (120, 160), "white")
        ImageDraw.Draw(image).rectangle((5, 0, 31, 10), fill="red")
        image.save(path, save_all=True, append_images=[image.copy() for _ in range(3)])
        original = path.read_bytes()
        opts = {"file": str(path), "ranges": "1-3", "auto-orient": "1",
                "page-rotations": "1:90,2:0,3:270,4:90", "page-skew": "1-4:0"}
        with patch("officertools.engine.pdf.analysis.detect_orientation") as osd, \
                patch("officertools.engine.pdf.scan.estimate_angle") as skew:
            out = run(Job("pdf-deskew", opts, self.root / "out"))
            _, preview, message = scan_preview(Job("pdf-deskew", opts, self.root / "preview"), 3)
            osd.assert_not_called()
            skew.assert_not_called()
        self.assertEqual(path.read_bytes(), original)
        self.assertIn("270°", message)
        with Image.open(out.files[0]) as result:
            self.assertEqual(result.n_frames, 4)
            for n, degrees in enumerate((-90, 0, -270, 0)):
                result.seek(n)
                expected = image.rotate(degrees, expand=True)
                self.assertEqual(result.size, expected.size)
                self.assertEqual(result.convert("RGB").tobytes(), expected.tobytes())
                if n == 2:
                    self.assertEqual(preview.convert("RGB").tobytes(), expected.tobytes())

    def test_controlled_angles_reproduce_both_historical_dimensions(self):
        path = self.root / "angle.tif"
        image = Image.new("L", (1000, 1300), 255)
        image.save(path, save_all=True, append_images=[image])
        result = run(Job("pdf-deskew", {"file": str(path), "midline": "1",
                                         "page-skew": "1:4.9,2:5.1"}, self.root / "out"))
        with Image.open(result.files[0]) as pages:
            self.assertEqual(pages.size, (1107, 1380))
            pages.seek(1)
            self.assertEqual(pages.size, (1111, 1383))

    def test_singular_manual_crop_keeps_full_page_and_previous_output(self):
        path = self.root / "square.tif"
        image = Image.new("L", (200, 200), 255)
        image.save(path)
        options = {"file": str(path), "page-skew": "1:-45", "crop-pages": "1", "interpolation": "nearest"}
        out = self.root / "out"
        out.mkdir(exist_ok=True)
        previous = out / "square_deskew.tiff"
        previous.write_bytes(b"previous export")
        result = run(Job("pdf-deskew", options, out))
        self.assertEqual(previous.read_bytes(), b"previous export")
        self.assertIn("不唯一", result.message)
        with Image.open(result.files[0]) as page:
            self.assertEqual(page.size, image.rotate(-45, expand=True).size)

    def test_vertical_estimate_matches_horizontal_without_transposing_output(self):
        image = Image.new("L", (420, 520), 255)
        draw = ImageDraw.Draw(image)
        for row in range(30, 490, 32):
            draw.line((20, row, 380, row), fill=0, width=3)
        angled = image.rotate(-4, fillcolor=255)
        vertical = angled.transpose(Image.Transpose.ROTATE_270)
        expected = estimate_angle(angled, method="hough")
        self.assertGreater(expected, 3)
        self.assertEqual(estimate_angle(vertical, method="hough-vertical"), expected)
        self.assertEqual(vertical.size, (520, 420))

    def test_object_mode_keeps_text_and_does_not_modify_shared_other_page(self):
        path = self.root / "shared.pdf"
        blob = io.BytesIO()
        Image.new("RGB", (120, 160), "blue").save(blob, "PNG")
        with fitz.open() as doc:
            xref = 0
            for _ in range(2):
                page = doc.new_page()
                xref = page.insert_image(fitz.Rect(60, 60, 180, 220), xref=xref,
                                         stream=blob.getvalue() if not xref else None)
                page.insert_text((50, 40), "Retain text")
            doc.save(path)
        result = run(Job("pdf-deskew", {"file": str(path), "mode": "images", "ranges": "1",
                                         "page-rotations": "1:90", "page-skew": "1:0"}, self.root / "out"))
        with fitz.open(result.files[0]) as doc:
            self.assertEqual(doc[0].get_images()[0][2:4], (160, 120))
            self.assertEqual(doc[1].get_images()[0][2:4], (120, 160))
            for page in doc:
                self.assertIn("Retain text", page.get_text())

    def test_object_quarter_turn_keeps_round_content_and_original_footprint(self):
        source = self.root / "circle.pdf"
        image = Image.new("RGB", (120, 160), "white")
        draw = ImageDraw.Draw(image)
        draw.ellipse((20, 40, 99, 119), fill="black")
        draw.rectangle((4, 4, 19, 19), fill="yellow")
        blob = io.BytesIO()
        image.save(blob, "PNG")
        with fitz.open() as doc:
            xref = 0
            for _ in range(5):
                page = doc.new_page(width=120, height=160)
                page.draw_rect(page.rect, fill=(1, 0, 0), color=None)
                xref = page.insert_image(page.rect, xref=xref, stream=None if xref else blob.getvalue())
            doc.save(source)
        with fitz.open(source) as doc:
            untouched = doc[4].get_pixmap().samples
        result = run(Job("pdf-deskew", {"file": str(source), "mode": "images", "ranges": "1-4",
                                         "page-rotations": "1:90,2:270", "page-skew": "1-2:0,3:90,4:5.1",
                                         "rotation-fill": "#EEEEEE"}, self.root / "out"))
        with fitz.open(result.files[0]) as doc:
            self.assertEqual(doc[4].get_pixmap().samples, untouched)
            for index in range(4):
                page = doc[index]
                self.assertEqual(page.rect, fitz.Rect(0, 0, 120, 160))
                info, = page.get_image_info()
                box = fitz.Rect(info["bbox"])
                self.assertAlmostEqual(box.width / info["width"], box.height / info["height"], places=6)
                if index == 3:
                    continue
                self.assertEqual((info["width"], info["height"]), (160, 120))
                self.assertEqual(box, fitz.Rect(0, 35, 120, 125))
                pix = page.get_pixmap(matrix=fitz.Matrix(4, 4))
                self.assertEqual(pix.pixel(240, 20), (238, 238, 238))
                raster = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                dark = raster.convert("L").point(lambda value: 255 if value < 128 else 0)
                x, y, right, bottom = dark.getbbox()
                self.assertEqual((right - x, bottom - y), (240, 240))
                marker = (444, 176) if not index else (36, 464)
                red, green, blue = pix.pixel(*marker)
                self.assertGreater(min(red, green), 230)
                self.assertLess(blue, 20)

    def test_nested_shared_transparent_images_keep_clear_padding(self):
        source = self.root / "shared-forms.pdf"
        image = Image.new("RGBA", (120, 160), (0, 0, 0, 0))
        ImageDraw.Draw(image).rectangle((40, 60, 79, 99), fill="black")
        blob = io.BytesIO()
        image.save(blob, "PNG")
        with fitz.open() as form, fitz.open() as doc:
            page = form.new_page(width=240, height=160)
            ref = page.insert_image(fitz.Rect(0, 0, 120, 160), stream=blob.getvalue())
            page.insert_image(fitz.Rect(120, 0, 240, 160), xref=ref)
            for _ in range(2):
                page = doc.new_page(width=240, height=160)
                page.draw_rect(page.rect, color=None, fill=(0, .6, 1))
                page.show_pdf_page(page.rect, form, 0)
            doc.save(source)
        with fitz.open(source) as doc:
            untouched = doc[1].get_pixmap().samples
        result = run(Job("pdf-deskew", {"file": str(source), "mode": "images", "ranges": "1",
                                         "page-rotations": "1:90", "page-skew": "1:0"}, self.root / "out"))
        with fitz.open(result.files[0]) as doc:
            self.assertEqual(doc[1].get_pixmap().samples, untouched)
            self.assertEqual([info["bbox"] for info in doc[0].get_image_info()],
                             [(0, 35, 120, 125), (120, 35, 240, 125)])
            pix = doc[0].get_pixmap()
            for x in (60, 180):
                self.assertEqual(pix.pixel(x, 20), (0, 153, 255))
                self.assertEqual(pix.pixel(x, 60), (0, 153, 255))
                self.assertEqual(pix.pixel(x, 80), (0, 0, 0))
