from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from officertools.engine.ocr_geometry import latin as ocr_geometry


class LigatureGeometryTests(unittest.TestCase):
    def fixture(self, root):
        image = Image.new("L", (46, 20), 255)
        runs = [(0, 5, 10, 15), (14, 5, 26, 15), (30, 5, 32, 15), (36, 5, 46, 15)]
        for x0, y0, x1, y1 in runs:
            ImageDraw.Draw(image).rectangle((x0, y0, x1-1, y1-1), fill=0)
        path = root/"source.png"
        image.save(path)
        return path, image, runs

    def recognizer(self, runs, tokens=("A", "ff", "i", "B"), confidence=95):
        def recognize(gray, box, detector, workspace, mode, languages):
            index = runs.index(tuple(box))
            return {"detected": tokens[index], "confidence": confidence}
        return recognize

    def batch_recognizer(self, runs, tokens=("A", "ff", "i", "B"), confidence=95):
        recognize = self.recognizer(runs, tokens, confidence)
        return lambda gray, boxes, detector, workspace, mode, languages: [
            recognize(gray, box, detector, workspace, mode, languages) for box in boxes]

    def test_separated_letters_recover_without_splitting_ligature_or_changing_good_boxes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path, image, runs = self.fixture(root)
            report = {"matches": [{"detected": "AffiB", "box": [0, 0, 46, 20]}]}
            boxes = [[0, 5, 15, 15], [10, 5, 20, 15], [14, 5, 28, 15],
                     [30, 5, 32, 15], [36, 5, 46, 15]]
            chars = [dict(detected=text, text=text, text_start=index, text_end=index+1,
                          word_index=0, box=list(box))
                     for index, (text, box) in enumerate(zip("AffiB", boxes))]
            detector = ("unused", ["-l", "eng", "--psm", "6"])
            with patch.object(ocr_geometry, "_crop_recognition", self.recognizer(runs)), \
                    patch.object(ocr_geometry, "_crop_recognitions", self.batch_recognizer(runs)):
                ocr_geometry.refine_latin(path, report, chars, detector)
            self.assertEqual(chars[0]["box"], [0, 5, 10, 15])
            self.assertEqual(chars[0]["coordinate_source"], "image-ink-confirmed")
            self.assertEqual([char["box"] for char in chars[1:]], boxes[1:])
            self.assertTrue(all("geometry_rejection" in char for char in chars[1:3]))
            self.assertTrue(all("coordinate_source" not in char for char in chars[1:]))
            self.assertNotIn("geometry_rejection", chars[3])
            self.assertNotIn("geometry_rejection", chars[4])

    def test_wrong_identity_low_confidence_and_ambiguous_offsets_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            _, image, runs = self.fixture(root)
            for tokens, expected, confidence in (
                    (("A", "xx", "i", "B"), "AffiB", 95),
                    (("A", "ff", "i", "B"), "AffiB", 49),
                    (("?", "?", "?", "?"), "AAAAA", 95)):
                with self.subTest(tokens=tokens, confidence=confidence), \
                        patch.object(ocr_geometry, "_crop_recognition",
                                     self.recognizer(runs, tokens, confidence)), \
                        patch.object(ocr_geometry, "_crop_recognitions",
                                     self.batch_recognizer(runs, tokens, confidence)):
                    self.assertIsNone(ocr_geometry._confirm_latin_clusters(
                        image, runs, expected, ("unused", []), root, "eng"))


if __name__ == "__main__":
    unittest.main()
