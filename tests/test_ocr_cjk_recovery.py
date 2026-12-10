import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

from officertools.engine.ocr_geometry import cjk_refine as ocr_geometry, confirmation


class CjkRecoveryTests(unittest.TestCase):
    def test_complete_line_recovery_preserves_anchors_and_rejects_ambiguous_geometry(self):
        for invalid in ("", "shifted-anchor", "overlap", "multiple-rows", "missing-anchor", "unconfirmed"):
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as folder:
                path = Path(folder)/"source.png"
                Image.new("L", (140, 50), 255).save(path)
                text, line, bounds = "金额一百元", (1, 1, 1), (0, 0, 140, 50)
                proof = [dict(box=[10+n*20, 10, 20+n*20, 40], detected=char, confidence=91)
                         for n, char in enumerate(text)]
                report = {"transcript": text, "matches": [
                    dict(text="金额", detected="金额", text_start=0, text_end=2,
                         line=list(line), box=[10, 10, 40, 40])]}
                characters = [dict(text=char, detected=char, text_start=n, text_end=n+1,
                                   word_index=0, box=list(proof[n]["box"]),
                                   coordinate_source="image-ink-confirmed")
                              for n, char in enumerate(text[:2])]
                retained = copy.deepcopy(characters)
                measured = {(10, 10, 40, 40): list(bounds)}
                if invalid == "shifted-anchor":
                    proof[0]["box"][0] += 1
                elif invalid == "overlap":
                    proof[2]["box"][0] = 35
                elif invalid == "multiple-rows":
                    measured[(10, 60, 40, 90)] = [0, 50, 140, 100]
                elif invalid == "missing-anchor":
                    characters[1].pop("coordinate_source")
                    retained = copy.deepcopy(characters)
                with patch.object(ocr_geometry, "_confirmed_partition",
                                  return_value=None if invalid == "unconfirmed" else proof), \
                        patch.object(ocr_geometry, "_confirmation_detector", return_value=None):
                    ocr_geometry.recover_cjk_line_gaps(
                        path, report, characters, {line: list(bounds)},
                        ("unused", ["-l", "chi_sim", "--psm", "6"]), measured)
                self.assertEqual(characters[:2], retained)
                self.assertEqual(report["transcript"], text)
                self.assertEqual(len(characters), 2 if invalid else 5)
                if not invalid:
                    self.assertEqual([char["box"] for char in characters], [row["box"] for row in proof])

    def test_four_glyph_context_requires_independent_anchor_and_exact_recognition(self):
        for bad_text, low_confidence, no_anchor in (
                (False, False, False), (True, False, False),
                (False, True, False), (False, False, True)):
            with self.subTest(bad_text=bad_text, low_confidence=low_confidence,
                              no_anchor=no_anchor), tempfile.TemporaryDirectory() as folder:
                image = Image.new("L", (140, 50), 255)
                for index in range(6):
                    ImageDraw.Draw(image).rectangle((10+index*20, 10, 19+index*20, 39), fill=0)
                expected = "金一百零一元"

                def recognition(gray, box, detector, workspace, mode, languages=None, padding=None):
                    first, last = (box[0]-10)//20, (box[2]-20)//20+1
                    text = expected[first:last]
                    if last-first == 1 and text in ("金", "元") and not no_anchor:
                        return {"detected": text, "confidence": 94}
                    if text in ("金一", "一元") and not no_anchor:
                        return {"detected": text, "confidence": 91}
                    if text == "百零一元" and padding == 16 and mode == 7:
                        return {"detected": "百雾一元" if bad_text else text,
                                "confidence": 79.99 if low_confidence else 84.43}
                    return {"detected": "", "confidence": -1}

                with patch.object(confirmation, "_crop_recognition", side_effect=recognition), \
                        patch.object(confirmation, "_crop_recognitions", side_effect=lambda gray, boxes,
                                     detector, workspace, mode, languages: [
                                         recognition(gray, box, detector, workspace, mode, languages)
                                         for box in boxes]):
                    result = confirmation._confirmed_partition(
                        image, expected, ("unused", ["-l", "chi_sim", "--psm", "6"]), Path(folder))
                if bad_text or low_confidence or no_anchor:
                    self.assertIsNone(result)
                else:
                    self.assertIsNotNone(result)
                    self.assertEqual(len(result), len(expected))
                    self.assertEqual(result[2]["context"], "百零一元")
                    self.assertEqual(result[2]["anchor"], "元")
                    self.assertEqual(result[2]["padding"], 16)
                    self.assertEqual([row["box"] for row in result],
                                     [(10+n*20, 10, 20+n*20, 40) for n in range(6)])
