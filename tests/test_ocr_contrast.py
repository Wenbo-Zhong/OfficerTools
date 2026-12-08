import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from officertools.engine.ocr_geometry import cjk_edges as ocr_geometry


class CjkContrastTests(unittest.TestCase):
    def test_two_models_and_complete_symbol_anchors_are_required_for_every_ink_group(self):
        for invalid in ("", "low-primary", "low-companion", "wrong-identity",
                        "missing-companion", "unconfirmed-boundary", "missing-text", "other-line",
                        "nan-confidence", "infinite-confidence"):
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                image = Image.new("L", (110, 40), 255)
                draw = ImageDraw.Draw(image)
                for x in (20, 45, 70):
                    draw.rectangle((x, 10, x+11, 29), fill=0)
                draw.rectangle((57, 15, 69, 15), fill=180)
                path = root / "ink.png"
                image.save(path)
                texts = "\\音视频\\"
                boxes = [[8, 10, 12, 30], [20, 10, 32, 30], [45, 10, 82, 30],
                         [82, 12, 85, 18], [95, 10, 99, 30]]
                report = {"matches": [{"line": [1, 1, 1]}]}
                characters = [dict(detected=text, text=text, text_start=i, text_end=i+1,
                                   word_index=0, box=list(box), coordinate_source="image-ink-confirmed",
                                   geometry_verification={"method": "complete-independent-symbol-ink"})
                              for i, (text, box) in enumerate(zip(texts, boxes))]
                characters[1]["geometry_verification"] = {"detected": "音", "confidence": 94}
                for char in characters[2:4]:
                    char["geometry_verification"] = {"context": "音视频", "confidence": 94}
                primary = ("primary", ["-l", "chi_sim+eng", "--psm", "6"])
                secondary = ("companion", list(primary[1]))
                if invalid == "unconfirmed-boundary":
                    characters[-1]["geometry_verification"] = {"context": "频\\"}
                elif invalid == "missing-text":
                    characters[-1]["text_start"] += 1
                elif invalid == "other-line":
                    report["matches"].append({"line": [1, 1, 2]})
                    characters[-1]["word_index"] = 1
                before = copy.deepcopy(characters)

                def recognize(gray, box, detector, workspace, mode, languages):
                    index = (box[0]-8)//25
                    expected = "音视频"[index]
                    confidence = 90
                    if invalid == "low-primary" and detector[0] == "primary" and index == 2:
                        confidence = 79.99
                    if invalid == "low-companion" and detector[0] == "companion" and index == 2:
                        confidence = 79.99
                    if invalid == "wrong-identity" and index == 2:
                        expected = "颁"
                    if invalid == "nan-confidence" and index == 2:
                        confidence = float("nan")
                    if invalid == "infinite-confidence" and index == 2:
                        confidence = float("inf")
                    return {"detected": expected, "confidence": confidence}

                with patch.object(ocr_geometry, "_confirmation_detector",
                                  return_value=None if invalid == "missing-companion"
                                  else (secondary, "fixed companion")), \
                        patch.object(ocr_geometry, "_crop_recognition", side_effect=recognize):
                    ocr_geometry.refine_cjk_contrast(
                        path, report, characters, {(1, 1, 1): [0, 0, 110, 40]}, primary)
                if invalid:
                    self.assertEqual(characters, before)
                else:
                    self.assertEqual(characters[0], before[0])
                    self.assertEqual(characters[1], before[1])
                    self.assertEqual(characters[-1], before[-1])
                    self.assertEqual(characters[2]["box"], [45, 10, 57, 30])
                    self.assertEqual(characters[3]["box"], [70, 10, 82, 30])
                    self.assertEqual(characters[2]["geometry_verification"]["threshold"], 64)
                    self.assertEqual(characters[3]["geometry_verification"]["confirmation_confidence"], 90)


if __name__ == "__main__":
    unittest.main()
