import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from officertools.engine.ocr_geometry import cjk_anchored as ocr_geometry


class AnchoredCjkGapTests(unittest.TestCase):
    def test_additional_models_require_exact_unique_complete_cjk_partition(self):
        for invalid in ("", "wrong-unicode", "low-primary", "low-companion", "ambiguous",
                        "unconsumed-ink", "missing-pair", "nan", "infinity", "mixed-script",
                        "overlap"):
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "source.png"
                image = Image.new("L", (150, 40), 255)
                draw = ImageDraw.Draw(image)
                for box in ((10, 10, 24, 29), (40, 10, 49, 29),
                            (55, 10, 64, 29), (75, 10, 84, 29), (120, 10, 134, 29)):
                    draw.rectangle(box, fill=0)
                image.save(path)
                original_pixels = path.read_bytes()
                report = {"transcript": "金免;元" if invalid == "mixed-script" else "金免费元",
                          "matches": [dict(text_start=0, text_end=1, line=[1, 1, 1]),
                                      dict(text_start=3, text_end=4, line=[1, 1, 1])]}
                characters = [
                    dict(text="金", detected="金", text_start=0, text_end=1, word_index=0,
                         box=[10, 10, 25, 30], coordinate_source="image-ink-confirmed"),
                    dict(text="元", detected="元", text_start=3, text_end=4, word_index=1,
                         box=[120, 10, 135, 30], coordinate_source="image-ink-confirmed")]
                if invalid == "overlap":
                    report["matches"].append(dict(line=[1, 1, 2]))
                    characters.append(dict(text="X", detected="X", text_start=8, text_end=9,
                                           word_index=2, box=[76, 11, 80, 20],
                                           coordinate_source="image-ink-confirmed"))
                before = copy.deepcopy(characters)
                primary = ("primary", ["-l", "chi_sim+eng", "--psm", "6"])
                companion = ("companion", list(primary[1]))
                alternate = ("fast-alternate", ["-l", "chi_tra", "--psm", "6"])
                secondary = ("best-alternate", list(alternate[1]))

                def recognize(gray, box, detector, workspace, mode, languages):
                    if languages != "chi_tra":
                        return dict(detected="?", confidence=95)
                    self.assertEqual(mode, 10)
                    x0, _, x1, _ = box
                    text = {(15, 40): "免", (50, 60): "费"}.get((x0, x1), "?")
                    if invalid == "ambiguous":
                        text = {(15, 25): "免", (15, 40): "免",
                                (30, 60): "费", (50, 60): "费"}.get((x0, x1), "?")
                    elif invalid == "wrong-unicode" and text == "费":
                        text = "費"
                    elif invalid == "unconsumed-ink" and text == "费":
                        text = "?"
                    confidence = 95
                    if invalid == "low-primary" and detector[0] == "fast-alternate":
                        confidence = 79.99
                    elif invalid == "low-companion" and detector[0] == "best-alternate":
                        confidence = 79.99
                    elif invalid == "nan":
                        confidence = float("nan")
                    elif invalid == "infinity":
                        confidence = float("inf")
                    return dict(detected=text, confidence=confidence)

                with patch.object(ocr_geometry, "_confirmation_detector",
                                  return_value=(companion, "fixed companion")), \
                        patch.object(ocr_geometry, "_gap_confirmation_candidates",
                                     return_value=[] if invalid == "missing-pair" else
                                     [(alternate, (secondary, "fixed best"), "fixed fast")]) as candidates, \
                        patch.object(ocr_geometry, "_crop_recognition", side_effect=recognize):
                    ocr_geometry.recover_cjk_anchored_gaps(
                        path, report, characters, {(1, 1, 1): [0, 0, 150, 40]}, primary)
                self.assertEqual(characters[:len(before)], before)
                self.assertEqual(path.read_bytes(), original_pixels)
                if invalid:
                    self.assertEqual(characters, before)
                    if invalid == "mixed-script":
                        candidates.assert_not_called()
                else:
                    self.assertEqual([char["box"] for char in characters[2:]],
                                     [[40, 10, 65, 30], [75, 10, 85, 30]])
                    for char in characters[2:]:
                        proof = char["geometry_verification"]
                        self.assertEqual(proof["recognition_languages"], "chi_tra")
                        self.assertEqual(proof["primary_model"], "fixed fast")
                        self.assertEqual(proof["confirmation_model"], "fixed best")
                        self.assertEqual(proof["anchors"], [0, 3])

    def test_confirmed_punctuation_does_not_block_complete_cjk_context_for_missing_symbol(self):
        for invalid in ("", "wrong-text", "low-primary", "low-companion", "different-modes",
                        "extra-ink", "known-shift", "overlap", "missing-model"):
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                path = root / "source.png"
                image = Image.new("L", (130, 40), 255)
                draw = ImageDraw.Draw(image)
                for box in ((10, 10, 24, 29), (40, 10, 49, 29),
                            (65, 12, 69, 27), (95, 10, 109, 29)):
                    draw.rectangle(box, fill=0)
                    draw.line((box[0]-1, box[1], box[0]-1, box[3]), fill=200)
                if invalid == "extra-ink":
                    draw.rectangle((80, 10, 84, 20), fill=0)
                image.save(path)
                original_pixels = path.read_bytes()
                report = {"transcript": "印);文", "matches": [
                    dict(text="印", text_start=0, text_end=1, line=[1, 1, 1]),
                    dict(text=")", text_start=1, text_end=2, line=[1, 1, 1]),
                    dict(text="文", text_start=3, text_end=4, line=[1, 1, 1])]}
                characters = [
                    dict(text="印", detected="印", text_start=0, text_end=1, word_index=0,
                         box=[10, 10, 25, 30], coordinate_source="image-ink-confirmed"),
                    dict(text=")", detected=")", text_start=1, text_end=2, word_index=1,
                         box=[42 if invalid == "known-shift" else 40, 10, 50, 30],
                         coordinate_source="image-ink-confirmed",
                         geometry_verification={"method": "existing-punctuation-proof"}),
                    dict(text="文", detected="文", text_start=3, text_end=4, word_index=2,
                         box=[95, 10, 110, 30], coordinate_source="image-ink-confirmed"),
                ]
                if invalid == "overlap":
                    report["matches"].append(dict(line=[1, 1, 2]))
                    characters.append(dict(
                        text="X", detected="X", text_start=10, text_end=11, word_index=3,
                        box=[66, 13, 68, 25], coordinate_source="image-ink-confirmed"))
                before = copy.deepcopy(characters)
                primary = ("primary", ["-l", "chi_sim+eng", "--psm", "6"])
                secondary = ("companion", list(primary[1]))

                def recognize(gray, box, detector, workspace, mode, languages):
                    binary = set(gray.getdata()) <= {0, 255}
                    text, confidence = "印);文", 96
                    if mode == 10 or not binary or invalid == "wrong-text":
                        text = "?"
                    elif invalid == "low-primary" and detector[0] == "primary":
                        confidence = 79.99
                    elif invalid == "low-companion" and detector[0] == "companion":
                        confidence = 79.99
                    elif invalid == "different-modes":
                        confidence = 96 if ((mode == 7) == (detector[0] == "primary")) else 79
                    return dict(detected=text, confidence=confidence)

                with patch.object(ocr_geometry, "_confirmation_detector",
                                  return_value=None if invalid == "missing-model"
                                  else (secondary, "fixed companion")), \
                        patch.object(ocr_geometry, "_crop_recognition", side_effect=recognize):
                    ocr_geometry.recover_cjk_anchored_gaps(
                        path, report, characters, {(1, 1, 1): [0, 0, 130, 40]}, primary)
                self.assertEqual(characters[:len(before)], before)
                self.assertEqual(path.read_bytes(), original_pixels)
                self.assertEqual(report["transcript"], "印);文")
                if invalid:
                    self.assertEqual(characters, before)
                else:
                    self.assertEqual(len(characters), 4)
                    self.assertEqual(characters[-1]["text"], ";")
                    self.assertEqual(characters[-1]["box"], [65, 12, 70, 28])
                    proof = characters[-1]["geometry_verification"]
                    self.assertEqual(proof["recognition_threshold"], 224)
                    self.assertEqual(proof["threshold"], 64)
                    self.assertEqual(proof["anchors"], [0, 3])

    def test_isolated_fullwidth_mark_uses_the_same_normalization_as_context(self):
        for detected in (")", "）", "]", ");"):
            with self.subTest(detected=detected), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                path = root / "source.png"
                image = Image.new("L", (120, 40), 255)
                draw = ImageDraw.Draw(image)
                for box in ((10, 10, 24, 29), (40, 10, 49, 29), (90, 10, 104, 29)):
                    draw.rectangle(box, fill=0)
                image.save(path)
                report = {"transcript": "金）元", "matches": [
                    dict(text="金", text_start=0, text_end=1, line=[1, 1, 1]),
                    dict(text="元", text_start=2, text_end=3, line=[1, 1, 1])]}
                characters = [
                    dict(text="金", detected="金", text_start=0, text_end=1, word_index=0,
                         box=[10, 10, 25, 30], coordinate_source="image-ink-confirmed"),
                    dict(text="元", detected="元", text_start=2, text_end=3, word_index=1,
                         box=[90, 10, 105, 30], coordinate_source="image-ink-confirmed"),
                ]
                before = copy.deepcopy(characters)
                primary = ("primary", ["-l", "chi_sim+eng", "--psm", "6"])
                secondary = ("companion", list(primary[1]))

                def recognize(gray, box, detector, workspace, mode, languages):
                    if mode != 10:
                        return dict(detected="金]元", confidence=95)
                    self.assertEqual(languages, "eng")
                    return dict(detected=detected, confidence=95)

                with patch.object(ocr_geometry, "_confirmation_detector",
                                  return_value=(secondary, "fixed companion")), \
                        patch.object(ocr_geometry, "_crop_recognition", side_effect=recognize):
                    ocr_geometry.recover_cjk_anchored_gaps(
                        path, report, characters, {(1, 1, 1): [0, 0, 120, 40]}, primary)
                self.assertEqual(characters[:2], before)
                self.assertEqual(report["transcript"], "金）元")
                if detected in (")", "）"):
                    self.assertEqual(len(characters), 3)
                    self.assertEqual(characters[-1]["text"], "）")
                    self.assertEqual(characters[-1]["box"], [40, 10, 50, 30])
                    self.assertEqual(characters[-1]["geometry_verification"]["primary_detected"], detected)
                else:
                    self.assertEqual(characters, before)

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
