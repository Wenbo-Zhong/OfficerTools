"""Independent evidence requirements for isolated caption and header suffixes."""
from html import escape
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from officertools.engine import ocr_layout
from officertools.engine.ocr_alignment import measured_characters


class DisplayLineTests(unittest.TestCase):
    detector = ("local", ["-l", "eng", "--psm", "3"])
    companion = ("alternate", ["-l", "eng", "--psm", "3"])
    transcript = "Notes\n? G R E E N & G O L D  E D I T I O N  2 0 2 5\n"
    parts = ("GREEN", "&", "GOLD", "EDITION", "2025")

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/"header.png"
        image = Image.new("L", (256, 42), 255)
        pen = ImageDraw.Draw(image)
        tsv = ["level\tblock_num\tpar_num\tline_num\tleft\ttop\twidth\theight\tconf\ttext\n"]
        page = ['<div class="ocr_header">']
        self.boxes = []
        for left, word, score in ((2, "x", 99), (21, "GREEN&GOLD", 75), (130, "EDITION", 95), (211, "2025", 92)):
            width = 10*len(word)-4
            tsv.append(f"5\t1\t1\t1\t{left}\t10\t{width}\t12\t{score}\t{word}\n")
            page.append(f'<span class="ocrx_word" title="bbox {left} 10 {left+width} 22">')
            for index, char in enumerate(word):
                a = left + index*10
                pen.rectangle((a, 11, a+5, 20), fill=0)
                pen.line((a+2, 10, a+2, 21), fill=0)
                page.append(f'<span class="ocrx_cinfo" title="x_bboxes {a} 10 {a+6} 22; x_conf 96">'
                            f'{escape(char)}</span>')
                if left != 2:
                    self.boxes.append([a, 10, a+6, 22])
            page.append("</span>")
        self.tsv = "".join(tsv)
        self.hocr = "".join(page)+"</div>"
        image.save(self.path)

    def recover(self, *, text=None, tsv=None, hocr=None, companion=True, existing=(), change=None):
        report = dict(transcript=text or self.transcript, width=256, height=42, unplaced=[{}],
                      matches=list(existing))
        readings = [dict(detected=part, confidence=96) for part in self.parts for _ in range(2)]
        if change:
            index, value = change
            readings[index].update(value)
        model = (self.companion, "confirmed") if companion else None
        with patch.object(ocr_layout, "_confirmation_detector", return_value=model), \
                patch.object(ocr_layout, "_crop_recognition", side_effect=readings) as calls:
            ocr_layout.recover_display_lines(self.path, report, tsv or self.tsv, hocr or self.hocr, self.detector)
        self.assertEqual(report["matches"][:len(existing)], list(existing))
        return report, calls

    def test_exact_original_offsets_and_boxes_with_an_unreadable_prefix(self):
        report, calls = self.recover()
        self.assertEqual([c.args[2] for c in calls.call_args_list], [self.detector, self.companion]*5)
        self.assertEqual([m["detected"] for m in report["matches"]], ["GREEN&GOLD", "EDITION", "2025"])
        self.assertEqual([m["text"] for m in report["matches"]],
                         ["G R E E N & G O L D", "E D I T I O N", "2 0 2 5"])
        measured_characters(report, self.hocr)
        self.assertEqual([c["box"] for c in report["characters"]], self.boxes)
        self.assertEqual([c["text_start"] for c in report["characters"]],
                         [i for i, c in enumerate(self.transcript) if i >= 8 and not c.isspace()])
        self.assertIn("?", [c["text"] for c in report["unplaced_characters"]])

    def test_ambiguous_or_incomplete_evidence_is_not_accepted(self):
        for kwargs in (
            dict(companion=False), dict(text=self.transcript*2), dict(text=self.transcript.rstrip()+" EXTRA"),
            dict(text=self.transcript.replace(" & ", " # ")), dict(text=self.transcript.replace(" I ", "\nI ")),
            dict(hocr=self.hocr*2), dict(hocr=self.hocr.replace("ocr_header", "ocr_line")),
            dict(hocr=self.hocr.replace("x_bboxes 21 10 27", "x_bboxes 21 10 28")),
            dict(hocr=self.hocr.replace("x_conf 96", "x_conf 94.99")),
            dict(tsv=self.tsv.replace("\t92\t", "\tnan\t")),
            dict(tsv=self.tsv.replace("\t92\t", "\t84\t")),
            dict(existing=[dict(text_start=0, text_end=2, box=[100, 8, 125, 15], line=[3, 2, 2])]),
            dict(existing=[dict(text_start=9, text_end=12, box=[0, 31, 50, 40], line=[3, 2, 2])]),
            dict(change=(3, dict(detected="G"))), dict(change=(5, dict(confidence=89.99))),
            *(dict(change=(-1, dict(confidence=c))) for c in (84.99, 101, float("nan"))),
        ):
            with self.subTest(case=list(kwargs)):
                self.assertEqual(self.recover(**kwargs)[0]["matches"], kwargs.get("existing", []))

    def test_one_connected_stroke_invalidates_the_run(self):
        with Image.open(self.path) as source:
            image = source.copy()
        ImageDraw.Draw(image).line((22, 13, 33, 13), fill=0)
        image.save(self.path)
        self.assertEqual(self.recover()[0]["matches"], [])
