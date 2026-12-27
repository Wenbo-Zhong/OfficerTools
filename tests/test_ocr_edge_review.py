"""A connected pair must not prevent independent verification of a clean word end."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lxml import html
from PIL import Image

from officertools.engine import ocr_extra_review as latin, ocr_edge_review as edges
from officertools.engine.ocr_alignment import write_outputs
from officertools.engine.ocr_context_review import _reading


class EdgeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root/"type.png"
        self.gray = Image.new("L", (80, 34), 255)
        self.boxes = [[6+15*i, 7, 17+15*i, 26] for i in range(4)]
        for box in self.boxes:
            self.gray.paste(0, box)
        self.gray.paste(0, (46, 13, 52, 14))  # Join C to D, retaining clean A and B.
        self.gray.save(self.path)
        self.word = dict(text="ABCD", detected="ABCD", box=[6, 7, 62, 26], text_start=0, confidence=96)
        self.rows = [dict(text=char, detected=char, text_start=i, text_end=i+1, box=list(box),
                          confidence=98, word_index=0, reason="ambiguous")
                     for i, (char, box) in enumerate(zip("ABCD", self.boxes))]
        self.rows[0].pop("reason")
        self.rows[0]["selection_box"] = [6, 7, 21, 26]
        self.rows[1]["box"] = [18, 7, 37, 26]  # Raw hOCR overlaps its neighbour.
        self.models = (("first", "second"), "fixture", ["fast", "best"])

    @staticmethod
    def local(options):
        text = options.get("text", "AB")
        score = options.get("confidence", 96)
        shift = options.get("shift", 0)
        glyph = options.get("glyph", 97)
        cells = "".join(f'<span class="ocrx_cinfo" title="x_bboxes {10+15*i+shift} 10 '
                        f'{21+15*i} 29; x_conf {glyph}">{c}</span>' for i, c in enumerate(text))
        return html.fromstring(f'<div><span class="ocrx_word" title="x_wconf {score}">{cells}</span></div>')

    def verify(self, *, bad="second", local=None, word=None, enabled=True):
        report = {"characters": [deepcopy(self.rows[0])], "rejected_characters": deepcopy(self.rows[1:]),
                  "matches": [deepcopy(self.word)]}

        def words(gray, boxes, detector, *args, **kwargs):
            reply = dict(detected="ABCD", confidence=96)
            if detector == bad:
                reply.update(word or {})
            return [reply for _ in boxes]

        def windows(gray, items, detector):
            page = self.local((local or {}) if detector == bad else {})
            return [_reading(page, item) for item in items]

        with patch.object(latin, "_models", return_value=self.models), \
                patch.object(edges, "_crop_recognitions", side_effect=words), \
                patch.object(edges, "_read_windows", side_effect=windows):
            latin.review_latin(self.path, report, None, context_review=True, edge_review=enabled)
        return report

    def test_partial_prefix_confirmed_without_touching_the_join(self):
        old = self.verify(enabled=False)
        self.assertEqual(old["characters"], self.rows[:1])
        self.assertNotIn("edge_added", old["extra_review"])
        result = self.verify()
        self.assertEqual(result["characters"][0], self.rows[0])
        self.assertEqual(result["rejected_characters"], self.rows[2:])
        self.assertEqual(result["extra_review"]["edge_added"], 1)
        char = result["characters"][1]
        self.assertEqual((char["text"], char["box"], char["selection_box"]), ("B", self.boxes[1], self.boxes[1]))
        proof = char["geometry_verification"]
        self.assertEqual(proof["previous"]["box"], self.rows[1]["box"])
        self.assertEqual(proof["context"]["anchors"], [0])
        self.assertEqual(proof["context"]["side"], "prefix")
        self.assertEqual([r["detected"] for r in proof["readings"]], ["AB", "AB"])

    def test_full_word_and_substring_must_agree_for_both_models(self):
        for model in ("first", "second"):
            for case in (dict(word=dict(confidence=84.99)), dict(word=dict(detected="ABcD")),
                         dict(local=dict(text="Ab")), dict(local=dict(shift=1)),
                         dict(local=dict(glyph=94.99)), dict(local=dict(confidence=84.99))):
                with self.subTest(model=model, case=case):
                    result = self.verify(bad=model, **case)
                    self.assertEqual(result["characters"], self.rows[:1])
                    self.assertEqual(result["rejected_characters"], self.rows[1:])

    def test_competing_local_proposals_do_not_choose_a_winner(self):
        proposal = next(edges._windows(self.gray, self.word, self.rows, [self.rows[0]["selection_box"]]))
        with patch.object(edges, "_windows", return_value=[proposal, dict(proposal, side="suffix")]):
            report = self.verify()
        self.assertEqual(report["extra_review"]["edge_windows"], 2)
        self.assertEqual(report["extra_review"]["edge_added"], 0)
        self.assertEqual(report["characters"], self.rows[:1])
        self.assertEqual(report["rejected_characters"], self.rows[1:])

    def test_rejects_overlaps_dirty_ring_and_an_unconfirmed_anchor(self):
        original = deepcopy(self.rows)
        for key, value in (("confidence", 94.99), ("box", [6, 7, 18, 26]),
                           ("selection_box", [6, 7, 22, 26])):
            self.rows = deepcopy(original)
            self.rows[0][key] = value
            self.assertFalse(self.verify()["extra_review"]["edge_added"])
        self.rows = original
        self.gray.putpixel((5, 16), 0)
        self.gray.save(self.path)
        self.assertFalse(self.verify()["extra_review"]["edge_added"])

    def test_suffix_keeps_only_independent_glyphs_at_the_end(self):
        gray = self.gray.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        chars = deepcopy(self.rows)
        for char in chars:
            char["reason"] = "ambiguous"
        chars[-1].pop("reason")
        chars[1]["box"] = self.boxes[1]
        for char in chars:
            char["box"] = [value+12 if i % 2 == 0 else value for i, value in enumerate(char["box"])]
        word = dict(self.word, box=[18, 7, 74, 26])
        windows = list(edges._windows(gray, word, chars, [chars[-1]["box"]]))
        self.assertEqual(len(windows), 1)
        self.assertEqual((windows[0]["side"], windows[0]["text"], windows[0]["anchors"]), ("suffix", "CD", [1]))

    def test_edge_flag_alone_cannot_enable_character_review(self):
        tsv = ("level\tblock_num\tpar_num\tline_num\tleft\ttop\twidth\theight\tconf\ttext\n"
               "5\t1\t1\t1\t6\t7\t56\t19\t96\tABCD\n")
        hocr = '<span class="ocrx_word" title="bbox 6 7 62 26">ABCD</span>'
        with patch.object(latin, "review_latin") as review:
            for mode, extra in (("word", True), ("character", False)):
                result = write_outputs(self.path, self.root/"example", "ABCD", tsv, 300, "tsv",
                                       granularity=mode, hocr=hocr, detector=("dummy", ["-l", "eng", "--psm", "3"]),
                                       transcription_regions=[dict(text_start=0, text_end=4, line=[1, 1, 1])],
                                       extra_review=extra, edge_review=True)
                self.assertNotIn("extra_review", result)
            review.assert_not_called()
