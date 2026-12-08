import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from officertools.engine.ocr_geometry import cjk_edges as ocr_geometry


class CjkWordEdgeTests(unittest.TestCase):
    def test_complete_radical_group_rejects_ambiguity_and_preserves_other_glyphs(self):
        for invalid in ("", "low-primary", "low-companion", "wrong-character", "ambiguous",
                        "missing-model", "overlapping-neighbor", "other-line", "corrected-text",
                        "nan-confidence", "infinite-confidence"):
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                image = Image.new("L", (110, 40), 255)
                draw = ImageDraw.Draw(image)
                for box in ((10, 10, 19, 29), (23, 10, 34, 29), (60, 10, 79, 29)):
                    draw.rectangle(box, fill=0)
                image.save(root / "source.png")
                report = {"matches": [{"line": [1, 1, 1]}]}
                chars = [dict(detected="的", text="的", text_start=0, text_end=1, word_index=0,
                              box=[23, 10, 35, 30], coordinate_source="image-ink-confirmed",
                              geometry_verification={"fragment_scope": "measured-word"}),
                         dict(detected="套", text="套", text_start=1, text_end=2, word_index=0,
                              box=[60, 10, 80, 30], coordinate_source="image-ink-confirmed",
                              geometry_verification={"fragment_scope": "measured-word"})]
                if invalid == "overlapping-neighbor":
                    chars[1]["box"] = [10, 10, 20, 30]
                elif invalid == "other-line":
                    report["matches"][0]["line"] = [1, 1, 2]
                elif invalid == "corrected-text":
                    chars[0]["text"] = "勺"
                before = copy.deepcopy(chars)
                primary = ("primary", ["-l", "chi_sim+eng", "--psm", "6"])
                secondary = ("companion", list(primary[1]))

                def recognize(gray, box, detector, workspace, mode, languages):
                    character, confidence = "", -1
                    if box == [10, 10, 35, 30]:
                        character, confidence = "的", 96
                    elif box == [60, 10, 80, 30]:
                        character, confidence = "套", 96
                    elif invalid == "ambiguous" and box == [23, 10, 35, 30]:
                        character, confidence = "的", 96
                    if box == [10, 10, 35, 30]:
                        if invalid == "low-primary" and detector[0] == "primary":
                            confidence = 79.99
                        if invalid == "low-companion" and detector[0] == "companion":
                            confidence = 79.99
                        if invalid == "wrong-character":
                            character = "和"
                        if invalid == "nan-confidence":
                            confidence = float("nan")
                        if invalid == "infinite-confidence":
                            confidence = float("inf")
                    return dict(detected=character, confidence=confidence)

                with patch.object(ocr_geometry, "_confirmation_detector",
                                  return_value=None if invalid == "missing-model"
                                  else (secondary, "fixed companion")), \
                        patch.object(ocr_geometry, "_crop_recognition", side_effect=recognize):
                    ocr_geometry.refine_cjk_word_edges(
                        root / "source.png", report, chars, {(1, 1, 1): [0, 0, 110, 40]}, primary)
                self.assertEqual(chars[1], before[1])
                if invalid:
                    self.assertEqual(chars, before)
                else:
                    self.assertEqual(chars[0]["box"], [10, 10, 35, 30])
                    self.assertEqual(chars[0]["geometry_verification"]["confirmation_confidence"], 96)
                    self.assertEqual(chars[0]["original_box"], before[0]["box"])


if __name__ == "__main__":
    unittest.main()
