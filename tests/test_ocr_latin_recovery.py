from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from officertools.engine.ocr_alignment import write_outputs


class LatinRecoveryTests(unittest.TestCase):
    def fixture(self, root, incorrect_ink=False, merged=None):
        image = Image.new("L", (180, 100), 255)
        draw = ImageDraw.Draw(image)
        words = [
            ("AIA", (10, 10, 44, 34), [(10, 12, 20, 32), (25, 12, 29, 32), (34, 12, 44, 32)], 1, 99),
            ("OOO", (10, 60, 44, 84), [(10, 62, 20, 82), (22, 62, 32, 82), (34, 62, 44, 82)], 2, 99),
            ("Ill", (60, 60, 84, 84), [(60, 62, 64, 82), (70, 62, 74, 82), (80, 62, 84, 82)], 2, 25),
            ("WWW", (100, 60, 144, 84), [(100, 62, 112, 82), (116, 62, 128, 82), (132, 62, 144, 82)], 2, 99),
        ]
        if merged:
            # The detector covers two complete glyphs with one last box.
            words[2] = ("II", (60, 60, 84, 84), [(60, 62, 64, 82), (70, 62, 84, 82)], 2, 0)
            if merged == "no-source":
                words.pop(0)
            if merged == "conflict":
                words.insert(1, ("ALA", (60, 10, 94, 34),
                                 [(60, 12, 70, 32), (75, 12, 79, 32), (84, 12, 94, 32)], 1, 99))
            if merged == "occupied":
                words[-1][2][0] = (80, 62, 84, 82)  # A raw neighbour already claims the suffix.
        header = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        tsv, lines = header, {}
        for number, (text, box, chars, line, confidence) in enumerate(words, 1):
            x0, y0, x1, y1 = box
            tsv += f"5\t1\t1\t1\t{line}\t{number}\t{x0}\t{y0}\t{x1-x0}\t{y1-y0}\t{confidence}\t{text}\n"
            spans = []
            for char, bounds in zip(text, chars):
                a, b, c, d = bounds
                draw.rectangle((a, b, c-1, d-1), fill=0)
                spans.append('<span class="ocrx_cinfo" title="x_bboxes {}">{}</span>'.format(
                    " ".join(map(str, bounds)), char))
            lines.setdefault(line, []).append('<span class="ocrx_word" title="bbox {}">{}</span>'.format(
                " ".join(map(str, box)), "".join(spans)))
        if merged:
            draw.rectangle((74, 62, 79, 81), fill=255)
        if incorrect_ink:
            image.putpixel((70, 62), 255)
        path = root / "source.png"
        image.save(path)
        hocr = "<html><body>" + "".join(
            '<span class="ocr_line" title="bbox {}">{}</span>'.format(
                ("10 10 94 34" if merged == "conflict" else "10 10 44 34") if line == 1 else "10 60 144 84", "".join(spans))
            for line, spans in lines.items()) + "</body></html>"
        return path, tsv, hocr

    def verify_reference(self, gray, runs, text, *args, **kwargs):
        self.assertEqual(text, "AIA")
        return [dict(box=box, detected=char, confidence=99) for box, char in zip(runs, text)]

    def test_unplaced_word_needs_both_line_anchors_and_exact_confirmed_ink(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path, tsv, hocr = self.fixture(root)
            detector = ("unused", ["-l", "eng", "--psm", "6"])
            with patch("officertools.engine.ocr_geometry.latin._confirm_components", self.verify_reference):
                report = write_outputs(path, root/"result", "AIA\nOOO III WWW", tsv, 300,
                                       "hocr", hocr=hocr, detector=detector)
            self.assertEqual(report["character_coverage"], 1)
            recovered = [char for char in report["characters"] if 8 <= char["text_start"] < 11]
            self.assertEqual([char["box"] for char in recovered],
                             [[60, 62, 64, 82], [70, 62, 74, 82], [80, 62, 84, 82]])
            self.assertTrue(all(char["geometry_verification"]["method"] == "identical-confirmed-ink"
                                for char in recovered))
            self.assertEqual([word["text"] for word in report["matches"]], ["AIA", "OOO", "III", "WWW"])
            self.assertIn("III", "".join(char["text"] for char in recovered))

    def test_merged_suffix_requires_distinct_unambiguous_reference_and_free_ink(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            detector = ("unused", ["-l", "eng", "--psm", "6"])
            for case in ("exact", "pixel", "no-source", "conflict", "occupied", "missing-anchor"):
                with self.subTest(case=case):
                    path, tsv, hocr = self.fixture(root, incorrect_ink=case == "pixel", merged=case)
                    prefix = {"no-source": "", "conflict": "AIA ALA\n"}.get(case, "AIA\n")
                    text = prefix + ("III WWW" if case == "missing-anchor" else "OOO III WWW")
                    with patch("officertools.engine.ocr_geometry.latin._confirm_components", self.verify_reference):
                        report = write_outputs(path, root/"result", text, tsv, 300,
                                               "hocr", hocr=hocr, detector=detector)
                    word = next(w for w in report["matches"] if w["detected"] == "II")
                    if case != "exact":
                        self.assertEqual(word["text"], "II")
                        self.assertLess(report["character_coverage"], 1)
                        self.assertFalse(any(c.get("geometry_verification") for c in report["characters"]))
                        continue
                    self.assertEqual((word["start"], word["end"]), (6, 8))
                    self.assertEqual((word["text"], word["text_start"], word["text_end"]), ("III", 8, 11))
                    self.assertEqual(word["anchors"], [4, 12])
                    self.assertEqual(report["character_coverage"], 1)
                    self.assertEqual(report["coverage"], 1)
                    self.assertFalse(report["unplaced"])
                    chars = [c for c in report["characters"] if 8 <= c["text_start"] < 11]
                    self.assertEqual([c["box"] for c in chars],
                                     [[60, 62, 64, 82], [70, 62, 74, 82], [80, 62, 84, 82]])
                    self.assertEqual(chars[1]["original_box"], [70, 62, 84, 82])
                    for char in chars:
                        proof = char["geometry_verification"]
                        self.assertEqual(proof["reference_text_start"], 1)
                        self.assertEqual(proof["reference_box"], [25, 12, 29, 32])
                        self.assertEqual(proof["method"], "identical-confirmed-ink")

    def test_wrong_ink_or_missing_anchor_keeps_word_unplaced(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            detector = ("unused", ["-l", "eng", "--psm", "6"])
            for incorrect, transcript in ((True, "AIA\nOOO III WWW"),
                                          (False, "AIA\nIII WWW"),
                                          (False, "AIA\nOOO IIX WWW")):
                with self.subTest(incorrect=incorrect, transcript=transcript):
                    path, tsv, hocr = self.fixture(root, incorrect)
                    with patch("officertools.engine.ocr_geometry.latin._confirm_components", self.verify_reference):
                        report = write_outputs(path, root/"negative", transcript, tsv, 300,
                                               "hocr", hocr=hocr, detector=detector)
                    self.assertNotEqual(report["character_coverage"], 1)
                    self.assertFalse(any(word["text"] in ("III", "IIX") for word in report["matches"]))


if __name__ == "__main__":
    unittest.main()
