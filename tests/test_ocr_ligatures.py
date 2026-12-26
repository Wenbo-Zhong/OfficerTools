from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from officertools.engine.ocr_geometry import latin as ocr_geometry
from officertools.engine.ocr_geometry import latin_components


class LigatureGeometryTests(unittest.TestCase):
    def test_detached_verification_bounds_work_before_flood_fill(self):
        for size, count, width in (((65, 4), 65, 1), ((513, 512), 2, 1), ((512, 512), 2, 511)):
            with self.subTest(size=size), patch.object(latin_components, "_isolated_masks") as fill:
                mask = Image.new("L", size)
                chars = [dict(text="A", detected="A", box=[i, 0, i+width, size[1]]) for i in range(count)]
                self.assertIsNone(latin_components.confirm_detached(
                    mask, mask, [], chars, (0, 0, *size), None, None, "eng"))
                fill.assert_not_called()

    def test_overlapping_rectangles_need_separate_complete_ink_and_both_recognitions(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"tight.png"
            detector = ("unused", ["-l", "chi_sim+eng", "--psm", "6"])
            region = [1, 1, 33, 27]
            report = {"matches": [{"text": "Ab", "detected": "Ab", "box": region,
                                   "line": [1, 1, 1], "text_start": 0, "text_end": 2},
                                  {"text": "中", "detected": "中", "box": [36, 3, 48, 25],
                                   "line": [1, 1, 1], "text_start": 3, "text_end": 4}]}
            for case in ("separate", "no-anchor", "other-line", "english-only", "other-hocr-line",
                         "no-hocr-line", "corrected-anchor", "rejected-anchor",
                         "diagonal", "joined", "extra", "box", "identity", "weak", "group",
                         "letter-nan", "letter-high", "group-nan", "group-high"):
                with self.subTest(case=case):
                    image = Image.new("L", (50, 28), 255)
                    draw = ImageDraw.Draw(image)
                    draw.rectangle((36, 3, 47, 24), fill=0)
                    draw.rectangle((2, 3, 17, 5), fill=0)
                    draw.rectangle((5, 6, 7, 24), fill=0)
                    draw.rectangle((14, 11, 30, 24), fill=0)
                    if case == "diagonal":
                        draw.line((10, 6, 14, 10), fill=0)
                    if case == "joined":
                        draw.line((15, 5, 15, 11), fill=0)
                    if case == "extra":
                        draw.point((14, 8), fill=0)
                    image.save(path)
                    before = path.read_bytes()
                    boxes = [[2, 3, 17 if case == "box" else 18, 25], [14, 11, 31, 25]]
                    chars = [dict(text=t, detected=t, text_start=i, text_end=i+1, word_index=0, box=list(b))
                             for i, (t, b) in enumerate(zip("Ab", boxes))]
                    seen = []

                    def recognize(gray, box, detector, workspace, mode, languages):
                        if mode == 7:
                            score = {"group-nan": float("nan"), "group-high": 101}.get(case, 95)
                            return {"detected": "Ax" if case == "group" else "Ab", "confidence": score}
                        seen.append(gray.crop(box).histogram()[0])
                        letter = ("A", "X" if case == "identity" else "b")[len(seen)-1]
                        score = {"weak": 79, "letter-nan": float("nan"), "letter-high": 101}.get(case, 95)
                        return {"detected": letter, "confidence": score}

                    with patch("officertools.engine.ocr_geometry.latin_components._crop_recognition", recognize), \
                            patch.object(ocr_geometry, "_crop_recognitions",
                                         return_value=[{"detected": "Ab", "confidence": 95}]):
                        anchor = dict(text="中", detected="中", text_start=3, text_end=4, word_index=1,
                                      box=[36, 3, 48, 25], coordinate_source="image-ink-confirmed")
                        report["matches"][1]["line"] = [1, 1, 2 if case == "other-line" else 1]
                        if case == "corrected-anchor":
                            anchor["text"] = "X"
                        if case == "rejected-anchor":
                            anchor["reject_word_geometry"] = True
                        lines = {tuple(region): [1, 1, 48, 27], tuple(anchor["box"]): [1, 1, 48, 27]}
                        if case == "other-hocr-line":
                            lines[tuple(anchor["box"])] = [1, 35, 48, 61]
                        active = ("unused", ["-l", "eng", "--psm", "6"]) if case == "english-only" else detector
                        rows = chars if case == "no-anchor" else chars+[anchor]
                        ocr_geometry.refine_latin(path, report, rows, active,
                                                  measured_lines=None if case == "no-hocr-line" else lines)
                    self.assertEqual(path.read_bytes(), before)
                    self.assertEqual([char["box"] for char in chars], boxes)
                    if case == "separate":
                        # The first raw rectangle also contains 56 pixels of its neighbour.
                        self.assertEqual(seen, [105, 238])
                        for char in chars:
                            self.assertEqual(char["coordinate_source"], "image-ink-confirmed")
                            self.assertEqual(char["geometry_verification"]["method"], "isolated-8-connected-ink")
                            self.assertEqual(char["geometry_verification"]["group"], "Ab")
                    else:
                        self.assertTrue(all("geometry_rejection" in char for char in chars))
                        self.assertTrue(all("coordinate_source" not in char for char in chars))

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
