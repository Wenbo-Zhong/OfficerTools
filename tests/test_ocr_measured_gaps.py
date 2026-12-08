import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from officertools.engine.ocr_geometry import measured as ocr_geometry


class MeasuredGapTests(unittest.TestCase):
    def test_rejected_symbol_requires_same_mode_dual_model_and_preserves_original_form(self):
        for invalid in ("", "low-primary", "low-companion", "different-modes", "wrong-symbol",
                        "ambiguous", "corrected-to-other-symbol", "missing-latin-model"):
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "source.png"
                image = Image.new("L", (120, 40), 255)
                draw = ImageDraw.Draw(image)
                for box in ((10, 10, 24, 29), (40, 10, 49, 29),
                            (53, 10, 64, 29), (90, 10, 104, 29)):
                    draw.rectangle(box, fill=0)
                image.save(path)
                report = {"transcript": "金）元", "matches": [{"line": [1, 1, 1]}]}
                characters = [
                    dict(text="金", detected="金", text_start=0, text_end=1, word_index=0,
                         box=[10, 10, 25, 30], coordinate_source="image-ink-confirmed"),
                    dict(text="）", detected=")", text_start=1, text_end=2, word_index=0,
                         relation="corrected", box=[53, 10, 65, 30],
                         geometry_rejection="无法确认", reject_word_geometry=True),
                    dict(text="元", detected="元", text_start=2, text_end=3, word_index=0,
                         box=[90, 10, 105, 30], coordinate_source="image-ink-confirmed"),
                ]
                if invalid == "corrected-to-other-symbol":
                    characters[1]["text"] = "("
                before = copy.deepcopy(characters)
                language = "chi_sim" if invalid == "missing-latin-model" else "chi_sim+eng"
                primary = ("primary", ["-l", language, "--psm", "6"])
                secondary = ("companion", list(primary[1]))

                def recognize(gray, box, detector, workspace, mode, languages):
                    self.assertEqual(languages, "eng")
                    text, confidence = "", -1
                    if mode == 7 and box == [40, 10, 65, 30]:
                        text, confidence = ")", 93
                        if invalid == "low-primary" and detector[0] == "primary":
                            confidence = 79.99
                        elif invalid == "low-companion" and detector[0] == "companion":
                            confidence = 79.99
                        elif invalid == "different-modes" and detector[0] == "primary":
                            text = "("
                        elif invalid == "wrong-symbol":
                            text = "("
                    elif (invalid == "different-modes" and mode == 10
                          and box == [40, 10, 65, 30] and detector[0] == "primary"):
                        text, confidence = ")", 93
                    elif invalid == "ambiguous" and mode == 13 and box == [53, 10, 65, 30]:
                        text, confidence = ")", 93
                    return dict(detected=text, confidence=confidence)

                with patch.object(ocr_geometry, "_confirmation_detector",
                                  return_value=(secondary, "fixed companion")), \
                        patch.object(ocr_geometry, "_crop_recognition", side_effect=recognize):
                    ocr_geometry.recover_measured_line_gaps(
                        path, report, characters, {(1, 1, 1): [0, 0, 120, 40]}, primary)
                self.assertEqual(characters[0], before[0])
                self.assertEqual(characters[2], before[2])
                self.assertEqual(report["transcript"], "金）元")
                if invalid:
                    self.assertEqual(characters, before)
                else:
                    self.assertEqual(characters[1]["box"], [40, 10, 65, 30])
                    self.assertEqual(characters[1]["text"], "）")
                    self.assertEqual(characters[1]["geometry_verification"]["mode"], 7)
                    self.assertNotIn("geometry_rejection", characters[1])

    def test_raw_line_mode_requires_both_models_and_checks_ambiguity_across_modes(self):
        for invalid in ("", "low-primary", "low-companion", "different-modes", "wrong-text",
                        "ambiguous", "nan", "infinity"):
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                path = root / "source.png"
                image = Image.new("L", (120, 40), 255)
                draw = ImageDraw.Draw(image)
                for box in ((10, 10, 24, 29), (40, 10, 49, 29),
                            (53, 10, 64, 29), (90, 10, 104, 29)):
                    draw.rectangle(box, fill=0)
                image.save(path)
                report = {"transcript": "金文元", "matches": [{"line": [1, 1, 1]}]}
                characters = [
                    dict(text="金", detected="金", text_start=0, text_end=1, word_index=0,
                         box=[10, 10, 25, 30], coordinate_source="image-ink-confirmed"),
                    dict(text="文", detected="文", text_start=1, text_end=2, word_index=0,
                         relation="exact", box=[53, 10, 65, 30],
                         geometry_rejection="无法确认", reject_word_geometry=True),
                    dict(text="元", detected="元", text_start=2, text_end=3, word_index=0,
                         box=[90, 10, 105, 30], coordinate_source="image-ink-confirmed"),
                ]
                before = copy.deepcopy(characters)
                primary = ("primary", ["-l", "chi_sim+eng", "--psm", "6"])
                secondary = ("companion", list(primary[1]))

                def recognize(gray, box, detector, workspace, mode, languages):
                    text, confidence = "", -1
                    if mode == 13 and box == [40, 10, 65, 30]:
                        text, confidence = "文", 90
                        if invalid == "low-primary" and detector[0] == "primary":
                            confidence = 79.99
                        elif invalid == "low-companion" and detector[0] == "companion":
                            confidence = 79.99
                        elif invalid == "different-modes" and detector[0] == "primary":
                            text = "又"
                        elif invalid == "wrong-text":
                            text = "又"
                        elif invalid == "nan":
                            confidence = float("nan")
                        elif invalid == "infinity":
                            confidence = float("inf")
                    elif (invalid == "different-modes" and mode == 10
                          and box == [40, 10, 65, 30] and detector[0] == "primary"):
                        text, confidence = "文", 90
                    elif invalid == "ambiguous" and mode == 10 and box == [53, 10, 65, 30]:
                        text, confidence = "文", 90
                    return dict(detected=text, confidence=confidence)

                with patch.object(ocr_geometry, "_confirmation_detector",
                                  return_value=(secondary, "fixed companion")), \
                        patch.object(ocr_geometry, "_crop_recognition", side_effect=recognize):
                    ocr_geometry.recover_measured_line_gaps(
                        path, report, characters, {(1, 1, 1): [0, 0, 120, 40]}, primary)
                self.assertEqual(characters[0], before[0])
                self.assertEqual(characters[2], before[2])
                self.assertEqual(report["transcript"], "金文元")
                if invalid:
                    self.assertEqual(characters, before)
                else:
                    self.assertEqual(characters[1]["box"], [40, 10, 65, 30])
                    self.assertEqual(characters[1]["geometry_verification"]["mode"], 13)
                    self.assertNotIn("geometry_rejection", characters[1])
                    self.assertNotIn("reject_word_geometry", characters[1])

    def test_recovery_requires_unique_independent_ink_and_preserves_ordered_anchors(self):
        for invalid in ("", "ambiguous", "low-primary", "low-companion", "wrong-character",
                        "nan", "infinity", "missing-model", "missing-anchor", "other-line",
                        "corrected-text", "overlap", "reversed-order"):
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                path = root / "source.png"
                image = Image.new("L", (120, 40), 255)
                draw = ImageDraw.Draw(image)
                for box in ((10, 10, 24, 29), (40, 10, 49, 29),
                            (53, 10, 64, 29), (90, 10, 104, 29)):
                    draw.rectangle(box, fill=0)
                image.save(path)
                report = {"transcript": "金的元", "matches": [{"line": [1, 1, 1]}]}
                characters = [
                    dict(text="金", detected="金", text_start=0, text_end=1, word_index=0,
                         box=[10, 10, 25, 30], coordinate_source="image-ink-confirmed"),
                    dict(text="的", detected="的", text_start=1, text_end=2, word_index=0,
                         relation="exact", box=[53, 10, 65, 30],
                         geometry_rejection="无法确认", reject_word_geometry=True),
                    dict(text="元", detected="元", text_start=2, text_end=3, word_index=0,
                         box=[90, 10, 105, 30], coordinate_source="image-ink-confirmed"),
                ]
                if invalid == "missing-anchor":
                    characters[0].pop("coordinate_source")
                elif invalid == "other-line":
                    report["matches"].append({"line": [1, 1, 2]})
                    characters[1]["word_index"] = 1
                elif invalid == "corrected-text":
                    characters[1]["text"] = "勺"
                elif invalid == "overlap":
                    characters[0]["box"] = [10, 10, 45, 30]
                elif invalid == "reversed-order":
                    characters[0]["text_start"], characters[2]["text_start"] = 2, 0
                before = copy.deepcopy(characters)
                primary = ("primary", ["-l", "chi_sim+eng", "--psm", "6"])
                secondary = ("companion", list(primary[1]))

                def recognize(gray, box, detector, workspace, mode, languages):
                    text, confidence = "", -1
                    if box == [40, 10, 65, 30] or invalid == "ambiguous" and box == [53, 10, 65, 30]:
                        text, confidence = "的", 96
                        if invalid == "low-primary" and detector[0] == "primary":
                            confidence = 79.99
                        elif invalid == "low-companion" and detector[0] == "companion":
                            confidence = 79.99
                        elif invalid == "wrong-character":
                            text = "和"
                        elif invalid == "nan":
                            confidence = float("nan")
                        elif invalid == "infinity":
                            confidence = float("inf")
                    return dict(detected=text, confidence=confidence)

                with patch.object(ocr_geometry, "_confirmation_detector",
                                  return_value=None if invalid == "missing-model"
                                  else (secondary, "fixed companion")), \
                        patch.object(ocr_geometry, "_crop_recognition", side_effect=recognize):
                    ocr_geometry.recover_measured_line_gaps(
                        path, report, characters, {(1, 1, 1): [0, 0, 120, 40]}, primary)
                self.assertEqual(characters[0], before[0])
                self.assertEqual(characters[2], before[2])
                if invalid:
                    self.assertEqual(characters, before)
                else:
                    self.assertEqual(characters[1]["box"], [40, 10, 65, 30])
                    self.assertNotIn("geometry_rejection", characters[1])
                    self.assertNotIn("reject_word_geometry", characters[1])
                    self.assertEqual(characters[1]["geometry_verification"]["anchors"], [0, 2])
                self.assertEqual(report["transcript"], "金的元")


if __name__ == "__main__":
    unittest.main()
