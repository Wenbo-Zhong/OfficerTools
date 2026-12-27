"""Orthogonal scan profiles on synthetic pages with known angles."""
import io
from pathlib import Path
import tempfile
import unittest

import fitz
import numpy as np
from PIL import Image, ImageDraw

from officertools.engine.common import Job, Cancelled
from officertools.engine.dispatch import run
from officertools.engine.pdf.analysis import estimate_angle
from officertools.engine.pdf.scan import scan_preview


def ruled(angle):
    page = Image.new("L", (640, 880), 255)
    draw = ImageDraw.Draw(page)
    for n in range(12):
        y = 84+56*n
        draw.line((40, y, 580, y), fill=0, width=4)
    return page.rotate(-angle, fillcolor=255, resample=Image.Resampling.BICUBIC)


def mixed(second):
    page = Image.new("L", (1640, 890), 255)
    page.paste(ruled(4), (0, 0))
    page.paste(ruled(second).transpose(Image.Transpose.ROTATE_90), (710, 0))
    return page


class MixedProjectionTests(unittest.TestCase):
    def test_angle_sign_transposed_pages_and_shared_rotation(self):
        for angle in (4.7, -3.2, 0):
            page = ruled(angle)
            for test in (page, page.transpose(Image.Transpose.ROTATE_90)):
                with self.subTest(angle=angle, size=test.size):
                    self.assertEqual(estimate_angle(test, method="mixed-projection"), angle)
        self.assertEqual(estimate_angle(mixed(4), method="mixed-projection"), 4)

    def test_blank_noise_conflicts_limits_and_cancel(self):
        noise = np.random.default_rng(0).random((880, 640))
        for page in (Image.new("L", (55, 200), 255), Image.fromarray(np.uint8(noise < .93)*255),
                     mixed(-3)):
            self.assertEqual(estimate_angle(page, method="mixed-projection"), 0)
        for limit in (float("nan"), .1, 91):
            with self.assertRaises(ValueError):
                estimate_angle(ruled(4), maximum=limit, method="mixed-projection")
        calls = []
        def cancel():
            calls.append(True)
            if len(calls) == 5:
                raise Cancelled("cancel")
        with self.assertRaises(Cancelled):
            estimate_angle(ruled(-4), method="mixed-projection", check=cancel)

    def test_batch_reports_conflict_keeps_original_pixels_and_allows_override(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root/"mixed.tif"
            page = mixed(-3)
            page.save(source, save_all=True, append_images=[page])
            opts = {"file": str(source), "deskew-method": "mixed-projection", "page-skew": "2:4"}
            result = run(Job("pdf-deskew", opts, root/"out"))
            self.assertIn("角度冲突", result.message)
            self.assertIn("逐页指定纠偏 4.0", result.message)
            with Image.open(result.files[0]) as after:
                self.assertEqual(after.size, page.size)
                self.assertEqual(after.convert("L").tobytes(), page.tobytes())
                after.seek(1)
                self.assertGreater(after.width, page.width)
            prior, preview, detail = scan_preview(Job("pdf-deskew", opts, root/"preview"), 1)
            self.assertEqual(preview.tobytes(), prior.tobytes())
            self.assertIn("角度冲突", detail)

    def test_near_degenerate_search_keeps_the_rotation_in_both_orientations(self):
        from officertools.engine.scan_geometry import midline_size, scan_crop_target
        for width in (494, 495):
            for size in ((width, 700), (700, width)):
                with self.subTest(size=size):
                    candidate = midline_size(*size, -35)
                    self.assertLess(min(candidate) * 20, width)
                    target, warning = scan_crop_target(size, -35, lambda: None, manual=True)
                    self.assertIsNone(target)
                    self.assertIn("过窄", warning)
        # Width-first solutions need not be symmetric. 19/500 is below
        # the cutoff, 28/500 is above it.
        self.assertEqual(midline_size(500, 700, 35), (19, 843))
        self.assertIsNone(scan_crop_target((500, 700), 35, lambda: None)[0])
        self.assertEqual(scan_crop_target((700, 500), 35, lambda: None), ((834, 28), None))
        self.assertEqual(scan_crop_target((600, 700), 35, lambda: None), ((258, 676), None))

    def test_degenerate_original_size_search_cannot_cut_a_page_to_one_pixel(self):
        from officertools.engine.scan_geometry import midline_size
        page = Image.new("L", (490, 700), 255)
        for n in range(12):
            y = int((.25+n/28)*700)
            ImageDraw.Draw(page).line((78, y, 412, y), fill=0, width=3)
        tilted = page.rotate(-35, fillcolor=255, resample=Image.Resampling.BICUBIC)
        self.assertEqual(midline_size(490, 700, 35), (1, 853))
        self.assertEqual(estimate_angle(tilted, 45, method="mixed-projection"), 35)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            opts = {"deskew-method": "mixed-projection", "max-angle": "45", "crop-pages": "1"}
            tilted.save(root/"page.tif")
            result = run(Job("pdf-deskew", dict(opts, file=str(root/"page.tif")), root))
            self.assertIn("过窄", result.message)
            with Image.open(result.files[0]) as restored:
                self.assertGreaterEqual(min(restored.size), 490)
            data = io.BytesIO()
            tilted.save(data, "PNG")
            with fitz.open() as src:
                sheet = src.new_page(width=490, height=700)
                sheet.insert_image(sheet.rect, stream=data.getvalue())
                src.save(root/"page.pdf")
            result = run(Job("pdf-deskew", dict(opts, file=str(root/"page.pdf"), mode="images"), root))
            self.assertIn("过窄", result.message)
            with fitz.open(result.files[0]) as restored:
                self.assertGreaterEqual(min(restored[0].get_images()[0][2:4]), 490)
