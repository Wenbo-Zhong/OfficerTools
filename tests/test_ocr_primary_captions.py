"""Independent fixtures for out-of-order captions and terminal punctuation."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

from officertools.engine import ocr_layout
from officertools.engine.ocr_geometry import confirmation


class PrimaryCaptionTests(unittest.TestCase):
    primary = ("engine", ["-l", "eng", "--psm", "3"])
    second = ("companion", ["-l", "eng", "--psm", "3"])
    words = ("Northern", "BLUE", "Skies")
    transcript = "Other text\n  Northern\tBlue Skies  \r\nMore text"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "caption.png"
        image = Image.new("L", (230, 100), 255)
        for x, word in zip((2, 98, 160), self.words):
            ImageDraw.Draw(image).text((x, 10), word, fill=0)
        image.save(self.path)

    def layout(self, positions=((1, 10),)):
        tsv = ["level\tblock_num\tpar_num\tline_num\tleft\ttop\twidth\theight\tconf\ttext\n"]
        hocr = []
        for block, y in positions:
            hocr.append(f'<div class="ocr_line" title="bbox 2 {y} 210 {y+16}">')
            for x, word in zip((2, 98, 160), self.words):
                width = 10*len(word)
                tsv.append(f"5\t{block}\t1\t1\t{x}\t{y}\t{width}\t16\t0\t{word}\n")
                hocr.append(f'<span class="ocrx_word" title="bbox {x} {y} {x+width} {y+16}">')
                for index, char in enumerate(word):
                    a = x+10*index
                    hocr.append(f'<span class="ocrx_cinfo" title="x_bboxes {a} {y} {a+8} {y+16}; '
                                f'x_conf 99">{char}</span>')
                hocr.append("</span>")
            hocr.append("</div>")
        return "".join(tsv), "<div>"+"".join(hocr)+"</div>"

    def recover(self, *, transcript=None, layout=None, matches=(), last=None, companion=True):
        report = dict(transcript=transcript or self.transcript, width=230, height=100,
                      matches=list(matches), unplaced=[{"text": "Northern"}])
        readings = [dict(detected=w.lower(), confidence=85) for w in self.words for _ in range(2)]
        if last:
            readings[-1] = last
        model = (self.second, "v1") if companion else None
        with patch.object(ocr_layout, "_confirmation_detector", return_value=model), \
                patch.object(ocr_layout, "_crop_recognition", side_effect=readings) as read:
            ocr_layout.recover_primary_captions(self.path, report, *(layout or self.layout()), self.primary)
        self.assertEqual(report["matches"][:len(matches)], list(matches))
        return report["matches"][len(matches):], read.call_args_list

    def test_primary_crops_preserve_raw_evidence_and_transcript_offsets(self):
        rows, calls = self.recover()
        self.assertEqual([call.args[2] for call in calls], [self.primary, self.second]*3)
        self.assertTrue(all(call.args[4:] == (7, "eng") for call in calls))
        self.assertEqual([r["detected"] for r in rows], list(self.words))
        self.assertEqual([r["text"] for r in rows], ["Northern", "Blue", "Skies"])
        self.assertEqual([r["box"] for r in rows], [[2, 10, 82, 26], [98, 10, 138, 26], [160, 10, 210, 26]])
        for row in rows:
            self.assertEqual(row["text"], self.transcript[row["text_start"]:row["text_end"]])
            self.assertEqual(row["confidence"], 0)
            self.assertEqual([r["confidence"] for r in row["crop_readings"]], [85, 85])
            self.assertEqual(row["layout_source"], "tesseract-primary-isolated-line")

    def test_partial_or_ambiguous_evidence_places_nothing(self):
        tsv, hocr = self.layout()
        existing = dict(line=[2, 1, 1], box=[0, 60, 50, 80], text_start=0, text_end=5)
        for kwargs in (
            dict(companion=False),
            dict(transcript=self.transcript+"\nNorthern blue skies again"),
            dict(transcript="Intro Northern Blue Skies"),
            dict(layout=self.layout(((1, 10), (2, 55)))),
            dict(layout=(tsv+tsv.splitlines(True)[1].replace("5\t1\t1\t1", "5\t1\t1\t2"), hocr)),
            dict(layout=(tsv.replace("\t160\t", "\t201\t"), hocr)),
            dict(layout=(tsv.replace("\t0\tBLUE", "\tnan\tBLUE"), hocr)),
            dict(layout=(tsv, hocr.replace(">N<", ">M<"))),
            dict(layout=(tsv, hocr.replace("x_bboxes 2 10 10 26", "x_bboxes 210 60 220 75"))),
            dict(layout=(tsv, hocr.replace('</span><span class="ocrx_word"',
                                           '</span></div><div class="ocr_line"><span class="ocrx_word"'))),
            dict(layout=(tsv, hocr+hocr.replace(">N<", ">M<"))),
            dict(matches=[dict(existing, line=[1, 1, 1])]),
            dict(matches=[dict(existing, box=[97, 12, 100, 18])]),
            dict(matches=[dict(existing, text_start=15, text_end=17)]),
            dict(last=dict(detected="Sky", confidence=100)),
            *(dict(last=dict(detected="Skies", confidence=s)) for s in (84.99, 101, float("nan"))),
        ):
            with self.subTest(case=list(kwargs)):
                self.assertEqual(self.recover(**kwargs)[0], [])

    def test_sparse_fallback_does_not_choose_between_identical_image_lines(self):
        for positions in (((1, 10),), ((1, 10), (2, 55)), ((2, 55), (1, 10))):
            with self.subTest(positions=positions):
                report = dict(transcript=self.transcript, width=230, height=100, matches=[])
                tsv, hocr = self.layout(positions)
                ocr_layout.supplement_lines(report, "<div></div>", tsv.replace("\t0\t", "\t99\t"), hocr)
                self.assertEqual(len(report["matches"]), 3 if len(positions) == 1 else 0)


class PunctuationEvidenceTests(unittest.TestCase):
    def test_terminal_mark_keeps_strongest_exact_anchored_suffix(self):
        runs = [(x, 0, x+1, 8) for x in range(0, 10, 2)]
        for short, longer, spelling, winner in (
            (80, 93, "bcd.", "bcd."), (98, 93, "bcd.", "d."), (80, 99, "bad.", "d."),
            (79, 99, "bad.", None), (79, 101, "bcd.", None), (79, float("nan"), "bcd.", None),
        ):
            with self.subTest(short=short, longer=longer, spelling=spelling):
                letters = [dict(detected=c, confidence=95) for c in "abcd?"]
                suffixes = [dict(detected=s, confidence=v) for s, v in
                            (("d.", short), ("cd.", 50), (spelling, longer))]
                with patch.object(confirmation, "_crop_recognitions", return_value=letters), \
                        patch.object(confirmation, "_crop_recognition", side_effect=suffixes):
                    end = confirmation._confirm_components(
                        None, runs, "abcd.", None, None, "eng", context_length=4, modes=(7,), partial=True)[-1]
                if winner is None:
                    self.assertIsNone(end)
                else:
                    self.assertEqual((end["context"], end["anchor"], end["box"]), (winner, winner[:-1], runs[-1]))
