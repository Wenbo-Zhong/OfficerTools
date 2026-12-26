import io
import tempfile
import unittest
from pathlib import Path

import fitz
from PIL import Image, ImageDraw

from officertools.engine.common import Job, find_tool
from officertools.engine.dispatch import run


class ScanRepairTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.original = Image.new("RGB", (201, 149), "white")
        draw = ImageDraw.Draw(self.original)
        draw.rectangle((60, 52, 70, 59), fill="red")
        draw.rectangle((12, 14, 25, 80), fill=(38, 54, 107))
        image = io.BytesIO()
        self.original.save(image, "PNG")
        self.path = self.folder / "扫描样本.pdf"
        with fitz.open() as doc:
            xref = 0
            for i in range(3):
                page = doc.new_page(width=201, height=149)
                xref = page.insert_image(page.rect, stream=image.getvalue() if not xref else None,
                                         xref=xref)
                page.insert_text((20, 125), f"Retain text {i}")
                if i == 2:
                    page.set_rotation(90)
            doc.save(self.path)
        self.opts = {"file": str(self.path), "ranges": "1", "match": "scan-repair",
                     "repair-rect": "56,48,19,16"}

    def export(self):
        return run(Job("pdf-remove-watermark", self.opts, self.folder / "output"))

    @unittest.skipUnless(find_tool(["ffmpeg"]), "FFmpeg unavailable")
    def test_repair_by_rect_or_mask_keeps_shared_unselected_pages_and_outside_pixels(self):
        before = self.path.read_bytes()
        preview = self.export()
        self.assertEqual([p.suffix for p in preview.files], [".png"])
        self.assertFalse(list((self.folder / "output").glob("*.pdf")))
        with Image.open(preview.files[0]) as compare:
            self.assertEqual(compare.getpixel((65, 56)), (255, 0, 0))
            fixed = compare.getpixel((65 + compare.width // 2, 56))
            self.assertGreater(min(fixed), 230)
        mask = Image.new("L", self.original.size)
        mask.paste(255, (56, 48, 75, 64))
        path = self.folder / "mask.png"
        mask.save(path)
        self.opts.pop("repair-rect")
        self.opts.update({"repair-mask": str(path), "preview": "0"})
        result = self.export()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertIn("不能还原", result.message)
        with fitz.open(result.files[0]) as out, fitz.open(self.path) as src:
            self.assertEqual(len(out), 3)
            for i in (1, 2):
                self.assertEqual(out[i].get_pixmap().samples, src[i].get_pixmap().samples)
            self.assertEqual(out[0].get_text(), src[0].get_text())
            self.assertIn("Retain text", out[0].get_text())
            pix = fitz.Pixmap(out, out[0].get_images()[0][0])
            restored = Image.frombytes("RGB", self.original.size, pix.samples)
            self.assertEqual(restored.getpixel((65, 56)), fixed)
            restored.paste(self.original, mask=mask)
            self.assertEqual(restored.tobytes(), self.original.tobytes())

    def test_bad_masks_and_rotated_scan_do_not_publish_pdf(self):
        self.opts["preview"] = "0"
        for rect in ("0,0,10,10", "50,50,999,1", "", "1,1,0,1", "3,3,128,128"):
            self.opts["repair-rect"] = rect
            with self.assertRaises(ValueError):
                self.export()
        self.opts.update({"ranges": "3", "repair-rect": "56,48,19,16"})
        with self.assertRaisesRegex(ValueError, "第 3 页"):
            self.export()
        self.assertFalse(list((self.folder / "output").iterdir()))
