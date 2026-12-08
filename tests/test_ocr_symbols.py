import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

from officertools.engine.ocr_geometry import symbols as ocr_geometry


class SymbolGeometryTests(unittest.TestCase):
    def test_clipped_symbol_uses_complete_independently_recognized_ink(self):
        for confidence in (93, 79.99):
            with self.subTest(confidence=confidence), tempfile.TemporaryDirectory() as folder:
                path = Path(folder)/"source.png"
                image = Image.new("L", (120, 50), 255)
                ImageDraw.Draw(image).line((20, 10, 33, 39), fill=0, width=2)
                image.save(path)
                expected = list(image.point(lambda pixel: 255 if pixel < 128 else 0).getbbox())
                raw = [26, 10, expected[2], 40]
                chars = [dict(detected="\\", text="\\", word_index=0, box=list(raw))]
                report = {"matches": [dict(line=[1, 1, 1])]}
                with patch.object(ocr_geometry, "_crop_recognition",
                                  return_value={"detected": "\\", "confidence": confidence}):
                    ocr_geometry.refine_symbols(
                        path, report, chars, {(1, 1, 1): [0, 0, 120, 50]},
                        ("unused", ["-l", "chi_sim+eng", "--psm", "6"]))
                self.assertEqual(chars[0]["box"], expected if confidence >= 80 else raw)
                if confidence >= 80:
                    self.assertEqual(chars[0]["original_box"], raw)
                    self.assertEqual(chars[0]["geometry_verification"]["method"],
                                     "complete-independent-symbol-ink")

    def test_ambiguous_symbol_candidates_and_prior_rejections_remain_unchanged(self):
        for rejected in (False, True):
            with self.subTest(rejected=rejected), tempfile.TemporaryDirectory() as folder:
                path = Path(folder)/"source.png"
                image = Image.new("L", (120, 50), 255)
                draw = ImageDraw.Draw(image)
                draw.line((20, 10, 33, 39), fill=0, width=2)
                draw.line((50, 10, 63, 39), fill=0, width=2)
                image.save(path)
                chars = [dict(detected="\\", text="\\", word_index=0, box=[25, 10, 60, 40])]
                if rejected:
                    chars[0]["geometry_rejection"] = "Prior independent confirmation failed"
                original = copy.deepcopy(chars)
                with patch.object(ocr_geometry, "_crop_recognition",
                                  return_value={"detected": "\\", "confidence": 93}) as recognize:
                    ocr_geometry.refine_symbols(
                        path, {"matches": [dict(line=[1, 1, 1])]}, chars,
                        {(1, 1, 1): [0, 0, 120, 50]},
                        ("unused", ["-l", "eng", "--psm", "6"]))
                self.assertEqual(chars, original)
                self.assertEqual(recognize.call_count, 0 if rejected else 2)
