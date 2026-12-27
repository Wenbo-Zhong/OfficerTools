"""A local reading must reproduce complete connected ink and an unchanged neighbour."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lxml import html
from PIL import Image

from officertools.engine import ocr_context_review as context, ocr_extra_review as latin


class ContextReviewTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)/"page.png"
        self.image = Image.new("L", (62, 28), 255)
        self.boxes = [[5+13*i, 4, 15+13*i, 23] for i in range(4)]
        for box in self.boxes:
            self.image.paste(0, box)
        self.image.save(self.path)
        self.chars = [dict(text=c, detected=c, box=b, selection_box=list(b), text_start=i,
                           text_end=i+1, word_index=0, confidence=99)
                      for i, (c, b) in enumerate(zip("more", self.boxes))]
        self.word = dict(text="more", detected="more", box=[5, 4, 54, 23],
                         text_start=0, text_end=4, confidence=95)

    @staticmethod
    def page(text="mor", word_score=95, glyph_score=99, moved=0):
        cells = "".join(f'<span class="ocrx_cinfo" title="x_bboxes {10+13*i+moved} 10 '
                        f'{20+13*i} 29; x_conf {glyph_score}">{c}</span>'
                        for i, c in enumerate(text))
        return html.fromstring(f'<div><span class="ocrx_word" title="x_wconf {word_score}">{cells}</span></div>')

    def review(self, *, second=None, high=False, no_anchors=False, word_score=96):
        keep = [] if no_anchors else [self.chars[i] for i in (0, 2, 3)]
        rejected = [dict(c, reason="overlap") for c in self.chars if c not in keep]
        report = dict(characters=keep, rejected_characters=rejected, matches=[self.word])

        def crops(gray, boxes, model, root, mode, *args, **kwargs):
            if mode == 7:
                return [dict(detected="more", confidence=word_score) for _ in boxes]
            return [dict(detected="O", confidence=95 if high else 68) for _ in boxes]

        def windows(gray, items, model):
            page = self.page() if model == "first" or second is None else second
            return [context._reading(page, item) for item in items]

        with patch.object(latin, "_models", return_value=(("first", "second"), "test", ["a", "b"])), \
                patch.object(latin, "_crop_recognitions", side_effect=crops), \
                patch.object(context, "_read_windows", side_effect=windows):
            latin.review_latin(self.path, report, None, context_review=True)
        return report

    def test_one_deterministic_substring_preserves_anchors(self):
        result = self.review()
        self.assertEqual(result["extra_review"]["context_added"], 1)
        self.assertEqual(result["extra_review"]["added_characters"], 1)
        self.assertEqual(result["rejected_characters"], [])
        for i in (0, 2, 3):
            self.assertEqual(result["characters"][i], self.chars[i])
        char = result["characters"][1]
        self.assertEqual(char["box"], self.boxes[1])
        proof = char["geometry_verification"]
        self.assertEqual(proof["context"]["text"], "mor")
        self.assertEqual(proof["context"]["anchors"], [0, 2])
        self.assertEqual(proof["previous"]["reason"], "overlap")
        self.assertEqual([r["detected"] for r in proof["isolated"]], ["O", "O"])
        self.assertEqual([r["detected"] for r in proof["readings"]], ["mor", "mor"])

    def test_local_case_confidence_and_one_pixel_errors_remain_unplaced(self):
        for invalid in (dict(text="mOr"), dict(text="mos"), dict(word_score=84.99),
                        dict(glyph_score=94.99), dict(glyph_score=101), dict(moved=1)):
            with self.subTest(invalid=invalid):
                report = self.review(second=self.page(**invalid))
                self.assertEqual(report["extra_review"]["added_characters"], 0)
                self.assertEqual(report["rejected_characters"][0]["text"], "o")

    def test_no_anchor_competing_reads_or_ambiguous_ink(self):
        for options in (dict(high=True), dict(no_anchors=True), dict(word_score=84.99)):
            self.assertEqual(self.review(**options)["extra_review"]["added_characters"], 0)
        self.image.paste(0, (14, 7, 19, 8))
        self.image.save(self.path)
        self.assertEqual(self.review()["extra_review"]["added_characters"], 0)
