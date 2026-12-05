import io
from pathlib import Path
import tempfile
import unittest

import fitz
from PIL import Image, ImageDraw

from officertools.engine.common import Job
from officertools.engine.dispatch import run
from officertools.engine.image_match import similarity


class WatermarkMatchingTests(unittest.TestCase):
    def test_recompressed_template_matches_without_removing_other_image(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            sample = Image.new("RGB", (120, 60), "white")
            draw = ImageDraw.Draw(sample)
            draw.ellipse((10, 5, 100, 55), outline="red", width=6)
            draw.text((25, 20), "STAMP", fill="black")
            sample.save(root/"sample.png")
            jpeg = io.BytesIO()
            sample.save(jpeg, "JPEG", quality=65)
            with Image.open(io.BytesIO(jpeg.getvalue())) as decoded:
                self.assertGreater(similarity(sample, decoded), 95)
            other = Image.new("RGB", (120, 60), "blue")
            self.assertLess(similarity(sample, other), 80)
            blue = io.BytesIO()
            other.save(blue, "PNG")
            source = root/"input.pdf"
            with fitz.open() as doc:
                page = doc.new_page(width=300, height=300)
                page.insert_text((10, 25), "Retain document")
                page.insert_image(fitz.Rect(30, 50, 150, 110), stream=jpeg.getvalue())
                page.insert_image(fitz.Rect(30, 150, 150, 210), stream=blue.getvalue())
                doc.save(source)
            options = {"file": str(source), "sample": str(root/"sample.png"), "preview": "1"}
            exact = run(Job("pdf-remove-watermark", options, root/"exact"))
            self.assertIn("找到 0", exact.message)
            options.update(match="similar", similarity="95", preview="0")
            result = run(Job("pdf-remove-watermark", options, root/"similar"))
            with fitz.open(result.files[0]) as doc:
                page = doc[0]
                self.assertIn("Retain document", page.get_text())
                self.assertEqual(page.get_pixmap().pixel(50, 70), (255, 255, 255))
                self.assertEqual(page.get_pixmap().pixel(50, 170), (0, 0, 255))
            self.assertIn("匹配分数", result.files[1].read_text())


if __name__ == "__main__":
    unittest.main()
