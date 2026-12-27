"""Measured Chinese paragraph breaks, with old glyph and selection signatures."""
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import fitz
from lxml import html
from PIL import Image, ImageDraw, ImageFont

from officertools.engine import ocr_vertical as vr
from officertools.engine.common import Job
from officertools.engine.dispatch import run
from officertools.engine.ocr_vertical_segments import paragraphs


STAGE = Path(os.environ.get("OFFICERTOOLS_OCR_STAGE", Path(__file__).resolve().parents[1]/".toolchain/release-ocr"))
HEADER = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"


def rows(records):
    text = HEADER
    for i, (x, y, value) in enumerate(records, 1):
        text += (f"4\t1\t1\t1\t{i}\t0\t{x}\t{y}\t30\t90\t-1\t\n"
                 f"5\t1\t1\t1\t{i}\t1\t{x}\t{y}\t30\t90\t97\t{value}\n")
    return text


def sample(three=False):
    font = ImageFont.truetype(io.BytesIO(fitz.Font("china-s").buffer), 68)
    if three:
        layout = [(450, 45, "中国"), (455, 445, "北京"), (450, 850, "上海"), (270, 45, "中国人民银行")]
    else:
        layout = [(450, 45, "中国人民银行"), (455, 844, "北京上海广州"),
                  (270, 45, "中华人民共和国"), (95, 45, "北京上海广州")]
    page = Image.new("RGB", (640, max(y+94*len(t)+50 for _, y, t in layout)), "white")
    draw = ImageDraw.Draw(page)
    for x, y, text in layout:
        for i, c in enumerate(text):
            draw.text((x, y+94*i), c, fill="black", font=font)
    return page


class SegmentTests(unittest.TestCase):
    def test_same_track_reads_top_down_in_either_direction(self):
        image = Image.new("L", (300, 600), 255)
        tsv = rows([(207, 390, "下段"), (205, 20, "上段"), (25, 10, "左列"), (208, 207, "中段")])
        for rtl, expected in ((True, ["上段", "中段", "下段", "左列"]),
                              (False, ["左列", "上段", "中段", "下段"])):
            ordered = vr.columns(tsv, image.size, rtl, image)
            self.assertEqual([c["text"] for c in ordered], expected)
            self.assertEqual([c["segment"] for c in ordered if "track" in c], [1, 2, 3])
            with self.assertRaisesRegex(ValueError, "字框"):
                paragraphs(image, [(c, []) for c in ordered])

    def test_ambiguous_native_lines_keep_failing_closed(self):
        image = Image.new("L", (300, 600), 255)
        upper = (100, 20, "上段")
        lower = (102, 240, "下段")
        for records in ([upper, (101, 90, "交叠")], [upper, (100, 130, "短间隔")],
                        [upper, (112, 200, "错位")], [upper, (105, 220, "中段"), (110, 390, "漂移")],
                        [upper, lower, (220, 10, "右上"), (220, 235, "右下")]):
            with self.subTest(records=records), self.assertRaises(ValueError):
                vr.columns(rows(records), image.size, True, image)
        image.putpixel((110, 165), 0)
        for source in (None, image):
            with self.assertRaises(ValueError):
                vr.columns(rows([upper, lower]), image.size, True, source)

    def test_merged_lines_require_matching_ink_and_no_shared_horizontal_gap(self):
        gray = Image.new("L", (260, 500), 255)
        reviewed = []
        for x in (175, 65):
            boxes = [[x, y, x+40, y+40] for y in (10, 66, 230, 286)]
            for b in boxes:
                gray.paste(0, b)
            reviewed.append((dict(box=[x, 10, x+40, 326], line=[1, 1, x], text="中文竖排"), boxes))
        ordered, metadata = paragraphs(gray, reviewed)
        self.assertEqual(ordered, reviewed)
        self.assertEqual(metadata["segmentation"], "shared-gap-kept-original-columns")
        one = reviewed[:1]
        result, info = paragraphs(gray, one)
        self.assertEqual([p["text"] for p, _ in result], ["中文", "竖排"])
        self.assertEqual([b for _, group in result for b in group], one[0][1])
        self.assertEqual(info["source_columns"], [one[0][0]])
        gray.putpixel((177, 160), 220)
        self.assertEqual(paragraphs(gray, one), (one, {}))
        self.assertEqual(paragraphs(gray, [(one[0][0], [])])[1], {})


@unittest.skipUnless((STAGE/"vendor/tesseract/vertical/chi_sim_vert.traineddata").is_file(),
                     "Chinese vertical model is not staged")
class RealSegmentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def recognize(self, source, output, order):
        pdf = source.suffix == ".pdf"
        opts = {"file" if pdf else "files": str(source), "output": output,
                "reading-order": order, "dpi": "300", "lang": "chi_sim"}
        with patch("officertools.engine.common.application_root", return_value=STAGE), \
                patch.dict(os.environ, {"PATH": "", "TESSDATA_PREFIX": "missing"}):
            result = run(Job("ocr-pdf" if pdf else "ocr-image", opts, self.root/(output+order)))
        report = json.loads(next(p for p in result.files if p.suffix == ".json").read_bytes())
        return report, result

    def test_three_columns_four_paragraphs_same_25_boxes_and_pdf_search(self):
        page = sample()
        path = self.root/"分段.png"
        page.save(path, dpi=(300, 300))
        right = ["中国人民银行", "北京上海广州"]
        left = ["中华人民共和国", "北京上海广州"]
        for order, expected in (("vertical-rtl", right+left), ("vertical-ltr", left[::-1]+right)):
            report, result = self.recognize(path, "both", order)
            self.assertEqual(report["transcript"].splitlines(), expected)
            self.assertIn("换行 1 处", result.message)
            self.assertEqual([c["text"] for c in report["columns"]], expected)
            self.assertEqual(len(report["characters"]), 25)
            self.assertEqual(report["source_columns"][0]["text"], "".join(right))
            self.assertEqual(next(p for p in result.files if p.suffix == ".txt").read_text("utf-8").splitlines()[1:],
                             expected)
            for c in report["characters"]:
                self.assertEqual(report["transcript"][c["text_start"]:c["text_end"]], c["text"])
                self.assertEqual(expected[c["column"]-1][c["number"]-1], c["text"])
            # Pre-change source job, sorted independently of the requested reading direction.
            data = sorted((c["text"], c["box"], c["selection_box"]) for c in report["characters"])
            self.assertEqual(hashlib.sha256(json.dumps(data, separators=(",", ":")).encode()).hexdigest(),
                             "bae0635bf34a72122bdc06909886fe5d106f3f885f0889e689ad0b8d6a5076ae")
            with fitz.open(next(p for p in result.files if p.suffix == ".pdf")) as doc:
                self.assertEqual(doc[0].get_text().splitlines(), expected)
                self.assertEqual(doc[0].get_pixmap(dpi=300).samples, page.tobytes())
                for phrase in expected:
                    self.assertTrue(doc[0].search_for(phrase))

    def test_pdf_with_three_paragraphs_in_one_column_exports_structured_lines(self):
        original = self.root/"sample.pdf"
        page = sample(three=True)
        buffer = io.BytesIO()
        page.save(buffer, "PNG")
        with fitz.open() as doc:
            p = doc.new_page(width=page.width*72/300, height=page.height*72/300)
            p.insert_image(p.rect, stream=buffer.getvalue())
            doc.save(original)
        expected = ["中国", "北京", "上海", "中国人民银行"]
        for fmt in ("tsv", "hocr"):
            report, result = self.recognize(original, fmt, "vertical-rtl")
            self.assertEqual(report["transcript"].splitlines(), expected)
            self.assertEqual(len(report["characters"]), 12)
            path = next(p for p in result.files if p.suffix == "."+fmt)
            if fmt == "tsv":
                with path.open(encoding="utf-8") as stream:
                    table = list(csv.DictReader(stream, delimiter="\t"))
                lines = ["".join(r["text"] for r in table if int(r["line_num"]) == i) for i in range(1, 5)]
            else:
                doc = html.fromstring(path.read_text("utf-8"))
                lines = [node.text_content() for node in doc.find_class("ocr_line")]
            self.assertEqual(lines, expected)

    def test_separate_detector_rows_still_require_real_horizontal_verification(self):
        # Inject only the column envelopes and their raw readings. PSM 5 may
        # otherwise merge this layout. The second detector sees real pixels.
        image = sample(three=True)
        path = self.root/"native.png"
        image.save(path, dpi=(300, 300))
        expected = ["中国", "北京", "上海", "中国人民银行"]
        entries = []
        for i, ((left, top, bottom), text) in enumerate(zip(
                [(440, 35, 244), (440, 435, 647), (440, 833, 1040), (260, 30, 620)], expected), 1):
            region = image.convert("L").crop((left, top, left+96, bottom))
            a, b, x, y = region.point(lambda p: 255 if p < 128 else 0).getbbox()
            fields = f"{left+a}\t{top+b}\t{x-a}\t{y-b}"
            entries.append(f"4\t1\t1\t1\t{i}\t0\t{fields}\t-1\t\n"
                           f"5\t1\t1\t1\t{i}\t1\t{fields}\t97\t{text}\n")
        detector_rows = HEADER+"".join(reversed(entries))
        actual_command = vr.run_cmd

        def detect(args):
            if args[args.index("--psm")+1] == "5":
                base = Path(args[2])
                base.with_suffix(".tsv").write_text(detector_rows, "utf-8")
                base.with_suffix(".txt").write_text("\n".join(expected[::-1]), "utf-8")
                return ""
            return actual_command(args)

        with patch.object(vr, "run_cmd", side_effect=detect):
            report, _ = self.recognize(path, "text", "vertical-rtl")
        self.assertEqual(report["raw_tsv"], detector_rows)
        self.assertEqual(report["segmentation"], "separate-detector-lines")
        self.assertEqual(report["transcript"].splitlines(), expected)
        self.assertEqual(len(report["characters"]), 12)
        self.assertEqual([row["line"][2] for row in report["columns"]], [1, 2, 3, 4])
