"""Column segmentation and transcript checks without an inference backend."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from PIL import Image

from officertools.engine.common import Cancelled, Job
from officertools.engine.ocr_columns import measured_columns, transcribe_columns


HEADER = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
LEFT = ['"Left words', "another long", "sample paragraph", "with numbers 12.50"]
RIGHT = ["Right column", "another long", "sentence with", "clear evidence"]


def block(number, x, y, lines, confidence=95):
    rows = []
    for index, line in enumerate(lines, 1):
        for j, word in enumerate(line.split(), 1):
            fields = (5, 1, number, 1, index, j, x+50*(j-1), y+24*(index-1), 44, 18, confidence, word)
            rows.append("\t".join(map(str, fields))+"\n")
    return "".join(rows)


def layout(left=LEFT, right=RIGHT):
    # Deliberately emit right before left and use literal quotes.
    return HEADER+block(8, 300, 100, right)+block(3, 40, 100, left)


class ColumnTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root/"source.png"
        Image.new("RGB", (500, 300), "white").save(self.path)
        self.job = Job("ocr-image", {"lang": "eng"}, self.root)
        self.model = Mock()

    def call(self, tsv, answers, page="another long"):
        self.model.transcribe.side_effect = answers
        return transcribe_columns(self.job, self.model, self.path, self.root/"result", tsv, page)

    def test_order_crops_and_offsets_preserve_header_footer_and_drop_cap(self):
        tsv = (layout()+block(9, 180, 230, ["Final caption"])+block(4, 40, 40, ["Page title"])
               +block(5, 40, 88, ["Opening text here"]))
        expected = ["Page title", "Opening text here\n"+"\n".join(LEFT), "\n".join(RIGHT), "Final caption"]
        images = []

        def infer(path, language):
            with Image.open(path) as crop:
                images.append(crop.size)
            self.assertEqual(language, "eng")
            return expected[len(images)-1]

        text, report = self.call(tsv, infer)
        self.assertEqual(text, "\n\n".join(expected))
        self.assertEqual(report["page_transcript"], "another long")
        self.assertEqual([r["role"] for r in report["regions"]], ["header", "column", "column", "footer"])
        self.assertEqual(report["regions"][1]["lines"], [[5, 1, 1]]+[[3, 1, i] for i in range(1, 5)])
        for index, region in enumerate(report["regions"]):
            self.assertEqual(text[region["text_start"]:region["text_end"]], expected[index])
            x, y, r, b = region["crop"]
            self.assertEqual(images[index], (r-x+16, b-y+16))
        self.assertEqual(report["regions"][1]["box"], [40, 88, 184, 190])
        self.assertEqual(report["regions"][1]["crop"], [28, 76, 196, 202])

    def test_uncertain_geometry_preserves_page_without_inference(self):
        cases = [HEADER, HEADER+block(2, 10, 20, LEFT), layout()+block(2, 150, 140, ["Middle text crosses here"]),
                 HEADER+block(2, 10, 20, LEFT)+block(4, 300, 150, RIGHT),
                 HEADER+block(2, 10, 20, LEFT)+block(4, 100, 20, RIGHT),
                 layout()+block(1, 499, 20, ["Outside page"]), layout()+block(1, 20, 20, ["Bad score"], "nan"),
                 layout()+"5\t1\t3\t1\t1\t5\t456\t100\t40\t18\t95\tRemote\n"]
        for tsv in cases:
            with self.subTest(tsv=tsv[:150]):
                text, report = self.call(tsv, [])
                self.assertEqual(text, "another long")
                self.assertIsNone(report["regions"])
                self.assertTrue(report["reason"])
        self.model.transcribe.assert_not_called()

    def test_failed_region_cannot_publish_partial_text_or_runtime_details(self):
        answer, report = self.call(layout(), ["\n".join(LEFT), RuntimeError("private-token")])
        self.assertEqual(answer, "another long")
        self.assertEqual(report["transcript"], report["page_transcript"])
        self.assertIsNone(report["regions"])
        self.assertIn("第 2 区", report["reason"])
        self.assertNotIn("private-token", str(report))

    def test_hyphenated_wrap_and_curly_quote_are_retained(self):
        rows = ['"Left tradi-', "tional words", "with more", "clear evidence"]
        result = "“Left traditional words with more clear evidence"
        text, report = self.call(layout(rows), [result, " ".join(RIGHT)], page='"Left tradi-\ntional words')
        self.assertTrue(text.startswith(result))
        self.assertEqual(report["regions"][0]["matched_anchors"], 7)

    def test_lost_content_wrong_numbers_and_hallucinations_expose_both_versions(self):
        original = " ".join(LEFT)
        for first, page in [("", "another long"), (original.replace("12.50", "12,50"), "another long"),
                            (" ".join(LEFT[2:]), "another long"),
                            (original+" invented text far from source", "another long"),
                            (original, "another long missing title"), (original, "another long 457")]:
            with self.subTest(first=first, page=page):
                answers = [first, " ".join(RIGHT)]
                text, report = self.call(layout(), answers, page)
                self.assertEqual(text, page)
                self.assertIsNone(report["regions"])
                self.assertEqual(report["column_transcript"], "\n\n".join(answers))
                self.assertEqual(len(report["candidate_regions"]), 2)
                self.assertTrue(report["reason"])

    def test_low_confidence_digits_and_punctuation_are_not_word_anchors(self):
        digits = ["12 34", "... 56", "!!! 78"]
        for tsv, output in [(layout(digits), " ".join(digits)),
                            (HEADER+block(3, 40, 100, LEFT, 45)+block(8, 300, 100, RIGHT), " ".join(LEFT))]:
            text, report = self.call(tsv, [output, " ".join(RIGHT)])
            self.assertEqual(text, "another long")
            self.assertIsNone(report["regions"])

    def test_wrong_language_and_cancellation_do_not_publish_partial_regions(self):
        self.job.opts["lang"] = "chi_sim+eng"
        self.assertIsNone(self.call(layout(), [])[1]["regions"])
        self.model.transcribe.assert_not_called()
        self.job.opts["lang"] = "en"

        def cancel(*args):
            self.job.cancel.set()
            return " ".join(LEFT)

        with self.assertRaises(Cancelled):
            self.call(layout(), cancel)
        self.assertEqual(self.model.transcribe.call_count, 1)

    def test_nearby_columns_stop_at_midpoint(self):
        regions = measured_columns(HEADER+block(1, 40, 80, LEFT)+block(2, 190, 80, RIGHT), 500, 300)
        self.assertEqual(regions[0]["crop"][2], 187)
        self.assertEqual(regions[1]["crop"][0], 187)

    def test_short_omission_or_invention_cannot_hide_in_a_long_column(self):
        rows = ["Early morning", "Before sunrise", "Below mountain", "Cedar forest",
                "Quiet stream", "Empty path", "Old village", "Green fields"]
        tsv = HEADER+block(1, 40, 60, rows)+block(2, 300, 60, RIGHT)
        for candidate, reason in [(rows[:4]+rows[5:], "漏掉"), (rows[:4]+["Wrong sentence"]+rows[4:], "新增")]:
            text, report = self.call(tsv, [" ".join(candidate), " ".join(RIGHT)])
            self.assertEqual(text, "another long")
            self.assertIn(reason, report["reason"])
            self.assertIsNone(report["regions"])

    def test_four_columns_read_original_pixels_left_to_right(self):
        columns = ["First", "Second", "Third", "Fourth"]
        rows = [[word+" chapter", "another long", "sample paragraph"] for word in columns]
        tsv = HEADER+"".join(block(4-i, 12+118*i, 100, rows[i]) for i in reversed(range(4)))
        with Image.new("RGB", (500, 300), "white") as image:
            for i in range(4):
                image.putpixel((22+118*i, 110), (10+i, 0, 0))
            image.save(self.path)
        seen = []

        def infer(path, _language):
            with Image.open(path) as crop:
                marks = [pixel[0] for pixel in crop.getdata() if pixel[1:] == (0, 0)]
                self.assertEqual(marks, [10+len(seen)])
                seen.append(marks[0])
            return " ".join(rows[len(seen)-1])

        text, report = self.call(tsv, infer)
        self.assertEqual(text, "\n\n".join(" ".join(row) for row in rows))
        self.assertEqual([r["lines"][0][0] for r in report["regions"]], [4, 3, 2, 1])
