import io
from pathlib import Path
import tempfile
import unittest
import zlib

import fitz
from PIL import Image, ImageDraw

from officertools.engine.common import Job
from officertools.engine.dispatch import run
from officertools.engine.image_match import similarity
from pypdf import PdfWriter
from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject,
                          EncodedStreamObject, NameObject, NumberObject)


def stream_fixture(path, sample_only=False, *, masks=False, repeat_form=False):
    """Equal pixels in distinct streams, repeated matrices and a nested Form."""
    writer = PdfWriter()
    pixels = bytes((255, 0, 0)) * (24 * 12)
    streams = {}
    for name, data, level in (("A", pixels, 1), ("B", pixels, 1), ("C", pixels, 9),
                              ("D", bytes((0, 0, 255)) * (24 * 12), 1)):
        image = EncodedStreamObject()
        image._data = zlib.compress(data, level)
        image.update({NameObject("/Type"): NameObject("/XObject"),
                      NameObject("/Subtype"): NameObject("/Image"),
                      NameObject("/Width"): NumberObject(24), NameObject("/Height"): NumberObject(12),
                      NameObject("/ColorSpace"): NameObject("/DeviceRGB"),
                      NameObject("/BitsPerComponent"): NumberObject(8),
                      NameObject("/Filter"): NameObject("/FlateDecode")})
        if masks and name in ("A", "B"):
            mask = DecodedStreamObject()
            mask.set_data(bytes([128 if name == "A" else 64]) * (24 * 12))
            mask.update({NameObject("/Type"): NameObject("/XObject"),
                         NameObject("/Subtype"): NameObject("/Image"),
                         NameObject("/Width"): NumberObject(24), NameObject("/Height"): NumberObject(12),
                         NameObject("/ColorSpace"): NameObject("/DeviceGray"),
                         NameObject("/BitsPerComponent"): NumberObject(8)})
            image[NameObject("/SMask")] = writer._add_object(mask)
        streams[NameObject("/" + name)] = writer._add_object(image)
    form = DecodedStreamObject()
    form.set_data(b"q 20 0 0 20 0 0 cm /A Do Q")
    form.update({NameObject("/Type"): NameObject("/XObject"),
                 NameObject("/Subtype"): NameObject("/Form"),
                 NameObject("/BBox"): ArrayObject([NumberObject(n) for n in (0, 0, 20, 20)]),
                 NameObject("/Resources"): DictionaryObject({
                     NameObject("/XObject"): DictionaryObject({NameObject("/A"): streams[NameObject("/A")]})})})
    streams[NameObject("/F")] = writer._add_object(form)
    for n in range(1 if sample_only else 2):
        page = writer.add_blank_page(width=120, height=120)
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/XObject"): DictionaryObject(streams if not sample_only else {
                NameObject("/A"): streams[NameObject("/A")]})})
        content = DecodedStreamObject()
        data = b"q 20 0 0 20 10 80 cm /A Do Q"
        if not sample_only and n == 0:
            data += (b" q 20 0 0 20 50 80 cm /B Do Q"
                     b" q 20 0 0 20 10 40 cm /C Do Q"
                     b" q 20 0 0 20 50 40 cm /D Do Q"
                     b" q 1 0 0 1 90 80 cm /F Do Q")
            if repeat_form:
                data += b" q 1 0 0 1 90 40 cm /F Do Q"
        content.set_data(data)
        page[NameObject("/Contents")] = writer._add_object(content)
    with path.open("wb") as out:
        writer.write(out)


class WatermarkMatchingTests(unittest.TestCase):
    def test_pdf_pixels_match_reencoded_streams_masks_and_nested_drawings(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "透明水印.pdf"
            stream_fixture(source, masks=True, repeat_form=True)
            before = source.read_bytes()
            opts = {"file": str(source), "sample-pdf": str(source), "sample-index": "2:1",
                    "ranges": "1", "match": "pdf-exact"}
            preview = run(Job("pdf-remove-watermark", opts, root))
            self.assertIn("找到 5", preview.message)
            self.assertIn("匹配样本 2:1", preview.message)
            self.assertFalse(list(root.glob("*_no_watermark.pdf")))
            masked = run(Job("pdf-remove-watermark", dict(opts, **{"match-mask": "1"}), root))
            self.assertIn("找到 3", masked.message)
            opts.update({"match-mask": "1", "sample-index": "2:1,1:3", "preview": "0"})
            result = run(Job("pdf-remove-watermark", opts, root))
            self.assertIn("已移除 4", result.message)
            with fitz.open(source) as original, fitz.open(result.files[0]) as out:
                self.assertEqual(original[1].get_pixmap().samples, out[1].get_pixmap().samples)
                self.assertEqual(original[0].get_pixmap().pixel(55, 25), out[0].get_pixmap().pixel(55, 25))
                self.assertEqual(out[0].get_pixmap().pixel(15, 65), (255, 255, 255))
            self.assertEqual(source.read_bytes(), before)

    def test_multiple_sample_pages_and_repeated_form_placements(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "样本.pdf"
            stream_fixture(path, repeat_form=True)
            opts = {"file": str(path), "match": "stream-md5", "sample-pdf": str(path),
                    "sample-index": "2:1，4,4", "ranges": "1"}
            preview = run(Job("pdf-remove-watermark", opts, root))
            self.assertIn("找到 5", preview.message)
            self.assertIn("共 2 个样本", preview.message)
            result = run(Job("pdf-remove-watermark", dict(opts, preview="0"), root))
            self.assertNotEqual(preview.files[0], result.files[1])
            self.assertIn("已移除 5", result.message)
            with fitz.open(result.files[0]) as doc:
                pix = doc[0].get_pixmap()
                for x, y in [(15, 25), (55, 25), (95, 25), (95, 65), (55, 65)]:
                    self.assertEqual(pix.pixel(x, y), (255, 255, 255))
                self.assertEqual(pix.pixel(15, 65), (255, 0, 0))
                self.assertEqual(doc[1].get_pixmap().pixel(15, 25), (255, 0, 0))
            for bad in ("1,", "1:0", "1:1:1", "3:1", "1,2:5"):
                with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "样本"):
                    run(Job("pdf-remove-watermark", dict(opts, **{"sample-index": bad}), root))

    def test_identical_rgb_streams_with_distinct_soft_masks(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "masks.pdf"
            stream_fixture(source, masks=True)
            opts = {"file": str(source), "match": "stream-md5", "sample-pdf": str(source),
                    "ranges": "1"}
            self.assertIn("找到 3", run(Job("pdf-remove-watermark", opts, root)).message)
            opts["match-mask"] = "1"
            self.assertIn("找到 2", run(Job("pdf-remove-watermark", opts, root)).message)
            sample = root / "alpha.png"
            Image.new("RGBA", (24, 12), (255, 0, 0, 128)).save(sample)
            result = run(Job("pdf-remove-watermark", dict(opts, match="exact", sample=str(sample), preview="0"), root))
            self.assertIn("已移除 2", result.message)
            with fitz.open(result.files[0]) as doc, fitz.open(source) as original:
                self.assertEqual(doc[0].get_pixmap().pixel(15, 25), (255, 255, 255))
                self.assertEqual(doc[0].get_pixmap().pixel(55, 25), original[0].get_pixmap().pixel(55, 25))

    def test_raw_md5_ignores_object_and_matrix_but_not_recompression(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source, sample = root / "input.pdf", root / "sample.pdf"
            stream_fixture(source)
            stream_fixture(sample, sample_only=True)
            before = source.read_bytes()
            options = {"file": str(source), "sample-pdf": str(sample), "match": "stream-md5",
                       "ranges": "1", "preview": "1", "similarity": "unused"}
            preview = run(Job("pdf-remove-watermark", options, root / "preview"))
            self.assertIn("找到 3", preview.message)
            self.assertEqual(source.read_bytes(), before)
            report = preview.files[0].read_text(encoding="utf-8")
            self.assertIn("MD5", report)
            self.assertIn("未匹配", report)
            self.assertIn("矩阵", report)
            options["preview"] = "0"
            removed = run(Job("pdf-remove-watermark", options, root / "removed"))
            self.assertIn("已移除 3", removed.message)
            with fitz.open(removed.files[0]) as doc:
                pix = doc[0].get_pixmap()
                for point in ((15, 25), (55, 25), (95, 25)):
                    self.assertEqual(pix.pixel(*point), (255, 255, 255))
                self.assertEqual(pix.pixel(15, 65), (255, 0, 0))  # same pixels, new stream
                self.assertEqual(pix.pixel(55, 65), (0, 0, 255))
                self.assertEqual(doc[1].get_pixmap().pixel(15, 25), (255, 0, 0))
            self.assertEqual(source.read_bytes(), before)
            # Decoded-pixel exact matching also finds the recompressed C image.
            Image.new("RGB", (24, 12), "red").save(root / "sample.png")
            exact = run(Job("pdf-remove-watermark", {
                "file": str(source), "sample": str(root / "sample.png"),
                "ranges": "1", "preview": "1"}, root / "exact"))
            self.assertIn("找到 4", exact.message)

    def test_stream_sample_validation_and_password(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            sample = root / "sample.pdf"
            stream_fixture(sample, sample_only=True)
            options = {"file": str(sample), "sample-pdf": str(sample), "match": "stream-md5"}
            for key, value in (("sample-page", "0"), ("sample-page", "nan"),
                               ("sample-page", "2"), ("sample-index", "0"),
                               ("sample-index", "2"), ("sample-index", "1.5")):
                with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, "样本"):
                    run(Job("pdf-remove-watermark", {**options, key: value}, root / "bad"))
            writer = PdfWriter(str(sample))
            writer.encrypt("secret")
            encrypted = root / "encrypted.pdf"
            with encrypted.open("wb") as out:
                writer.write(out)
            options["sample-pdf"] = str(encrypted)
            with self.assertRaisesRegex(RuntimeError, "密码"):
                run(Job("pdf-remove-watermark", options, root / "password"))
            options["sample-password"] = "secret"
            result = run(Job("pdf-remove-watermark", options, root / "success"))
            self.assertIn("找到 1", result.message)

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
            self.assertIn("匹配分数", result.files[1].read_text(encoding="utf-8"))
            reference = root / "reference.pdf"
            with fitz.open() as doc:
                doc.new_page().insert_image(fitz.Rect(10, 10, 130, 70), filename=str(root / "sample.png"))
                doc.save(reference)
            selected = {"file": str(source), "sample-pdf": str(reference), "sample-index": "1",
                        "match": "pdf-exact", "similarity": "95"}
            self.assertIn("找到 0", run(Job("pdf-remove-watermark", selected, root)).message)
            selected.update(match="pdf-similar")
            self.assertIn("找到 1", run(Job("pdf-remove-watermark", selected, root)).message)
            selected.update(preview="0")
            chosen = run(Job("pdf-remove-watermark", selected, root))
            with fitz.open(chosen.files[0]) as doc, fitz.open(result.files[0]) as expected:
                self.assertEqual(doc[0].get_pixmap().samples, expected[0].get_pixmap().samples)
                self.assertIn("Retain document", doc[0].get_text())


if __name__ == "__main__":
    unittest.main()
