import copy
import hashlib
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from officertools.engine import ocr
from officertools.engine.common import Job
from officertools.engine.ocr_geometry.cjk_anchored import recover_cjk_anchored_gaps

STAGE = Path(os.environ.get("OFFICERTOOLS_OCR_STAGE",
                           str(Path(__file__).resolve().parents[1] / ".toolchain/release-ocr")))
TESSERACT = STAGE / "vendor/tesseract/bin" / ("tesseract.exe" if sys.platform == "win32" else "tesseract")


@unittest.skipUnless(TESSERACT.exists(), "OCR native runtime is not staged")
class RealCjkGapTests(unittest.TestCase):
    def test_pinned_models_recover_both_original_gaps_and_preserve_anchors(self):
        fixtures = Path(__file__).parent / "fixtures"
        source = fixtures / "ocr_cjk_complete_gap.png"
        reference = json.loads((fixtures / "ocr_cjk_complete_gap.json").read_text())
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), reference["image_sha256"])
        report = {"transcript": reference["transcript"], "matches": [
            dict(text_start=0, text_end=1, line=[1, 1, 1]),
            dict(text_start=3, text_end=4, line=[1, 1, 1])]}
        characters = [dict(text=reference["transcript"][index], detected=reference["transcript"][index],
                           text_start=index, text_end=index+1, word_index=number, box=box,
                           coordinate_source="image-ink-confirmed")
                      for number, (index, box) in enumerate(zip((0, 3), reference["anchors"]))]
        original = copy.deepcopy(characters)
        with patch("officertools.engine.common.application_root", return_value=STAGE):
            detector = ocr.engine(Job("ocr-image", {"lang": "chi_sim+eng", "psm": "6"}, fixtures))
            recover_cjk_anchored_gaps(source, report, characters,
                                    {(1, 1, 1): reference["line_box"]}, detector)
        self.assertEqual(characters[:2], original)
        self.assertEqual(report["transcript"], reference["transcript"])
        self.assertEqual([char["text"] for char in characters[2:]], ["及", "卸"])
        self.assertEqual([char["box"] for char in characters[2:]], reference["recovered_boxes"])
        for char in characters[2:]:
            proof = char["geometry_verification"]
            self.assertEqual(proof["recognition_languages"], "chi_tra")
            self.assertEqual(proof["primary_detected"], char["text"])
            self.assertEqual(proof["confirmation_detected"], char["text"])
            self.assertGreaterEqual(proof["primary_confidence"], 80)
            self.assertGreaterEqual(proof["confirmation_confidence"], 80)
            self.assertEqual(proof["method"], "unique-dual-model-complete-gap-partition")
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), reference["image_sha256"])


if __name__ == "__main__":
    unittest.main()
