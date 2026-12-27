"""Additional glyph evidence must never weaken or move the original placement."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw
from lxml import html

from officertools.engine import ocr_extra_review as review
from officertools.engine.ocr_alignment import write_outputs


class ExtraReviewTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.image = Image.new("L", (52, 26), 255)
        draw = ImageDraw.Draw(self.image)
        for a, b in ((4, 14), (16, 25), (28, 38)):
            draw.rectangle((a, 5, b-1, 20), fill=0)
        self.path = self.root/"letters.png"
        self.image.save(self.path)
        self.word = dict(box=[4, 5, 38, 21], detected="ABC", text="ABC", text_start=0,
                         text_end=3, confidence=96, line=[1, 1, 1])
        self.chars = [dict(box=[a, 5, b, 21], detected=ch, text=ch, text_start=i, text_end=i+1,
                           word_index=0, reason="first pass", confidence=99)
                      for i, (a, b, ch) in enumerate(((4, 18, "A"), (14, 25, "B"), (28, 38, "C")))]
        self.models = (("primary", "secondary"), "fixture", ["one", "two"])

    def run_review(self, *, failure=None, occupied=None, conflict=False, models=True):
        report = {"matches": [self.word], "characters": [], "rejected_characters": list(self.chars)}
        if occupied:
            report["characters"].append(dict(box=occupied, selection_box=occupied, word_index=7, text_start=6))
        if conflict:
            report["matches"].append(dict(self.word, text_start=4, text_end=7))
            report["rejected_characters"].extend(dict(c, text_start=c["text_start"]+4,
                                                      text_end=c["text_end"]+4, word_index=1) for c in self.chars)

        def read(_, boxes, model, folder, mode, language, padding):
            self.assertEqual((language, padding), ("eng", 10))
            expected = {4: "A", 16: "B", 28: "C"}
            rows = [dict(detected="ABC" if mode == 7 else expected[box[0]], confidence=97) for box in boxes]
            if failure and rows and (model, mode) == failure[:2]:
                rows[0].update(failure[2])
            return rows

        with patch.object(review, "_models", return_value=self.models if models else None), \
                patch.object(review, "_crop_recognitions", side_effect=read) as calls:
            review.review_latin(self.path, report, None)
        return report, calls

    def test_independent_islands_and_two_exact_reads(self):
        result, calls = self.run_review()
        self.assertEqual(result["rejected_characters"], [])
        self.assertEqual([c["box"] for c in result["characters"]],
                         [[4, 5, 14, 21], [16, 5, 25, 21], [28, 5, 38, 21]])
        self.assertEqual(result["extra_review"]["added_characters"], 3)
        self.assertEqual([(call.args[2], call.args[4]) for call in calls.call_args_list],
                         [("primary", 7), ("secondary", 7), ("primary", 10), ("secondary", 10)])
        for c in result["characters"]:
            self.assertEqual(c["geometry_verification"]["previous"]["reason"], "first pass")
            self.assertNotIn("reason", c)

    def test_word_or_glyph_disagreement_cannot_validate_an_unseen_character(self):
        for model in ("primary", "secondary"):
            for mode in (7, 10):
                for failure in (dict(confidence=84.99), dict(confidence=float("nan")),
                                dict(confidence=101), dict(detected="a" if mode == 10 else "Abc")):
                    with self.subTest(model=model, mode=mode, failure=failure):
                        result, _ = self.run_review(failure=(model, mode, failure))
                        text = "".join(c["text"] for c in result["characters"])
                        self.assertEqual(text, "" if mode == 7 else "BC")
                        self.assertEqual(result["rejected_characters"][0], self.chars[0])

    def test_refuses_clipped_foreground_or_competing_rectangles(self):
        self.assertEqual(self.run_review(conflict=True)[0]["characters"], [])
        result, _ = self.run_review(occupied=[8, 4, 18, 22])
        self.assertEqual([c["text_start"] for c in result["characters"]], [2, 6])
        for pixel in ((3, 9), (25, 8), (15, 3)):
            with self.subTest(pixel=pixel):
                dirty = self.image.copy()
                if pixel == (25, 8):
                    ImageDraw.Draw(dirty).line((24, 8, 28, 8), fill=0)
                else:
                    dirty.putpixel(pixel, 0)
                dirty.save(self.path)
                if pixel == (15, 3):  # Unrelated ink beyond the one-pixel safety ring.
                    self.assertEqual(len(self.run_review()[0]["characters"]), 3)
                else:
                    self.assertFalse(self.run_review()[1].called)

    def test_no_independent_model_or_incomplete_source_confidence_skips_work(self):
        self.assertFalse(self.run_review(models=False)[1].called)
        for score in (None, 94.99, float("nan"), 101):
            self.chars[0]["confidence"] = score
            self.assertFalse(self.run_review()[1].called)
        self.chars[0]["confidence"] = 99
        self.word["confidence"] = 84.99
        self.assertFalse(self.run_review()[1].called)

    def test_diagonal_contact_rejected_and_dotted_i_requires_a_separate_dot(self):
        mask = Image.new("L", (18, 13))
        draw = ImageDraw.Draw(mask)
        draw.rectangle((1, 1, 7, 6), fill=255)
        draw.rectangle((8, 7, 14, 11), fill=255)
        self.assertIsNone(review._islands(mask, "AB"))
        draw.rectangle((8, 7, 8, 11), fill=0)
        self.assertIsNone(review._islands(mask, "Ai"))
        draw.rectangle((9, 2, 11, 3), fill=255)
        self.assertEqual(review._islands(mask, "Ai"), [((1, 1, 8, 7), True), ((9, 2, 15, 12), True)])

    def test_identical_or_unverified_companion_is_not_independent(self):
        data, companion = self.root/"tessdata", self.root/"confirmation"
        data.mkdir()
        companion.mkdir()
        primary = data/"eng.traineddata"
        secondary = companion/"eng.traineddata"
        primary.write_bytes(b"primary")
        secondary.write_bytes(b"primary")
        metadata = {"version": "sample", "models": {"eng": {
            "bytes": 7, "sha256": hashlib.sha256(b"primary").hexdigest()}}}
        (companion/"MODELS.json").write_text(json.dumps(metadata), "utf-8")
        detector = "engine", ["-l", "chi_sim+eng", "--tessdata-dir", str(data)]
        self.assertIsNone(review._models(detector))
        primary.write_bytes(b"another")
        self.assertIsNotNone(review._models(detector))
        secondary.write_bytes(b"invalid")
        self.assertIsNone(review._models(detector))
        self.assertEqual(detector[1][1], "chi_sim+eng")

    def test_default_preserves_previous_selection_and_partial_word_stays_unpositioned(self):
        tsv = ("level\tblock_num\tpar_num\tline_num\tleft\ttop\twidth\theight\tconf\ttext\n"
               "5\t1\t1\t1\t4\t5\t34\t16\t96\tABC\n")
        hocr = ('<span class="ocr_line" title="bbox 4 5 38 21">'
                '<span class="ocrx_word" title="bbox 4 5 38 21">' + "".join(
                    '<span class="ocrx_cinfo" title="x_bboxes {}; x_conf 99">{}</span>'.format(
                        " ".join(map(str, c["box"])), c["text"]) for c in self.chars) + "</span></span>")

        def reject(_image, _report, rows, *_):
            for char in rows[:2]:
                char["geometry_rejection"] = "first pass"

        def export(fmt="hocr", **options):
            return write_outputs(self.path, self.root/"out", "ABC", tsv, 300, fmt, hocr=hocr,
                                 detector=("test", ["-l", "eng", "--psm", "3"]),
                                 transcription_regions=[dict(text_start=0, text_end=3, line=[1, 1, 1])], **options)

        def proof(_, boxes, model, _folder, mode, *args, **kwargs):
            return [dict(detected="ABC" if mode == 7 else ("A" if b[0] == 4 else "B"),
                         confidence=97 if mode == 7 or b[0] == 4 else 50) for b in boxes]

        with patch("officertools.engine.ocr_geometry.refine_latin", side_effect=reject), \
                patch.object(review, "_models", return_value=self.models) as models, \
                patch.object(review, "_crop_recognitions", side_effect=proof):
            old = export()
            self.assertNotIn("extra_review", old)
            self.assertNotIn("ocrx_word", (self.root/"out.hocr").read_text("utf-8"))
            self.assertNotIn("extra_review", export(granularity="word", extra_review=True))
            models.assert_not_called()
            new = export(extra_review=True)
            export(fmt="tsv", extra_review=True)
        self.assertEqual([c["text"] for c in old["characters"]], ["C"])
        self.assertEqual(old["characters"][0], new["characters"][-1])
        self.assertEqual([c["text"] for c in new["characters"]], ["A", "C"])
        self.assertEqual([c["text"] for c in new["unplaced_characters"]], ["B"])
        self.assertEqual([c["text"] for c in new["rejected_characters"]], ["B"])
        self.assertFalse(new["matches"][0]["positioned"])
        self.assertAlmostEqual(new["character_coverage"], 2/3)
        pieces = html.fromstring((self.root/"out.hocr").read_bytes()).find_class("ocrx_word")
        self.assertEqual([part.text_content() for part in pieces], ["A", "C"])
        self.assertEqual([part.get("data-text-start") for part in pieces], ["0", "2"])
        self.assertEqual([part.get("data-text-end") for part in pieces], ["1", "3"])
        self.assertEqual([part.get("data-partial") for part in pieces], ["true", "true"])
        self.assertEqual(len((self.root/"out.tsv").read_text("utf-8").splitlines()), 1)
