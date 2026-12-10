import io
import hashlib
from pathlib import Path
import tempfile
import random
import unittest
from unittest.mock import patch

import fitz
from PIL import Image, ImageDraw
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, NameObject

from officertools.engine.common import Job
from officertools.engine.dispatch import run


class ScanPDFImageTests(unittest.TestCase):
    def test_gray_tiff_all_selectors_use_original_gray_sampler_without_changing_mode(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            rng = random.Random(20261212)
            image = Image.frombytes("L", (17, 23), rng.randbytes(17*23))
            source = root / "gray.tiff"
            image.save(source, save_all=True, append_images=[image])
            original = source.read_bytes()
            for interpolation in ("fast", "nearest", "bilinear", "bicubic"):
                with self.subTest(interpolation=interpolation), \
                        patch("officertools.engine.pdf.scan.estimate_angle", return_value=5.3):
                    result = run(Job("pdf-deskew", {"file": str(source), "ranges": "1",
                                     "interpolation": interpolation}, root / interpolation))
                self.assertEqual(source.read_bytes(), original)
                with Image.open(result.files[0]) as output:
                    self.assertEqual(output.mode, "L")
                    self.assertEqual(output.size, (18, 24))
                    self.assertEqual(hashlib.sha256(output.tobytes()).hexdigest(),
                                     "a53fcd875e6f66bee7788cc691957360b8d79994072de780261b608abc4afac5")
                    output.seek(1)
                    self.assertEqual(output.mode, "L")
                    self.assertEqual(output.tobytes(), image.tobytes())

    def test_fast_tiff_export_preserves_original_pixels_and_unselected_frame(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            rng = random.Random(20261210)
            image = Image.frombytes("RGB", (17, 23), rng.randbytes(17*23*3))
            source = root / "fast.tiff"
            image.save(source, save_all=True, append_images=[image])
            original = source.read_bytes()
            with patch("officertools.engine.pdf.scan.estimate_angle", return_value=5.3):
                result = run(Job("pdf-deskew", {"file": str(source), "ranges": "1",
                                 "interpolation": "fast", "rotation-fill": "#236EC8"}, root / "out"))
            self.assertEqual(source.read_bytes(), original)
            with Image.open(result.files[0]) as output:
                self.assertEqual(output.n_frames, 2)
                self.assertEqual(output.size, (21, 26))
                self.assertEqual(hashlib.sha256(output.tobytes()).hexdigest(),
                                 "f73a462f47ce0037ead14ccdccd6569176e0b4ce5facf21ec50a5c1252efd141")
                output.seek(1)
                self.assertEqual(output.size, image.size)
                self.assertEqual(output.tobytes(), image.tobytes())

    def test_fast_scan_export_matches_original_pixels_and_keeps_unselected_page(self):
        # Original 0x5472a8 pixels, independently encoded with IJG fast DCT.
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            rng = random.Random(20261210)
            image = Image.frombytes("RGB", (17, 23), rng.randbytes(17*23*3))
            stream = io.BytesIO()
            image.save(stream, "PNG")
            source = root / "fast.pdf"
            with fitz.open() as document:
                xref = 0
                for _ in range(2):
                    page = document.new_page(width=60, height=80)
                    xref = page.insert_image(page.rect, stream=stream.getvalue() if not xref else None, xref=xref)
                document.save(source)
            with fitz.open(source) as before:
                untouched = before[1].get_pixmap().samples
                matrix = before[0].get_image_info()[0]["transform"]
            with patch("officertools.engine.pdf.scan.estimate_angle", return_value=5.3):
                result = run(Job("pdf-deskew", {"file": str(source), "mode": "images",
                                 "ranges": "1", "interpolation": "fast", "rotation-fill": "#236EC8",
                                 "scan-jpeg": "original", "quality": "90"}, root / "out"))
            output = PdfReader(result.files[0])
            object_ = output.pages[0]["/Resources"]["/XObject"]["/fzImg0"]
            self.assertEqual(hashlib.sha256(object_.get_data()).hexdigest(),
                             "0e6bc5e0242882ad128297d09bb7aaa6d59de6403f7b3d9561d45fd8b768e06d")
            with Image.open(io.BytesIO(object_.get_data())) as decoded:
                self.assertEqual(decoded.size, (21, 26))
                self.assertEqual(hashlib.sha256(decoded.tobytes()).hexdigest(),
                                 "78ff0c7bf5d0f29bd6504e08e60214fe37cde95c4139668f6c8e60ee32907a83")
            with fitz.open(result.files[0]) as after:
                self.assertEqual(after[0].get_image_info()[0]["transform"], matrix)
                self.assertEqual(after[1].get_pixmap().samples, untouched)

    def test_original_jpeg_is_not_reencoded_and_shared_pages_are_untouched(self):
        # Original numeric pixels, then IJG fast DCT. The same settings match
        # all four acquired original PDF images pixel-for-pixel.
        for color, mode, encoded, pixels in (
            ("#F5F5F5", "RGB", "6fb542956067d169df1ba8815ea156b6d218fad4172dce4d122407821ca62473",
             "6be31900ec5b9796ad7e3e5fa71e8c4789c25c876033a9ea9a09a0eecafe2e82"),
            ("#F5F5F5", "L", "4933d7a54dfeac58ae98c58e7311f20f4280c49958c7f0c346f6ab976f0b5c9c",
             "5ac8d05a869258e9d5b869e231b2903862bf059f03afd8d00e6f7bf48cbb5012"),
            ("#236EC8", "RGB", "1e8de32a3c4dbf3762c5ad9de88e3bb0fb029cc5dc6ec28371923a4e2f57bbe1",
             "1350367578207f1e86c5daeb68f7dae3d2cdf64b93f4b810fe2ee7d3e69b2857"),
            ("#236EC8", "L", "4e76d86dc870039e6440ab24d03a2f3c21fb8c86edf02632d7924595fd65d0d0",
             "ceffb839eaa80088c811957350114e8b2b36a1ff2a5149a0498d4f023846985f"),
        ):
            with self.subTest(color=color, mode=mode), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                rng = random.Random(20261209)
                image = Image.frombytes("RGB", (17, 23), rng.randbytes(17*23*3))
                stream = io.BytesIO()
                image.save(stream, "PNG")
                source = root/"shared.pdf"
                with fitz.open() as document:
                    xref = 0
                    for _ in range(2):
                        page = document.new_page(width=60, height=80)
                        xref = page.insert_image(page.rect, stream=stream.getvalue() if not xref else None, xref=xref)
                    document.save(source)
                with fitz.open(source) as before:
                    untouched = before[1].get_pixmap().samples
                    matrix = before[0].get_image_info()[0]["transform"]
                with patch("officertools.engine.pdf.scan.estimate_angle", return_value=5.3):
                    result = run(Job("pdf-deskew", {"file": str(source), "mode": "images", "ranges": "1",
                                     "rotation-fill": color, "scan-jpeg": "original", "quality": "90",
                                     "interpolation": "bilinear", "scan-color": "gray" if mode == "L" else "original"},
                                     root/"out"))
                # Read the XObject's actual DCT stream; ImageFile extraction can recompress.
                reader = PdfReader(result.files[0])
                object_ = reader.pages[0]["/Resources"]["/XObject"]["/fzImg0"]
                self.assertEqual(object_["/Filter"], "/DCTDecode")
                self.assertEqual(hashlib.sha256(object_.get_data()).hexdigest(), encoded)
                with Image.open(io.BytesIO(object_.get_data())) as decoded:
                    self.assertEqual(decoded.mode, mode)
                    self.assertEqual(decoded.size, (18, 24))
                    self.assertEqual(hashlib.sha256(decoded.tobytes()).hexdigest(), pixels)
                with fitz.open(result.files[0]) as after:
                    self.assertEqual(after[0].get_image_info()[0]["transform"], matrix)
                    self.assertEqual(after[1].get_pixmap().samples, untouched)

    def test_selected_scan_image_keeps_page_matrix_and_other_shared_pages(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "shared.pdf"
            image = Image.new("RGB", (120, 180), "white")
            ImageDraw.Draw(image).rectangle((25, 40, 95, 140), fill="black")
            stream = io.BytesIO()
            image.save(stream, "PNG")
            with fitz.open() as document:
                xref = 0
                for _ in range(3):
                    page = document.new_page(width=300, height=400)
                    xref = page.insert_image(fitz.Rect(45, 70, 225, 340),
                                             stream=stream.getvalue() if not xref else None,
                                             xref=xref)
                    page.insert_text((20, 35), "KEEP TEXT")
                    page.draw_rect(fitz.Rect(5, 5, 290, 390), color=(1, 0, 0))
                    page.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(20, 20, 90, 40),
                                      "uri": "https://example.org"})
                document.save(source)
            original = source.read_bytes()
            with fitz.open(source) as before:
                matrix = before[1].get_image_info()[0]["transform"]
                pixels = [page.get_pixmap().samples for page in before]
            with patch("officertools.engine.pdf.scan.estimate_angle", return_value=5):
                result = run(Job("pdf-deskew", {"file": str(source), "mode": "images",
                                               "ranges": "2"}, root / "out"))
            self.assertEqual(source.read_bytes(), original)
            with fitz.open(result.files[0]) as after:
                self.assertEqual(after[1].rect, fitz.Rect(0, 0, 300, 400))
                self.assertEqual(after[1].get_image_info()[0]["transform"], matrix)
                self.assertIn("KEEP TEXT", after[1].get_text())
                self.assertTrue(after[1].get_drawings())
                self.assertEqual(after[1].get_links()[0]["from"], fitz.Rect(20, 20, 90, 40))
                self.assertEqual(after[0].get_pixmap().samples, pixels[0])
                self.assertEqual(after[2].get_pixmap().samples, pixels[2])
                self.assertNotEqual(after[1].get_pixmap().samples, pixels[1])
                self.assertGreater(after[1].get_image_info()[0]["width"], image.width)

    def test_nested_images_are_independent_and_text_only_page_is_untouched(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "forms.pdf"
            with fitz.open() as form:
                page = form.new_page(width=240, height=180)
                for width, left in ((60, 0), (80, 130)):
                    image = Image.new("RGB", (width, 100), "white")
                    ImageDraw.Draw(image).rectangle((10, 20, width-10, 80), fill="black")
                    stream = io.BytesIO()
                    image.save(stream, "PNG")
                    page.insert_image(fitz.Rect(left, 10, left+width, 110), stream=stream.getvalue())
                with fitz.open() as document:
                    for _ in range(2):
                        page = document.new_page(width=400, height=500)
                        page.show_pdf_page(fitz.Rect(30, 80, 270, 260), form, 0)
                    page = document.new_page(width=400, height=500)
                    page.insert_text((40, 60), "TEXT ONLY NEGATIVE CONTROL")
                    document.save(source)
            original = PdfReader(source)
            with fitz.open(source) as before:
                untouched = before[1].get_pixmap().samples
                matrices = [info["transform"] for info in before[0].get_image_info()]
            with patch("officertools.engine.pdf.scan.estimate_angle",
                       side_effect=lambda image, *args, **kwargs: 5 if image.width == 60 else -8) as estimate:
                result = run(Job("pdf-deskew", {"file": str(source), "mode": "images",
                                               "ranges": "1,3", "crop-pages": "1"}, root / "out"))
            self.assertEqual(estimate.call_count, 2)
            output = PdfReader(result.files[0])
            self.assertEqual(output.pages[2].get_contents().get_data(),
                             original.pages[2].get_contents().get_data())
            with fitz.open(result.files[0]) as after:
                self.assertEqual(after[0].rect, fitz.Rect(0, 0, 400, 500))
                self.assertEqual([info["transform"] for info in after[0].get_image_info()], matrices)
                self.assertEqual(after[1].get_pixmap().samples, untouched)
                self.assertEqual(after[2].get_images(), [])
                self.assertIn("TEXT ONLY NEGATIVE CONTROL", after[2].get_text())
                for info, width in zip(after[0].get_image_info(), (60, 80)):
                    self.assertLess(info["width"], width)

    def test_transparent_shared_aliases_rotate_once_and_keep_background(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "transparent.pdf"
            image = Image.new("RGBA", (120, 160), (0, 0, 0, 0))
            ImageDraw.Draw(image).rectangle((40, 40, 80, 120), fill=(0, 0, 0, 255))
            stream = io.BytesIO()
            image.save(stream, "PNG")
            with fitz.open() as document:
                page = document.new_page(width=80, height=80)
                page.draw_rect(page.rect, color=None, fill=(0, .6, 1))
                page.insert_image(fitz.Rect(0, 0, 40, 60), stream=stream.getvalue())
                document.save(root/"base.pdf")
            writer = PdfWriter()
            page = writer.add_page(PdfReader(root/"base.pdf").pages[0])
            objects = page["/Resources"]["/XObject"]
            objects[NameObject("/Alias")] = objects.raw_get("/fzImg0")
            content = DecodedStreamObject()
            content.set_data(page.get_contents().get_data() + b"\nq 40 0 0 60 40 20 cm /Alias Do Q")
            page[NameObject("/Contents")] = writer._add_object(content)
            with source.open("wb") as target:
                writer.write(target)
            with patch("officertools.engine.pdf.scan.estimate_angle", return_value=5) as estimate:
                result = run(Job("pdf-deskew", {"file": str(source), "mode": "images",
                                               "min-edge": "100", "scan-color": "gray"}, root/"out"))
            self.assertEqual(estimate.call_count, 1)
            with fitz.open(result.files[0]) as output:
                info = output[0].get_image_info()
                self.assertEqual(len(info), 2)
                self.assertEqual(info[0]["width"], info[1]["width"])
                self.assertEqual(info[0]["height"], info[1]["height"])
                # Original 0x5576f5 RGB core returns this canvas for 120x160, 5°.
                self.assertEqual((info[0]["width"], info[0]["height"]), (133, 169))
                pix = output[0].get_pixmap()
                self.assertEqual(pix.pixel(2, 2), (0, 153, 255))


if __name__ == "__main__":
    unittest.main()
