import math
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

import fitz
from PIL import Image, ImageDraw

from officertools.engine.common import Job
from officertools.engine.dispatch import run
from officertools.engine.pdf_extended import estimate_angle, otsu
from officertools.engine.scan_geometry import centered_box, fixed_round, hough_votes, midline_size


class ScanGeometryTests(unittest.TestCase):
    def test_size_matches_width_major_exhaustive_search(self):
        for width, height in ((10, 15), (25, 25), (50, 30)):
            for angle in (.1, 5, 20, 45, 70, 90):
                with self.subTest(size=(width, height), angle=angle):
                    limit = math.trunc(math.hypot(width, height))
                    s, c = math.sin(math.radians(angle)), math.cos(math.radians(angle))
                    oracle = next(((w, h) for w in range(1, limit+1) for h in range(1, limit+1)
                                   if abs(math.trunc(w*c+h*s)-width) <= 1
                                   and abs(math.trunc(h*c+w*s)-height) <= 1), None)
                    self.assertEqual(midline_size(width, height, angle), oracle)
        self.assertEqual(midline_size(800, 1000, 5), (720, 940))
        self.assertEqual(midline_size(800, 1000, -5), (720, 940))
        self.assertIsNone(midline_size(800, 1000, 45))
        self.assertIsNone(midline_size(800, 1000, .01))
        self.assertEqual(centered_box((801, 1001), (720, 940)), (40, 30, 760, 970))

    def test_size_matches_original_x87_ratio_boundaries(self):
        # Golden results from PdfDeskew.exe SHA ae2d2107...75ed0d, arithmetic
        # 0x55ba97..0x55bbb3 executed with Unicorn 2.1.4 / FPCW 0x1332.
        # These differ from cancelling w/(w/h) into h before truncation.
        # Full acquisition/scope: docs/原版资源核验-2026-12-03.md.
        for width, height, target in (
                (4, 5, (4, 4)), (6, 20, (19, 7)), (7, 9, (8, 8)),
                (7, 17, (16, 8)), (11, 20, (19, 11)), (13, 20, (19, 14)),
                (14, 4, (3, 14)), (20, 12, (11, 20))):
            for angle in (-90, 90):
                with self.subTest(size=(width, height), angle=angle):
                    self.assertEqual(midline_size(width, height, angle), target)

    def test_hough_signed_angles_and_fixed_point_ties(self):
        self.assertEqual(fixed_round(65536), 1)
        self.assertEqual(fixed_round(-65536), -1)
        image = Image.new("L", (420, 520), "white")
        draw = ImageDraw.Draw(image)
        for y in range(60, 470, 25):
            for x in range(40, 370, 24):
                draw.rectangle((x, y, x+15, y+4), fill="black")
        # Original machine code returns 4.4/-4.5 on these thick strokes.
        # Compare exact upstream outputs rather than treating its peak as truth.
        for angle, expected in ((-5, 4.4), (5, -4.5)):
            result = hough_votes(image.rotate(angle, fillcolor="white"), 8, otsu)
            self.assertEqual(result, expected)
        self.assertEqual(estimate_angle(Image.new("L", image.size, "white"), method="hough"), 0)

    def test_hough_matches_original_machine_code_golden_angles(self):
        # SHA ae2d2107...75ed0d, 0x552350..0x552786 / FPCW 0x1332.
        # Real original voting, trig-table creation and peak scan were executed.
        # Memory allocation and bitmap getters alone are replaced by the oracle.
        image = Image.new("L", (30, 35), 255)
        for x in range(2, 25):
            for y in (8+x//10, 20+x//10):
                image.putpixel((x, y), 0)
        self.assertEqual(hough_votes(image, 10, otsu), 4.8)
        rng = random.Random(20261205)
        expected = (-7.1, -7.1, 5.8, -6.1, -2.8, -10., -10., 7.2,
                    -6.1, -10., 4.8, 2.7, -5.3, -7.1, -2.8, -4.,
                    -9.5, -10., -7.1, -2.8, 3.2, -4.7, 2.9, -10.)
        for trial, angle in enumerate(expected):
            width, height = rng.randrange(12, 61), rng.randrange(12, 81)
            image = Image.new("L", (width, height), 255)
            slope = rng.choice((-.17, -.09, 0, .07, .15))
            for x in range(width//5, width*4//5):
                for base in (height//3, height*2//3):
                    y = int(base+x*slope)
                    if 0 <= y < height:
                        image.putpixel((x, y), 0)
            for _ in range(trial % 5):
                image.putpixel((rng.randrange(width), rng.randrange(height)), 0)
            with self.subTest(trial=trial, size=image.size):
                self.assertEqual(hough_votes(image, 10, otsu), angle)

    def test_crop_pages_raster_dimensions_and_no_solution_fallback(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            image = Image.new("RGB", (800, 1000), "white")
            ImageDraw.Draw(image).rectangle((100, 150, 700, 850), fill="black")
            source = root/"input.tiff"
            image.save(source)
            for angle, size in ((5, (720, 940)), (45, image.rotate(45, expand=True).size)):
                with patch("officertools.engine.pdf_extended.estimate_angle", return_value=angle):
                    result = run(Job("pdf-deskew", {"file": str(source), "crop-pages": "1"}, root/"out"))
                with Image.open(result.files[0]) as output:
                    self.assertEqual(output.size, size)
                if angle == 45:
                    self.assertIn("无解", result.message)

    def test_white_crop_preserves_text_vectors_and_links(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root/"text.pdf"
            with fitz.open() as doc:
                page = doc.new_page(width=500, height=700)
                page.insert_text((120, 200), "KEEP TEXT", fontsize=20)
                page.draw_rect(fitz.Rect(120, 250, 220, 310), color=(1, 0, 0))
                page.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(120, 185, 230, 205),
                                  "uri": "https://example.org"})
                doc.save(source)
            with patch("officertools.engine.pdf_extended.estimate_angle", return_value=5):
                result = run(Job("pdf-deskew", {"file": str(source), "trim": "1", "crop-pages": "1",
                                               "margin": "10", "dpi": "144"}, root/"out"))
            with fitz.open(result.files[0]) as doc:
                page = doc[0]
                self.assertIn("KEEP TEXT", page.get_text())
                self.assertTrue(page.get_drawings())
                self.assertEqual(page.get_links()[0]["uri"], "https://example.org")
                self.assertTrue(page.rect.contains(page.get_links()[0]["from"]))
                self.assertLess(page.rect.width, 200)
                self.assertLess(page.rect.height, 220)
                self.assertFalse(page.get_images())

    def test_midline_uses_right_half_angle_and_rotates_the_complete_image(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            image = Image.new("RGB", (400, 500), "white")
            draw = ImageDraw.Draw(image)
            # Left and right halves disagree; the right half is the native
            # midline sampling region. Full-image estimation follows the left.
            for y in range(60, 450, 20):
                draw.line((15, y, 185, y-21), fill="black", width=3)
                draw.line((230, y, 380, y+10), fill="black", width=1)
            source = root/"conflicting-halves.tiff"
            image.save(source)
            result = run(Job("pdf-deskew", {"file": str(source), "midline": "1"}, root/"out"))
            with Image.open(result.files[0]) as output:
                self.assertGreater(output.width, image.width)
                self.assertGreater(output.height, image.height)
            self.assertIn("校正角度 3.", result.message)
            self.assertNotIn("裁剪目标", result.message)
            self.assertLess(estimate_angle(image, method="hough"), 0)


if __name__ == "__main__":
    unittest.main()
