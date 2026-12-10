import hashlib
import json
import os
import csv
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fitz
from PIL import Image

from officertools.engine import ocr
from officertools.engine.common import Job, find_tool
from officertools.engine.ocr_alignment import write_outputs


class OfficialLatinGeometryTests(unittest.TestCase):
    @unittest.skipUnless(find_tool(["tesseract"]), "Tesseract unavailable")
    def test_incomplete_punctuation_cannot_keep_shifted_raw_letter_boxes(self):
        fixtures = Path(__file__).resolve().parent/"fixtures/ocr_official"
        metadata = json.loads((fixtures/"source.json").read_text())
        source = fixtures/"8071_093.3B.tif"
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(),
                         metadata["files"][source.name]["sha256"])
        # Original Tesseract 5.5.3 full-page hOCR. These raw boxes shift
        # letters onto the preceding glyph, despite ~99 character confidence.
        cases = [
            ("Corp.,", [1363, 803, 1473, 846],
             [[1363, 803, 1392, 835], [1379, 803, 1397, 846], [1393, 814, 1413, 835],
              [1416, 815, 1430, 835], [1432, 814, 1453, 846], [1456, 828, 1473, 842]],
             {1: [1393, 814, 1413, 835], 2: [1416, 815, 1430, 835], 3: [1432, 814, 1453, 846],
              5: [1465, 828, 1473, 842]}),
            ("trust,", [1939, 267, 2030, 299],
             [[1939, 267, 1951, 291], [1954, 271, 1968, 291], [1963, 267, 1981, 299],
              [1970, 270, 1991, 292], [1993, 271, 2007, 292], [2009, 268, 2030, 299]],
             {1: [1954, 271, 1968, 291], 2: [1970, 270, 1991, 292],
              3: [1993, 271, 2007, 292], 4: [2009, 268, 2021, 292],
              5: [2023, 285, 2030, 299]}),
            ("Md.,", [1995, 945, 2076, 984],
             [[1995, 945, 2032, 977], [2025, 945, 2043, 984],
              [2033, 945, 2054, 977], [2058, 970, 2076, 984]],
             {0: [1995, 945, 2032, 977], 1: [2033, 945, 2054, 977], 2: [2058, 970, 2064, 977]}),
            ("shows", [2070, 169, 2177, 203],
             [[2070, 181, 2084, 202], [2086, 169, 2108, 202], [2109, 182, 2129, 203],
              [2124, 169, 2147, 203], [2131, 182, 2177, 203]],
             {0: [2070, 181, 2084, 202], 1: [2086, 169, 2108, 202],
              2: [2109, 182, 2129, 203], 3: [2131, 182, 2162, 202],
              4: [2164, 182, 2177, 203]}),
        ]
        stage = Path(os.environ.get("OFFICERTOOLS_OCR_STAGE",
                                    str(Path(__file__).resolve().parents[1]/".toolchain/test-ocr")))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            with Image.open(source) as image:
                path = root/"page.png"
                image.convert("RGB").save(path)
            with patch("officertools.engine.common.application_root", return_value=stage):
                detector = ocr.engine(Job("ocr-image", {"lang": "eng", "psm": "3"}, root))
            for number, (text, box, raw, expected) in enumerate(cases):
                with self.subTest(text=text):
                    fields = ["level", "page_num", "block_num", "par_num", "line_num", "word_num",
                              "left", "top", "width", "height", "conf", "text"]
                    stream = io.StringIO()
                    writer = csv.writer(stream, delimiter="\t")
                    writer.writerow(fields)
                    writer.writerow([5, 1, 1, 1, 1, 1, box[0], box[1], box[2]-box[0],
                                     box[3]-box[1], 93, text])
                    children = "".join(
                        '<span class="ocrx_cinfo" title="x_bboxes {}; x_conf 99">{}</span>'.format(
                            " ".join(map(str, bounds)), char) for char, bounds in zip(text, raw))
                    hocr = '<div class="ocr_line" title="bbox {}"><span class="ocrx_word" title="bbox {}">{}</span></div>'.format(
                        " ".join(map(str, box)), " ".join(map(str, box)), children)
                    report = write_outputs(path, root/str(number), text, stream.getvalue(), 300,
                                           "hocr", hocr=hocr, detector=detector)
                    positioned = {char["text_start"]: char for char in report["characters"]}
                    for offset, bounds in expected.items():
                        self.assertIn(offset, positioned)
                        self.assertEqual(positioned[offset]["box"], bounds)
                        self.assertEqual(positioned[offset]["coordinate_source"], "image-ink-confirmed")
                    self.assertEqual(report["transcript"], text)
                    for index, left in enumerate(report["characters"]):
                        for right in report["characters"][index+1:]:
                            a, b = left["box"], right["box"]
                            self.assertFalse(max(a[0], b[0]) < min(a[2], b[2])
                                             and max(a[1], b[1]) < min(a[3], b[3]))
                    if report["unplaced_characters"]:
                        self.assertFalse(report["matches"][0]["positioned"])
            self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(),
                             metadata["files"][source.name]["sha256"])

    @unittest.skipUnless(find_tool(["tesseract"]), "Tesseract unavailable")
    def test_real_curved_apostrophe_cannot_bypass_overlapping_word_geometry(self):
        fixtures = Path(__file__).resolve().parent/"fixtures/ocr_official"
        captured = json.loads((fixtures/"curly-word.json").read_text())
        source = fixtures/captured["source"]
        before = source.read_bytes()
        self.assertEqual(hashlib.sha256(before).hexdigest(), captured["sha256"])
        stage = Path(os.environ.get("OFFICERTOOLS_OCR_STAGE",
                                    str(Path(__file__).resolve().parents[1]/".toolchain/test-ocr")))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            path = root/"source.png"
            with Image.open(source) as image:
                image.convert("RGB").save(path)
            with patch("officertools.engine.common.application_root", return_value=stage):
                detector = ocr.engine(Job("ocr-image", {"lang": "eng", "psm": "3"}, root))
                report = write_outputs(path, root/"curly", captured["controlled_original_transcript"],
                                       captured["tsv"], 300, "hocr", hocr=captured["hocr"],
                                       detector=detector, granularity="word")
            self.assertEqual(report["transcript"], captured["controlled_original_transcript"])
            self.assertLess(report["character_coverage"], 1)
            self.assertFalse(report["matches"][0]["positioned"])
            self.assertNotIn("Guarendi", (root/"curly.hocr").read_text())
            for left, right in zip(report["characters"], report["characters"][1:]):
                a, b = left["box"], right["box"]
                self.assertFalse(max(a[0], b[0]) < min(a[2], b[2]) and max(a[1], b[1]) < min(a[3], b[3]))
            self.assertEqual(source.read_bytes(), before)

    @unittest.skipUnless(find_tool(["tesseract"]), "Tesseract unavailable")
    def test_real_punctuation_recovers_complete_ink_and_joined_letters_remain_unplaced(self):
        fixtures = Path(__file__).resolve().parent/"fixtures/ocr_official"
        source = json.loads((fixtures/"source.json").read_text())
        for name, metadata in source["files"].items():
            self.assertEqual(hashlib.sha256((fixtures/name).read_bytes()).hexdigest(), metadata["sha256"])
        text = (fixtures/"phototest.txt").read_text("utf-8")
        stage = Path(os.environ.get("OFFICERTOOLS_OCR_STAGE",
                                    str(Path(__file__).resolve().parents[1]/".toolchain/test-ocr")))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            path = root/"phototest.png"
            with Image.open(fixtures/"phototest.tif") as original:
                image = original.convert("RGB")
                image.save(path)
            with patch("officertools.engine.common.application_root", return_value=stage):
                detector = ocr.engine(Job("ocr-image", {"lang": "eng", "psm": "3"}, root))
                tsv, hocr, _ = ocr.measured_layout(path, root/"detected", detector, 300)
                report = write_outputs(path, root/"positioned", text, tsv, 300, "both",
                                       hocr=hocr, detector=detector)
                word_report = write_outputs(path, root/"words", text, tsv, 300, "hocr",
                                            hocr=hocr, detector=detector, granularity="word")
            self.assertEqual(len(report["characters"]), 221)
            self.assertEqual("".join(char["text"] for char in report["unplaced_characters"]), "fofo")
            self.assertEqual(report["character_coverage"], 221/225)
            by_offset = {char["text_start"]: char for char in report["characters"]}
            # The final mark is a complete, independently separated ink run,
            # confirmed by the complete short context, rather than raw x_bboxes.
            for offset, bounds in ((99, [219, 181, 223, 184]), (284, [558, 351, 561, 354])):
                self.assertEqual(by_offset[offset]["box"], bounds)
                self.assertEqual(by_offset[offset]["coordinate_source"], "image-ink-confirmed")
            for left, right in zip(report["characters"], report["characters"][1:]):
                a, b = left["box"], right["box"]
                self.assertFalse(max(a[0], b[0]) < min(a[2], b[2]) and max(a[1], b[1]) < min(a[3], b[3]))
            affected = [word for word in word_report["matches"] if word["text_start"] in (93, 281)]
            self.assertEqual(len(affected), 2)
            self.assertTrue(all(word["positioned"] is False for word in affected))
            words = (root/"words.hocr").read_text()
            self.assertNotIn(">format.<", words)
            self.assertEqual(words.count(">fox.<"), 3)
            with fitz.open(root/"positioned.pdf") as pdf:
                pix = pdf[0].get_pixmap(dpi=300, alpha=False)
                self.assertEqual((pix.width, pix.height), image.size)
                self.assertEqual(pix.samples, image.tobytes())
                compact = lambda value: "".join(value.split())
                self.assertEqual(compact(pdf[0].get_text()),
                                 compact("".join(char["text"] for char in report["characters"])))


if __name__ == "__main__":
    unittest.main()
