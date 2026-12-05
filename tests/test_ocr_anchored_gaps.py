import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from officertools.engine import ocr_geometry


class AnchoredCjkGapTests(unittest.TestCase):
    def test_two_side_glyphs_and_both_models_must_confirm_the_complete_context(self):
        for invalid in ("", "wrong-text", "low-primary", "low-companion", "nan", "infinity",
                        "missing-model", "unconfirmed-anchor", "corrected-anchor", "other-line",
                        "multiple-glyphs", "newline", "overlap"):
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                path = root / "source.png"
                image = Image.new("L", (120, 40), 255)
                draw = ImageDraw.Draw(image)
                for box in ((10, 10, 24, 29), (40, 10, 49, 29),
                            (53, 10, 64, 29), (90, 10, 104, 29)):
                    draw.rectangle(box, fill=0)
                image.save(path)
                report = {"transcript": "金的元", "matches": [
                    dict(text="金", text_start=0, text_end=1, line=[1, 1, 1]),
                    dict(text="元", text_start=2, text_end=3, line=[1, 1, 1])]}
                characters = [
                    dict(text="金", detected="金", text_start=0, text_end=1, word_index=0,
                         box=[10, 10, 25, 30], coordinate_source="image-ink-confirmed"),
                    dict(text="元", detected="元", text_start=2, text_end=3, word_index=1,
                         box=[90, 10, 105, 30], coordinate_source="image-ink-confirmed"),
                ]
                if invalid == "unconfirmed-anchor":
                    characters[0].pop("coordinate_source")
                elif invalid == "corrected-anchor":
                    characters[0]["detected"] = "全"
                elif invalid == "other-line":
                    report["matches"][1]["line"] = [1, 1, 2]
                elif invalid == "multiple-glyphs":
                    report["transcript"] = "金的的的元"
                    characters[1]["text_start"], characters[1]["text_end"] = 4, 5
                    report["matches"][1]["text_start"], report["matches"][1]["text_end"] = 4, 5
                elif invalid == "newline":
                    report["transcript"] = "金\n的元"
                    characters[1]["text_start"], characters[1]["text_end"] = 3, 4
                    report["matches"][1]["text_start"], report["matches"][1]["text_end"] = 3, 4
                elif invalid == "overlap":
                    characters[0]["box"][2] = 96
                before = copy.deepcopy(characters)
                transcript = report["transcript"]
                primary = ("primary", ["-l", "chi_sim+eng", "--psm", "6"])
                secondary = ("companion", list(primary[1]))

                def recognize(gray, box, detector, workspace, mode, languages):
                    text, confidence = "金的元", 96
                    if invalid == "wrong-text":
                        text = "金勺元"
                    elif invalid == "low-primary" and detector[0] == "primary":
                        confidence = 79.99
                    elif invalid == "low-companion" and detector[0] == "companion":
                        confidence = 79.99
                    elif invalid == "nan":
                        confidence = float("nan")
                    elif invalid == "infinity":
                        confidence = float("inf")
                    return dict(detected=text, confidence=confidence)

                with patch.object(ocr_geometry, "_confirmation_detector",
                                  return_value=None if invalid == "missing-model"
                                  else (secondary, "fixed companion")), \
                        patch.object(ocr_geometry, "_crop_recognition", side_effect=recognize):
                    ocr_geometry.recover_cjk_anchored_gaps(
                        path, report, characters, {(1, 1, 1): [0, 0, 120, 40]}, primary)
                self.assertEqual(characters[:2], before)
                self.assertEqual(report["transcript"], transcript)
                if invalid:
                    self.assertEqual(characters, before)
                else:
                    self.assertEqual(len(characters), 3)
                    self.assertEqual(characters[2]["box"], [40, 10, 65, 30])
                    self.assertEqual(characters[2]["geometry_verification"]["anchors"], [0, 2])

    def test_unique_complete_partition_recovers_disconnected_glyphs_without_context_guessing(self):
        for invalid in ("", "ambiguous", "unconsumed-ink", "low-companion", "nan", "infinity"):
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                path = root / "source.png"
                image = Image.new("L", (150, 40), 255)
                draw = ImageDraw.Draw(image)
                for box in ((10, 10, 24, 29), (40, 10, 49, 29),
                            (55, 10, 64, 29), (75, 10, 84, 29), (120, 10, 134, 29)):
                    draw.rectangle(box, fill=0)
                image.save(path)
                report = {"transcript": "金免费元", "matches": [
                    dict(text="金", text_start=0, text_end=1, line=[1, 1, 1]),
                    dict(text="元", text_start=3, text_end=4, line=[1, 1, 1])]}
                characters = [
                    dict(text="金", detected="金", text_start=0, text_end=1, word_index=0,
                         box=[10, 10, 25, 30], coordinate_source="image-ink-confirmed"),
                    dict(text="元", detected="元", text_start=3, text_end=4, word_index=1,
                         box=[120, 10, 135, 30], coordinate_source="image-ink-confirmed"),
                ]
                before = copy.deepcopy(characters)
                primary = ("primary", ["-l", "chi_sim+eng", "--psm", "6"])
                secondary = ("companion", list(primary[1]))

                def recognize(gray, box, detector, workspace, mode, languages):
                    self.assertEqual(mode, 10)
                    self.assertEqual(languages, "chi_sim")
                    x0, _, x1, _ = box
                    text = {(15, 40): "免", (50, 60): "费"}.get((x0, x1), "?")
                    if invalid == "ambiguous":
                        text = {(15, 25): "免", (15, 40): "免",
                                (30, 60): "费", (50, 60): "费"}.get((x0, x1), "?")
                    elif invalid == "unconsumed-ink" and (x0, x1) == (50, 60):
                        text = "?"
                    confidence = 95
                    if invalid == "low-companion" and detector[0] == "companion":
                        confidence = 79.99
                    elif invalid == "nan":
                        confidence = float("nan")
                    elif invalid == "infinity":
                        confidence = float("inf")
                    return dict(detected=text, confidence=confidence)

                with patch.object(ocr_geometry, "_confirmation_detector",
                                  return_value=(secondary, "fixed companion")), \
                        patch.object(ocr_geometry, "_crop_recognition", side_effect=recognize):
                    ocr_geometry.recover_cjk_anchored_gaps(
                        path, report, characters, {(1, 1, 1): [0, 0, 150, 40]}, primary)
                self.assertEqual(characters[:2], before)
                self.assertEqual(report["transcript"], "金免费元")
                if invalid:
                    self.assertEqual(characters, before)
                    self.assertEqual(len(report["matches"]), 2)
                else:
                    self.assertEqual([char["box"] for char in characters[2:]],
                                     [[40, 10, 65, 30], [75, 10, 85, 30]])
                    self.assertEqual([char["text"] for char in characters[2:]], ["免", "费"])
                    self.assertEqual(len(report["matches"]), 4)
                    for char in characters[2:]:
                        self.assertEqual(char["geometry_verification"]["method"],
                                         "unique-dual-model-complete-gap-partition")
                        self.assertEqual(char["geometry_verification"]["anchors"], [0, 3])


if __name__ == "__main__":
    unittest.main()
