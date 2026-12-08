import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

from officertools.engine.ocr_geometry import cjk_refine, confirmation


class ConfirmationTests(unittest.TestCase):
    def test_companion_requires_selected_data_and_matching_model_hash(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            companion = root / "confirmation"
            companion.mkdir()
            data = b"independent test model"
            model = companion / "chi_sim.traineddata"
            model.write_bytes(data)
            (companion / "MODELS.json").write_text(json.dumps({
                "version": "test revision",
                "models": {"chi_sim": {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}}
            }))
            detector = ("tesseract", ["--tessdata-dir", str(root / "tessdata"),
                                     "-l", "chi_sim", "--oem", "1", "--psm", "6"])
            selected, version = confirmation._confirmation_detector(detector)
            self.assertEqual(version, "test revision")
            self.assertEqual(selected[1][1], str(companion))
            self.assertEqual(detector[1][1], str(root / "tessdata"))
            self.assertIsNone(confirmation._confirmation_detector(
                ("tesseract", ["-l", "chi_sim", "--psm", "6"])))
            model.write_bytes(b"x" * len(data))
            self.assertIsNone(confirmation._confirmation_detector(detector))

    def test_whole_fragment_confirmation_preserves_primary_word_and_rejects_overlap(self):
        for overlaps in (False, True):
            with self.subTest(overlaps=overlaps), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "ink.png"
                image = Image.new("L", (100, 40), 255)
                draw = ImageDraw.Draw(image)
                draw.rectangle((10, 10, 19, 29), fill=0)
                draw.rectangle((40, 10, 49, 29), fill=0)
                image.save(path)
                report = {"matches": [{"line": [1, 1, 1], "box": [10, 10, 20, 30]},
                                      {"line": [1, 1, 1], "box": [40, 10, 50, 30]}]}
                characters = [{"detected": char, "text_start": n, "text_end": n+1, "word_index": n,
                               "box": list(report["matches"][n]["box"])} for n, char in enumerate("中文")]
                primary = ("primary", ["-l", "chi_sim", "--psm", "6"])
                companion = (("alternate", primary[1]), "fixed revision")

                def partition(crop, expected, detector, workspace):
                    if detector[0] == "primary" and expected == "中":
                        return [{"box": [10, 10, 20, 30], "detected": "中", "confidence": 91}]
                    if detector[0] == "alternate" and expected == "中文":
                        return [{"box": [1, 10, 11, 30], "detected": "中", "confidence": 95},
                                {"box": [15 if overlaps else 40, 10, 50, 30],
                                 "detected": "文", "confidence": 95}]
                    return None

                with patch.object(cjk_refine, "_confirmation_detector", return_value=companion), \
                        patch.object(cjk_refine, "_confirmed_partition", side_effect=partition), \
                        patch.object(confirmation, "_confirmed_partition", side_effect=partition):
                    cjk_refine.refine_cjk(
                        path, report, characters, {(1, 1, 1): [0, 0, 100, 40]}, primary,
                        {(0, 0, 100, 40): [item["box"] for item in report["matches"]]})
                self.assertEqual(characters[0]["box"], [10, 10, 20, 30])
                self.assertNotIn("confirmation_model", characters[0]["geometry_verification"])
                if overlaps:
                    self.assertTrue(characters[1]["reject_word_geometry"])
                else:
                    self.assertEqual(characters[1]["box"], [40, 10, 50, 30])
                    self.assertEqual(characters[1]["geometry_verification"]["confirmation_model"], "fixed revision")
