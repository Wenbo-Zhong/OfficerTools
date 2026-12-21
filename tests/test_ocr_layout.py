import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fitz
from PIL import Image

from officertools.engine import ocr
from officertools.engine.common import Job, find_tool
from officertools.engine.ocr_alignment import write_outputs
from officertools.engine.ocr_layout import supplement_lines


class RealSupplementalLayoutTests(unittest.TestCase):
    @unittest.skipUnless(find_tool(["tesseract"]), "Tesseract unavailable")
    def test_four_columns_recover_missing_lines_without_moving_existing_characters(self):
        fixtures = Path(__file__).resolve().parent/"fixtures/ocr_official"
        metadata = json.loads((fixtures/"source.json").read_text())
        for name in ("8071_093.3B.tif", "8071_093.3B.txt"):
            self.assertEqual(hashlib.sha256((fixtures/name).read_bytes()).hexdigest(),
                             metadata["files"][name]["sha256"])
        text = (fixtures/"8071_093.3B.txt").read_text()
        stage = Path(os.environ.get("OFFICERTOOLS_OCR_STAGE",
                                    str(Path(__file__).resolve().parents[1]/".toolchain/test-ocr")))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            path = root/"page.png"
            with Image.open(fixtures/"8071_093.3B.tif") as original:
                pixels = original.convert("RGB")
                pixels.save(path)
            with patch("officertools.engine.common.application_root", return_value=stage):
                detector = ocr.engine(Job("ocr-image", {"lang": "eng", "psm": "3"}, root))
                tsv, hocr, _ = ocr.measured_layout(path, root/"primary", detector, 300)
                with patch("officertools.engine.ocr_layout.recover_layout", side_effect=lambda p, r, h, d, dpi: h):
                    before = write_outputs(path, root/"before", text, tsv, 300, "hocr",
                                           hocr=hocr, detector=detector)
                after = write_outputs(path, root/"after", text, tsv, 300, "both",
                                      hocr=hocr, detector=detector)
            old = {char["text_start"]: (char["text"], char["box"]) for char in before["characters"]}
            new = {char["text_start"]: (char["text"], char["box"]) for char in after["characters"]}
            # Complete-word recovery may confirm additional primary glyphs.
            # Preserve the established coverage floor, every primary box and
            # the exact 70-glyph contribution from measured supplemental rows.
            self.assertGreaterEqual(len(old), 2682)
            self.assertTrue(all(new.get(offset) == value for offset, value in old.items()))
            self.assertGreaterEqual(len(new), 2752)
            self.assertEqual(len(new)-len(old), 70)
            for offset, bounds, context in (
                    (894, [1465, 828, 1473, 842], "rp.,"),
                    (1358, [2164, 182, 2177, 203], "hows"),
                    (1424, [2023, 285, 2030, 299], "ust,")):
                char = next(char for char in after["characters"] if char["text_start"] == offset)
                self.assertEqual(char["box"], bounds)
                self.assertEqual(char["geometry_verification"]["context"], context)
                self.assertGreaterEqual(char["geometry_verification"]["confidence"], 80)
                self.assertTrue(char["geometry_verification"]["anchor"])
            self.assertEqual(after["layout_supplement"]["mode"], 11)
            self.assertEqual(after["layout_supplement"]["added_words"], 21)
            self.assertTrue(all(char["text_start"] in new for char in after["characters"]))
            self.assertEqual(after["transcript"], before["transcript"])
            ordered = sorted(after["characters"], key=lambda char: char["box"][0])
            for index, left in enumerate(ordered):
                a = left["box"]
                for right in ordered[index+1:]:
                    b = right["box"]
                    if b[0] >= a[2]:
                        break
                    self.assertFalse(max(a[1], b[1]) < min(a[3], b[3]))
            with fitz.open(root/"after.pdf") as document:
                restored = document[0].get_pixmap(dpi=300, alpha=False)
                self.assertEqual((restored.width, restored.height), pixels.size)
                self.assertEqual(restored.samples, pixels.tobytes())
                compact = lambda value: "".join(value.split())
                self.assertEqual(compact(document[0].get_text()),
                                 compact("".join(char["text"] for char in after["characters"])))
            self.assertEqual(hashlib.sha256((fixtures/"8071_093.3B.tif").read_bytes()).hexdigest(),
                             metadata["files"]["8071_093.3B.tif"]["sha256"])

    @unittest.skipUnless(find_tool(["tesseract"]), "Tesseract unavailable")
    def test_repeated_real_lines_cannot_be_assigned_to_one_of_two_transcripts(self):
        fixtures = Path(__file__).resolve().parent/"fixtures/ocr_official"
        stage = Path(os.environ.get("OFFICERTOOLS_OCR_STAGE",
                                    str(Path(__file__).resolve().parents[1]/".toolchain/test-ocr")))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            path = root/"page.png"
            with Image.open(fixtures/"8071_093.3B.tif") as image:
                image.convert("RGB").save(path)
                width, height = image.size
            with patch("officertools.engine.common.application_root", return_value=stage):
                detector = ocr.engine(Job("ocr-image", {"lang": "eng", "psm": "11"}, root))
                tsv, hocr, _ = ocr.measured_layout(path, root/"sparse", detector, 300)
            text = (fixtures/"8071_093.3B.txt").read_text()
            report = {"transcript": text+"\n"+text, "matches": [], "width": width, "height": height}
            self.assertEqual(supplement_lines(report, "<div></div>", tsv, hocr), "<div></div>")
            self.assertEqual(report["matches"], [])
            self.assertNotIn("layout_supplement", report)


if __name__ == "__main__":
    unittest.main()
