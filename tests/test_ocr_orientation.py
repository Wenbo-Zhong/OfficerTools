import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fitz
from PIL import Image

from officertools.catalog import TOOLS
from officertools.engine.common import Job, find_tool
from officertools.engine.dispatch import run
from officertools.engine.ocr_orientation import prepare
from officertools.engine.pdf.scan import read_tiff_frame, scan_preview
from officertools.engine.scan_preprocess import visible_image


class OcrOrientationTests(unittest.TestCase):
    def test_ocr_ui_uses_shared_scan_orientation_controls(self):
        tools = {tool.id: {field.key: field for field in tool.fields} for tool in TOOLS}
        for name in ("ocr-image", "ocr-pdf", "ocr-screen"):
            fields = tools[name]
            self.assertEqual(fields["auto-orient"].default, "0")
            self.assertEqual(fields["orientation-confidence"], tools["pdf-deskew"]["orientation-confidence"])
            self.assertIn("校正后的图像", fields["auto-orient"].help)

    @unittest.skipUnless(find_tool(["tesseract"]), "Tesseract unavailable")
    def test_real_rotated_page_ocr_keeps_source_and_exports_corrected_pixels(self):
        fixtures = Path(__file__).resolve().parent/"fixtures/ocr_official"
        source = fixtures/"phototest-rotated-L.png"
        before = hashlib.sha256(source.read_bytes()).hexdigest()
        self.assertEqual(before, json.loads((fixtures/"source.json").read_text())["files"][source.name]["sha256"])
        stage = Path(os.environ.get("OFFICERTOOLS_OCR_STAGE",
                                    str(Path(__file__).resolve().parents[1]/".toolchain/test-ocr")))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            options = {"files": str(source), "engine": "tesseract", "lang": "eng",
                       "psm": "3", "output": "both", "auto-orient": "1"}
            original_options = dict(options)
            with patch("officertools.engine.common.application_root", return_value=stage):
                result = run(Job("ocr-image", options, root))
            self.assertEqual(options, original_options)
            orientation = json.loads(next(path for path in result.files if path.name.endswith(".orientation.json")).read_text())
            self.assertEqual(orientation["rotation_degrees_counterclockwise"], -90)
            self.assertEqual(orientation["original_size"], [480, 640])
            self.assertEqual(orientation["processed_size"], [640, 480])
            self.assertEqual(orientation["coordinate_space"], "processed-image")
            self.assertIn("原文件保留", result.message)
            compact = lambda value: "".join(value.split())
            reference = (fixtures/"phototest.txt").read_text()
            self.assertEqual(compact(result.files[0].read_text().split("\n", 1)[1]), compact(reference))
            with Image.open(fixtures/"phototest.tif") as original, \
                    fitz.open(next(path for path in result.files if path.suffix == ".pdf")) as document:
                pixels = document[0].get_pixmap(dpi=300, alpha=False)
                self.assertEqual((pixels.width, pixels.height), original.size)
                self.assertEqual(pixels.samples, original.convert("RGB").tobytes())
                self.assertEqual(compact(document[0].get_text()), compact(reference))
            self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), before)
            self.assertFalse(any(root.glob("ocr-*")))

    @unittest.skipUnless(find_tool(["tesseract"]), "Tesseract unavailable")
    def test_low_orientation_confidence_keeps_original_path_and_pixels(self):
        fixtures = Path(__file__).resolve().parent/"fixtures/ocr_official"
        source = fixtures/"phototest-rotated-L.png"
        stage = Path(os.environ.get("OFFICERTOOLS_OCR_STAGE",
                                    str(Path(__file__).resolve().parents[1]/".toolchain/test-ocr")))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            with patch("officertools.engine.common.application_root", return_value=stage):
                path, report = prepare(Job("ocr-image", {"orientation-confidence": "100"}, root),
                                       source, root/"rotated.png", source.name)
            self.assertEqual(path, source)
            self.assertEqual(report["rotation_degrees_counterclockwise"], 0)
            self.assertEqual(report["original_size"], report["processed_size"])
            self.assertIn("保留原朝向", report["message"])
            self.assertFalse((root/"rotated.png").exists())

    @unittest.skipUnless(find_tool(["tesseract"]), "Tesseract unavailable")
    def test_real_four_directions_and_six_scan_modes_restore_identical_visible_pixels(self):
        fixtures = Path(__file__).resolve().parent/"fixtures/ocr_official"
        stage = Path(os.environ.get("OFFICERTOOLS_OCR_STAGE",
                                    str(Path(__file__).resolve().parents[1]/".toolchain/test-ocr")))
        with Image.open(fixtures/"phototest.tif") as original:
            photo = original.convert("RGB")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            with patch("officertools.engine.common.application_root", return_value=stage):
                for mode in ("RGB", "L", "1", "P", "RGBA", "LA"):
                    upright = photo.convert(mode)
                    for angle in (0, 90, 180, 270):
                        with self.subTest(mode=mode, angle=angle):
                            frame = upright.rotate(angle, expand=True)
                            source = root/"source.png"
                            frame.save(source)
                            before = source.read_bytes()
                            path, report = prepare(Job("ocr-image", {}, root), source,
                                                   root/"corrected.png", source.name)
                            self.assertEqual(report["rotation_degrees_counterclockwise"], -angle)
                            with Image.open(path) as corrected:
                                self.assertEqual(corrected.size, upright.size)
                                self.assertEqual(visible_image(corrected).tobytes(), visible_image(upright).tobytes())
                            self.assertEqual(source.read_bytes(), before)
                with Image.open(fixtures/"8071_093.3B.tif") as original:
                    upright = original.convert("L")
                for angle in (0, 90, 180, 270):
                    with self.subTest(four_columns=True, angle=angle):
                        source = root/"columns.png"
                        upright.rotate(angle, expand=True).save(source)
                        path, report = prepare(Job("ocr-image", {}, root), source,
                                               root/"columns-corrected.png", source.name)
                        self.assertEqual(report["rotation_degrees_counterclockwise"], -angle)
                        with Image.open(path) as corrected:
                            self.assertEqual(corrected.size, upright.size)
                            self.assertEqual(visible_image(corrected).tobytes(), visible_image(upright).tobytes())

    @unittest.skipUnless(find_tool(["tesseract"]), "Tesseract unavailable")
    def test_multiframe_tiff_ocr_and_scan_preview_use_the_actual_corrected_export(self):
        fixtures = Path(__file__).resolve().parent/"fixtures/ocr_official"
        stage = Path(os.environ.get("OFFICERTOOLS_OCR_STAGE",
                                    str(Path(__file__).resolve().parents[1]/".toolchain/test-ocr")))
        with Image.open(fixtures/"phototest.tif") as original:
            upright = original.convert("RGB")
        frames = [upright.rotate(angle, expand=True) for angle in (0, 90, 180, 270)]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            source = root/"four-directions.tiff"
            frames[0].save(source, save_all=True, append_images=frames[1:], compression="tiff_lzw")
            before = source.read_bytes()
            with patch("officertools.engine.common.application_root", return_value=stage):
                ocr_result = run(Job("ocr-image", {"files": str(source), "engine": "tesseract",
                                                  "lang": "eng", "output": "both", "auto-orient": "1"}, root/"ocr"))
                options = {"file": str(source), "ranges": "2,4", "auto-orient": "1", "max-angle": ".2",
                           "deskew-method": "projection", "interpolation": "fast"}
                scan_result = run(Job("pdf-deskew", options, root/"scan"))
                preview_before, preview_after, message = scan_preview(Job("pdf-deskew", options, root/"preview"), 2)
            orientations = [json.loads(path.read_text()) for path in ocr_result.files
                            if path.name.endswith(".orientation.json")]
            self.assertEqual([row["rotation_degrees_counterclockwise"] for row in orientations], [0, -90, -180, -270])
            compact = lambda value: "".join(value.split())
            reference = compact((fixtures/"phototest.txt").read_text())
            with fitz.open(next(path for path in ocr_result.files if path.suffix == ".pdf")) as document:
                self.assertEqual(len(document), 4)
                for page in document:
                    pixels = page.get_pixmap(dpi=300, alpha=False)
                    self.assertEqual((pixels.width, pixels.height), upright.size)
                    self.assertEqual(pixels.samples, upright.tobytes())
                    self.assertEqual(compact(page.get_text()), reference)
            with Image.open(scan_result.files[0]) as document:
                self.assertEqual(document.n_frames, 4)
                for index in range(4):
                    expected = upright if index in (1, 3) else frames[index]
                    frame = read_tiff_frame(document, index)
                    self.assertEqual((frame.size, frame.tobytes()), (expected.size, expected.tobytes()))
            self.assertEqual(preview_before.tobytes(), frames[1].tobytes())
            self.assertEqual(preview_after.tobytes(), upright.tobytes())
            self.assertIn("90°", message)
            self.assertEqual(source.read_bytes(), before)
            self.assertFalse(any((root/"ocr").glob("ocr-*")))

    @unittest.skipUnless(find_tool(["tesseract"]), "Tesseract unavailable")
    def test_real_pdf_orientation_preserves_image_objects_links_and_unselected_pages(self):
        fixtures = Path(__file__).resolve().parent/"fixtures/ocr_official"
        stage = Path(os.environ.get("OFFICERTOOLS_OCR_STAGE",
                                    str(Path(__file__).resolve().parents[1]/".toolchain/test-ocr")))
        with Image.open(fixtures/"phototest.tif") as original:
            upright = original.convert("RGB")
        frames = [upright.rotate(angle, expand=True) for angle in (0, 90, 180, 270)]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            source = root/"four-directions.pdf"
            link_rect = fitz.Rect(10, 20, 20, 30)
            with fitz.open() as document:
                for index, frame in enumerate(frames):
                    image = root/"frame.png"
                    frame.save(image)
                    page = document.new_page(width=frame.width*72/300, height=frame.height*72/300)
                    page.insert_image(page.rect, filename=str(image))
                    page.insert_link({"kind": fitz.LINK_URI, "from": link_rect,
                                      "uri": "https://example.org/page/"+str(index)})
                document.save(source)
            before = source.read_bytes()
            with fitz.open(source) as original:
                image_data = [original.extract_image(page.get_images()[0][0])["image"] for page in original]
            with patch("officertools.engine.common.application_root", return_value=stage):
                result = run(Job("pdf-deskew", {"file": str(source), "ranges": "2,4",
                                 "auto-orient": "1", "max-angle": ".2", "deskew-method": "projection",
                                 "mode": "preserve", "dpi": "300"}, root/"out"))
            with fitz.open(result.files[0]) as document:
                self.assertEqual(len(document), 4)
                for index, page in enumerate(document):
                    expected = upright if index in (1, 3) else frames[index]
                    pixels = page.get_pixmap(dpi=300, alpha=False)
                    self.assertEqual((pixels.width, pixels.height), expected.size)
                    self.assertEqual(pixels.samples, expected.tobytes())
                    self.assertEqual(document.extract_image(page.get_images()[0][0])["image"], image_data[index])
                    links = page.get_links()
                    self.assertEqual(len(links), 1)
                    self.assertEqual(links[0]["uri"], "https://example.org/page/"+str(index))
                    bounds = link_rect
                    if index == 1:
                        height = frames[index].height*72/300
                        bounds = fitz.Rect(height-link_rect.y1, link_rect.x0,
                                           height-link_rect.y0, link_rect.x1)
                    elif index == 3:
                        width = frames[index].width*72/300
                        bounds = fitz.Rect(link_rect.y0, width-link_rect.x1,
                                           link_rect.y1, width-link_rect.x0)
                    for actual, expected_coordinate in zip(links[0]["from"], bounds):
                        self.assertAlmostEqual(actual, expected_coordinate, places=3)
            self.assertEqual(source.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
