import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fitz
from PIL import Image

from officertools.engine import ocr
from officertools.engine.common import Job, find_tool
from officertools.engine.ocr_alignment import write_outputs
from officertools.engine.ocr_alignment import align, measured_characters
from officertools.engine.ocr_layout import recover_detached_blocks, recover_quoted_words, supplement_lines


class DetachedLayoutTests(unittest.TestCase):
    def test_spaced_heading_requires_unique_source_and_separate_measured_glyphs(self):
        text = "d a t e l i n e\n\nThe article begins here."
        tsv = ("level\tblock_num\tpar_num\tline_num\tleft\ttop\twidth\theight\tconf\ttext\n"
               "5\t1\t1\t1\t0\t10\t96\t20\t87\tdateline\n")
        boxes = [[i*12, 10, i*12+7, 30] for i in range(8)]
        glyphs = "".join(f'<span class="ocrx_cinfo" title="x_bboxes {" ".join(map(str, box))}; '
                         f'x_conf 99">{char}</span>' for char, box in zip("dateline", boxes))
        hocr = ('<div class="ocr_line" title="bbox 0 10 96 30">'
                '<span class="ocrx_word" title="bbox 0 10 96 30">' + glyphs + '</span></div>')
        for transcript, proof, layout, expected in (
                (text, hocr, tsv, 8),
                (text+"\nThe dateline was repeated.", hocr, tsv, 0),
                (text, hocr.replace("12 10 19", "5 10 19"), tsv, 0),
                (text, hocr.replace("x_conf 99", "x_conf 94", 1), tsv, 0),
                (text, hocr, tsv+"5\t2\t1\t1\t0\t10\t96\t20\t87\tdateline\n", 0)):
            with self.subTest(transcript=transcript, proof=proof, layout=layout):
                report = {"transcript": transcript, "matches": [], "width": 200, "height": 100}
                combined = supplement_lines(report, "<div></div>", layout, proof)
                measured_characters(report, combined)
                self.assertEqual(len(report["characters"]), expected)
                if expected:
                    self.assertEqual([(c["text_start"], c["text"], c["box"]) for c in report["characters"]],
                                     [(i*2, char, box) for i, (char, box) in enumerate(zip("dateline", boxes))])

    def test_lower_word_confidence_needs_separate_confident_glyphs_and_three_anchors(self):
        text = '"I\'ve never forgotten that'
        words = ("“I’ve", "never", "forgotten", "that")
        header = "level\tblock_num\tpar_num\tline_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        tsv = header + "".join(f"5\t1\t1\t1\t{i*60}\t10\t45\t10\t{74 if i == 0 else 96}\t{word}\n"
                               for i, word in enumerate(words))
        glyphs = "".join(f'<span class="ocrx_cinfo" title="x_bboxes {i*8} 10 {i*8+7} 20; '
                         f'x_conf 99">{char}</span>' for i, char in enumerate(words[0]))
        hocr = '<div class="ocrx_word" title="bbox 0 10 45 20">' + glyphs + '</div>'
        for proof, anchors, expected in ((hocr, 3, 1), (None, 3, 0),
                                          (hocr.replace("8 10 15", "6 10 15"), 3, 0),
                                          (hocr.replace("x_conf 99", "x_conf 94", 1), 3, 0),
                                          (hocr, 2, 0)):
            with self.subTest(proof=proof, anchors=anchors):
                report = align(text, tsv, 240, 50)
                report["matches"] = [m for m in report["matches"] if m["box"][0]][:anchors]
                recover_quoted_words(report, tsv, proof)
                self.assertEqual(report.get("layout_quoted_words", 0), expected)
                if expected:
                    self.assertEqual(report["matches"][-1]["text"], text[:5])

    def test_quoted_word_requires_a_unique_intact_line_with_two_existing_anchors(self):
        text = '"It\'s time to go'
        header = "level\tblock_num\tpar_num\tline_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        tsv = header + "".join(f"5\t1\t1\t1\t{i*30}\t10\t25\t10\t96\t{word}\n"
                               for i, word in enumerate(("“It’s", "time", "to", "go")))
        for transcript, expected in ((text, 1), (text + "\n" + text, 0),
                                     ('"I’ll time to go', 0), ('"Iｔ\'s time to go', 0)):
            with self.subTest(transcript=transcript):
                report = align(transcript, tsv, 200, 50)
                report["matches"] = [m for m in report["matches"] if m["box"][0] != 0]
                before = list(report["matches"])
                recover_quoted_words(report, tsv)
                self.assertEqual(report["matches"][:len(before)], before)
                self.assertEqual(len(report["matches"]) - len(before), expected)
                if expected:
                    self.assertEqual(report["matches"][-1]["text"], text[:5])
                    self.assertEqual(report["matches"][-1]["box"], [0, 10, 25, 20])

    def test_reordered_caption_requires_unique_complete_rows(self):
        header = "level\tblock_num\tpar_num\tline_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        caption = "STONE ROOFS\nABOVE THE\nOLD HARBOR"
        body = "The harbor was built before the coastal road and the town grew around it."
        rows = []
        for block, lines, y in ((1, (caption.replace("STONE", "ST0NE").splitlines()), 72),
                                (2, [body], 15)):
            for line, words in enumerate(lines, 1):
                for index, word in enumerate(words.split()):
                    rows.append(f"5\t{block}\t1\t{line}\t{index*30}\t{y+line*15}\t25\t10\t96\t{word}\n")
        tsv = header + "".join(rows)
        def measure(text, layout=tsv):
            report = align(text, layout, 600, 140)
            before = [dict(row) for row in report["matches"]]
            recover_detached_blocks(report, layout)
            self.assertEqual(report["matches"][:len(before)], before)
            return [row for row in report["matches"] if row.get("layout_source") == "tesseract-unique-detached-block"]

        text = body + "\n" + caption
        exact = tsv.replace("ST0NE", "STONE")
        self.assertEqual([row["text"] for row in measure(text, exact)], caption.split())
        self.assertFalse(measure(text))
        self.assertFalse(measure(text + "\n" + caption, exact))


class RealSupplementalLayoutTests(unittest.TestCase):
    @unittest.skipUnless(find_tool(["tesseract"]), "Tesseract unavailable")
    def test_four_columns_recover_missing_lines_without_moving_existing_characters(self):
        fixtures = Path(__file__).resolve().parent/"fixtures/ocr_official"
        metadata = json.loads((fixtures/"source.json").read_text())
        for name in ("8071_093.3B.tif", "8071_093.3B.txt"):
            self.assertEqual(hashlib.sha256((fixtures/name).read_bytes()).hexdigest(),
                             metadata["files"][name]["sha256"])
        text = (fixtures/"8071_093.3B.txt").read_text()
        stage = Path(os.environ.get("OFFICERTOOLS_OCR_STAGE",
                                    str(Path(__file__).resolve().parents[1]/".toolchain/test-ocr")))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            path = root/"page.png"
            with Image.open(fixtures/"8071_093.3B.tif") as original:
                pixels = original.convert("RGB")
                pixels.save(path)
            with patch("officertools.engine.common.application_root", return_value=stage):
                detector = ocr.engine(Job("ocr-image", {"lang": "eng", "psm": "3"}, root))
                tsv, hocr, _ = ocr.measured_layout(path, root/"primary", detector, 300)
                with patch("officertools.engine.ocr_layout.recover_layout", side_effect=lambda p, r, h, d, dpi: h):
                    before = write_outputs(path, root/"before", text, tsv, 300, "hocr",
                                           hocr=hocr, detector=detector)
                after = write_outputs(path, root/"after", text, tsv, 300, "both",
                                      hocr=hocr, detector=detector)
            old = {char["text_start"]: (char["text"], char["box"]) for char in before["characters"]}
            new = {char["text_start"]: (char["text"], char["box"]) for char in after["characters"]}
            # Complete-word recovery may confirm additional primary glyphs.
            # Preserve the established coverage floor, every primary box and
            # the exact 70-glyph contribution from measured supplemental rows.
            self.assertGreaterEqual(len(old), 2682)
            self.assertTrue(all(new.get(offset) == value for offset, value in old.items()))
            self.assertGreaterEqual(len(new), 2752)
            self.assertEqual(len(new)-len(old), 70)
            for offset, bounds, context in (
                    (894, [1465, 828, 1473, 842], "rp.,"),
                    (1358, [2164, 182, 2177, 203], "hows"),
                    (1424, [2023, 285, 2030, 299], "ust,")):
                char = next(char for char in after["characters"] if char["text_start"] == offset)
                self.assertEqual(char["box"], bounds)
                self.assertEqual(char["geometry_verification"]["context"], context)
                self.assertGreaterEqual(char["geometry_verification"]["confidence"], 80)
                self.assertTrue(char["geometry_verification"]["anchor"])
            self.assertEqual(after["layout_supplement"]["mode"], 11)
            self.assertEqual(after["layout_supplement"]["added_words"], 21)
            self.assertTrue(all(char["text_start"] in new for char in after["characters"]))
            self.assertEqual(after["transcript"], before["transcript"])
            ordered = sorted(after["characters"], key=lambda char: char["box"][0])
            for index, left in enumerate(ordered):
                a = left["box"]
                for right in ordered[index+1:]:
                    b = right["box"]
                    if b[0] >= a[2]:
                        break
                    self.assertFalse(max(a[1], b[1]) < min(a[3], b[3]))
            with fitz.open(root/"after.pdf") as document:
                restored = document[0].get_pixmap(dpi=300, alpha=False)
                self.assertEqual((restored.width, restored.height), pixels.size)
                self.assertEqual(restored.samples, pixels.tobytes())
                compact = lambda value: "".join(value.split())
                self.assertEqual(compact(document[0].get_text()),
                                 compact("".join(char["text"] for char in after["characters"])))
            self.assertEqual(hashlib.sha256((fixtures/"8071_093.3B.tif").read_bytes()).hexdigest(),
                             metadata["files"]["8071_093.3B.tif"]["sha256"])

    @unittest.skipUnless(find_tool(["tesseract"]), "Tesseract unavailable")
    def test_repeated_real_lines_cannot_be_assigned_to_one_of_two_transcripts(self):
        fixtures = Path(__file__).resolve().parent/"fixtures/ocr_official"
        stage = Path(os.environ.get("OFFICERTOOLS_OCR_STAGE",
                                    str(Path(__file__).resolve().parents[1]/".toolchain/test-ocr")))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            path = root/"page.png"
            with Image.open(fixtures/"8071_093.3B.tif") as image:
                image.convert("RGB").save(path)
                width, height = image.size
            with patch("officertools.engine.common.application_root", return_value=stage):
                detector = ocr.engine(Job("ocr-image", {"lang": "eng", "psm": "11"}, root))
                tsv, hocr, _ = ocr.measured_layout(path, root/"sparse", detector, 300)
            text = (fixtures/"8071_093.3B.txt").read_text()
            report = {"transcript": text+"\n"+text, "matches": [], "width": width, "height": height}
            self.assertEqual(supplement_lines(report, "<div></div>", tsv, hocr), "<div></div>")
            self.assertEqual(report["matches"], [])
            self.assertNotIn("layout_supplement", report)


if __name__ == "__main__":
    unittest.main()
