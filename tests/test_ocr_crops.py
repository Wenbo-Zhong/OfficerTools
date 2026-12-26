import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from officertools.engine import ocr
from officertools.engine.common import Cancelled, Job, find_tool
from officertools.engine.ocr_geometry import crops


class CropBatchTests(unittest.TestCase):
    def test_only_white_pixels_suppress_spurious_recognition(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            gray = Image.new("L", (40, 20), 255)
            gray.putpixel((22, 12), 254)
            detector = "tesseract", ["-l", "eng", "--psm", "6"]
            boxes = [(0, 0, 20, 20), (20, 0, 40, 20)]
            expected = [{"detected": "", "confidence": -1}, {"detected": "_", "confidence": 0}]

            def false_positive(args, **kwargs):
                folder = Path(kwargs.get("cwd", root))
                count = len(boxes) if args[1] == "pages.txt" else 1
                rows = ["level\tpage_num\tconf\ttext\n"]
                for page in range(1, count+1):
                    rows.append(f"1\t{page}\t-1\t\n5\t{page}\t0\t_\n")
                (folder/args[2]).with_suffix(".tsv").write_text("".join(rows), "utf-8")

            with patch.object(crops, "run_cmd", side_effect=false_positive):
                single = [crops._crop_recognition(gray, box, detector, root, 10) for box in boxes]
                self.assertEqual(single, expected)
                self.assertEqual(crops._crop_recognitions(gray, boxes, detector, root, 10), expected)

    @unittest.skipUnless(find_tool(["tesseract"]), "Tesseract unavailable")
    def test_real_pages_match_independent_crops_across_blank_pages_and_chunk_boundaries(self):
        fixture = Path(__file__).parent/"fixtures/ocr_official/phototest.tif"
        stage = Path(os.environ.get("OFFICERTOOLS_OCR_STAGE",
                                   str(Path(__file__).resolve().parents[1]/".toolchain/test-ocr")))
        prefix = "字形 " if os.name == "nt" else "字形\n "
        with tempfile.TemporaryDirectory(prefix=prefix) as temporary:
            root = Path(temporary).resolve()
            with patch("officertools.engine.common.application_root", return_value=stage):
                detector = ocr.engine(Job("ocr-image", {"lang": "eng", "psm": "3"}, root))
            original_options = list(detector[1])
            with Image.open(fixture) as source:
                gray = source.convert("L")
            # Real whole letters, punctuation and blank ink. Do not replace
            # Tesseract output with fixed TSV in this equivalence check.
            boxes = [(36, 99, 53, 126), (219, 181, 223, 184), (0, 0, 20, 20)]
            known = [crops._crop_recognition(gray, box, detector, root, 10, "eng") for box in boxes]
            self.assertEqual(known[-1], {"detected": "", "confidence": -1})
            requests = [boxes[index % 3] for index in range(67)]
            calls = []
            real_run = crops.run_cmd

            def run(args, **kwargs):
                folder = Path(kwargs["cwd"])
                paths = (folder/"pages.txt").read_text().splitlines()
                self.assertLessEqual(len(paths), 32)
                self.assertEqual(len(list(folder.glob("*.png"))), len(paths))
                self.assertEqual(list(root.glob("glyphs-*")), [folder])
                calls.append(len(paths))
                return real_run(args, **kwargs)

            with patch.object(crops, "run_cmd", side_effect=run):
                observed = crops._crop_recognitions(gray, requests, detector, root, 10, "eng")
            self.assertEqual(observed, [known[index % 3] for index in range(67)])
            self.assertEqual(calls, [32, 32, 3])
            self.assertEqual(detector[1], original_options)
            self.assertFalse(list(root.glob("glyphs-*")))
            with patch.object(crops, "run_cmd") as launch:
                self.assertEqual(crops._crop_recognitions(gray, [], detector, root, 10), [])
                launch.assert_not_called()

    def test_cancellation_and_incomplete_output_release_all_temporary_crops(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            gray = Image.new("L", (10, 10), 255)
            detector = "tesseract", ["-l", "eng", "--psm", "6"]
            with patch.object(crops, "run_cmd", side_effect=Cancelled("cancelled")):
                with self.assertRaises(Cancelled):
                    crops._crop_recognitions(gray, [(0, 0, 10, 10)], detector, root, 10)
            self.assertFalse(list(root.iterdir()))

            def missing_page(args, **kwargs):
                (Path(kwargs["cwd"])/"batch.tsv").write_text(
                    "level\tpage_num\tconf\ttext\n1\t1\t-1\t\n")

            with patch.object(crops, "run_cmd", side_effect=missing_page):
                with self.assertRaisesRegex(RuntimeError, "完整"):
                    crops._crop_recognitions(gray, [(0, 0, 10, 10)]*2, detector, root, 10)
            self.assertFalse(list(root.iterdir()))
