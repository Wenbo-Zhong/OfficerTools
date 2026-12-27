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

    def test_color_miss_never_falls_back_to_filling_the_whole_rectangle(self):
        self.opts.update({"repair-color": "blue", "preview": "0"})
        result = self.export()
        self.assertEqual(result.files, [])
        self.assertIn("没有匹配颜色", result.message)
        self.assertFalse(list((self.folder / "output").iterdir()))
        self.opts["repair-color"] = "typo"
        with self.assertRaisesRegex(ValueError, "red"):
            self.export()

    def test_blue_selection_intersects_explicit_mask_and_excludes_dark_and_gray_edges(self):
        from officertools.engine.pdf.scan_repair import _mask
        mask = Image.new("L", self.original.size)
        mask.paste(255, (15, 10, 200, 145))
        mask.save(self.folder/"mask.png")
        self.original.paste((25, 28, 65), (30, 29, 39, 40))
        self.original.paste((87, 83, 111), (42, 51, 53, 61))
        job = Job("pdf-remove-watermark", {"repair-mask": str(self.folder/"mask.png"),
                                           "repair-color": "blue"}, self.folder)
        actual = _mask(job, self.original)
        self.assertEqual(actual.getbbox(), (15, 14, 26, 81))
        self.assertEqual(actual.histogram()[255], 11*67)
        self.assertIsNone(_mask(job, self.original.convert("L")))

    @unittest.skipUnless(find_tool(["ffmpeg"]), "FFmpeg unavailable")
    def test_red_ink_preview_and_output_leave_other_ink_exact_even_inside_region(self):
        source = self.folder/"mixed.pdf"
        image = self.original.copy()
        image.paste((12, 12, 12), (40, 14, 47, 80))
        second = image.copy()
        second.paste("white", (60, 52, 71, 60))
        with fitz.open() as doc:
            for pic in (image, second):
                data = io.BytesIO()
                pic.save(data, "PNG")
                page = doc.new_page(width=pic.width, height=pic.height)
                page.insert_image(page.rect, stream=data.getvalue())
            doc.save(source)
        self.opts.update({"file": str(source), "repair-color": "red",
                          "repair-rect": "1,1,199,147", "ranges": "1-2"})
        result = self.export()
        self.assertIn("跳过第 2 页", result.message)
        self.assertEqual(len(result.files), 2)
        with Image.open(result.files[1]) as mask:
            self.assertEqual(mask.size, image.size)
            self.assertEqual(mask.getbbox(), (60, 52, 71, 60))
            self.assertEqual(mask.histogram()[255], 88)
        self.opts["preview"] = "0"
        pdf, = self.export().files
        with fitz.open(pdf) as doc:
            self.assertEqual(doc[1].get_pixmap().samples, second.tobytes())
            changed = doc[0].get_pixmap()
            restored = Image.frombytes("RGB", image.size, changed.samples)
            self.assertGreater(min(restored.getpixel((65, 56))), 230)
            restored.paste("red", (60, 52, 71, 60))
            self.assertEqual(restored.tobytes(), image.tobytes())
