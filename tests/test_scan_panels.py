"""Separate sheets in a single scan can lean in different directions."""
import io
from pathlib import Path
import tempfile
import unittest

import fitz
import numpy as np
from PIL import Image, ImageDraw

from officertools.engine.common import Cancelled, Job
from officertools.engine.dispatch import run
from officertools.engine.pdf.analysis import otsu
from officertools.engine.pdf.scan import scan_preview
from officertools.engine.scan_geometry import _separate_panels, mixed_projection
from test_scan_mixed_projection import ruled


def spread(first=4, second=-4, stacked=False):
    image = Image.new("L", (650, 1850) if stacked else (1370, 890), 255)
    image.paste(ruled(first))
    image.paste(ruled(second), (0, 960) if stacked else (700, 0))
    return image


class PanelTests(unittest.TestCase):
    def test_divider_or_dust_in_a_gutter_does_not_cancel_the_review(self):
        for other in (-4, 4):
            image = spread(4, other)
            for mark in ((663, 807, 666, 810), (663, 91, 666, 790)):
                ImageDraw.Draw(image).rectangle(mark, fill=0)
                angle, detail = mixed_projection(image, 10, otsu)
                self.assertEqual(angle, 0 if other == -4 else 4)
                self.assertEqual("角度冲突" in detail, other == -4)

    def test_same_axis_conflicts_and_offset_baselines(self):
        for vertical in (False, True):
            for stacked in (False, True):
                for a, b in ((4, -4), (4.7, -3.2), (0, -3.2), (4, 4), (-3.2, -3.2)):
                    with self.subTest(vertical=vertical, stacked=stacked, first=a, second=b):
                        image = spread(a, b, stacked)
                        if vertical:
                            image = image.transpose(Image.Transpose.ROTATE_90)
                        angle, detail = mixed_projection(image, 10, otsu)
                        self.assertEqual(angle, a if a == b else 0)
                        self.assertEqual("角度冲突" in detail, a != b)

    def test_ignore_noise_margins_small_side_notes_and_repeated_line_spacing(self):
        mask = np.zeros((400, 600), dtype=bool)
        mask[70:340:30, 60:350] = True
        self.assertEqual(_separate_panels(mask, (1200, 800)), [])
        mask[154:160, 510:530] = True
        self.assertEqual(_separate_panels(mask, (1200, 800)), [])
        mask[70:340:30, 410:570] = True
        panels = _separate_panels(mask, (1200, 800))
        self.assertEqual(panels, [(0, 0, 760, 800), (760, 0, 1200, 800)])

    def test_three_columns_and_cancellation_during_local_review(self):
        page = Image.new("L", (2100, 920), 255)
        for i, angle in enumerate((4, 4, -4)):
            page.paste(ruled(angle), (710*i, 0))
        angle, detail = mixed_projection(page, 10, otsu)
        self.assertEqual(angle, 0)
        self.assertIn("角度冲突", detail)
        calls = []

        def threshold(sample):
            calls.append(sample.size)
            return otsu(sample)

        def cancel():
            if len(calls) >= 2:
                raise Cancelled("cancel during local search")

        with self.assertRaises(Cancelled):
            mixed_projection(spread(), 10, threshold, cancel)

    def test_preview_preserves_a_conflict_and_manual_override_wins(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root/"双栏.tiff"
            page = spread()
            page.save(source, save_all=True, append_images=[page])
            options = {"file": str(source), "deskew-method": "mixed-projection", "page-skew": "2:2"}
            original, preview, detail = scan_preview(Job("pdf-deskew", options, root/"preview"), 1)
            self.assertIn("分区角度冲突", detail)
            self.assertEqual(original.tobytes(), preview.tobytes())
            result = run(Job("pdf-deskew", options, root/"out"))
            self.assertIn("逐页指定纠偏 2.0", result.message)
            with Image.open(result.files[0]) as output:
                self.assertEqual(output.size, page.size)
                self.assertEqual(output.convert("L").tobytes(), page.tobytes())
                output.seek(1)
                self.assertGreater(output.width, page.width)

    def test_embedded_and_preserved_pdf_keep_text_and_pixels(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            image = spread()
            buf = io.BytesIO()
            image.save(buf, "PNG")
            source = root/"spread.pdf"
            with fitz.open() as doc:
                page = doc.new_page(width=image.width, height=image.height)
                page.insert_image(page.rect, stream=buf.getvalue())
                page.insert_text((32, 48), "Overlay", fontsize=20, render_mode=3)
                doc.save(source)
            for mode in ("images", "preserve"):
                with self.subTest(mode=mode):
                    opts = {"file": str(source), "mode": mode, "dpi": "72",
                            "deskew-method": "mixed-projection"}
                    result = run(Job("pdf-deskew", opts, root/mode))
                    self.assertIn("角度冲突", result.message)
                    with fitz.open(source) as before, fitz.open(result.files[0]) as after:
                        self.assertEqual(after[0].rect, before[0].rect)
                        self.assertIn("Overlay", after[0].get_text())
                        self.assertEqual(after[0].get_pixmap().samples, before[0].get_pixmap().samples)
