"""Evidence required to alter a separate proofreading draft, never the OCR original."""
from contextlib import ExitStack
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import fitz
from PIL import Image

from officertools.catalog import TOOLS
from officertools.engine import ocr, ocr_alignment, ocr_english_review as review, vlm
from officertools.engine.common import Cancelled, Job


HEADER = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
RAW = "Check these werds"
READ = "Check these words"


def line(text, n=1, y=4, score=45, block=1, x=5):
    return "".join(f"5\t1\t{block}\t1\t{n}\t{i+1}\t{x+80*i}\t{y}\t60\t20\t"
                   f"{score if i == 2 else 96}\t{word}\n" for i, word in enumerate(text.split()))


def votes(text, confidence=95):
    return [{"detected": text, "confidence": confidence}]


class EnglishReviewTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.page = self.root/"input.png"
        Image.new("RGB", (500, 540), "white").save(self.page)
        self.job = Job("ocr-image", {"lang": "eng", "english-review": "1"}, self.root/"out")
        self.rec = self.stack.enter_context(patch.object(vlm, "Recognizer"))
        self.server = self.rec.return_value.__enter__.return_value
        self.server.runtime_summary = "Qwen 推理使用测试设备。"
        self.server.transcribe.return_value = READ
        self.models = self.stack.enter_context(patch.object(review, "_models", return_value=([1, 2], "v", [])))
        self.probe = self.stack.enter_context(patch.object(review, "_crop_recognitions", return_value=votes("words")))
        self.checker = review.EnglishReview(self.job, self.stack, ("tesseract", []))

    def check(self, text=RAW, rows=None):
        return self.checker.page(self.page, self.root/"work", text, HEADER+(rows if rows is not None else line(text)))

    def test_catalog_and_invalid_combinations(self):
        for tool in TOOLS:
            if tool.id in {"ocr-image", "ocr-pdf", "ocr-screen"}:
                field, = [f for f in tool.fields if f.key == "english-review"]
                self.assertEqual((field.kind, field.default), ("check", "0"))
        with self.assertRaisesRegex(ValueError, "带位置"):
            ocr.recognize(self.job, [], self.root, selected="qwen")
        self.job.opts.update({"lang": "fra", "qwen-transcription": "columns"})
        with self.assertRaisesRegex(ValueError, "eng"):
            ocr.recognize(self.job, [], self.root, selected="qwen")
        self.rec.assert_not_called()

    def test_no_low_english_no_start_and_ambiguous_geometry(self):
        cases = [line(RAW, score=80), line(RAW, score="nan"), line(RAW, y=531),
                 line(RAW)+line("Another row overlaps", 2, 23),
                 line("Check this 102"), line("Check 中文 text"), line("A B werds").replace("\t96\t", "\t75\t"),
                 line(RAW).replace("\t165\t", "\t350\t")]
        for rows in cases:
            with self.subTest(rows=rows):
                draft, report = self.check(rows=rows)
                self.assertEqual((draft, report["changes"]), (RAW, []))
        self.rec.assert_not_called()
        self.probe.assert_not_called()

    def test_keeps_line_breaks_indents_and_quotes_uses_one_session(self):
        original = '  Check\tthese  werds\n"Another line"\n'
        for _ in range(2):
            draft, report = self.check(original, line(RAW)+line('"Another line"', 2, 37))
            self.assertEqual(draft, original.replace("werds", "words"))
            self.assertEqual(report["original"], original)
            edit, = report["changes"]
            self.assertEqual(original[edit["text_start"]:edit["text_end"]], "werds")
            self.assertEqual(report["lines"][0]["words"][2]["box"], [165, 4, 225, 24])
        self.rec.assert_called_once()
        self.assertEqual(self.server.transcribe.call_count, 2)
        self.assertEqual(self.probe.call_count, 4)

    def test_no_change_when_readers_disagree_or_target_is_uncertain(self):
        for answer in ("", RAW, "Check these\nwords", "Check those words", "Check these wrong",
                       "Check these words 42", "Check these w0rds", "Check these WeRdS"):
            with self.subTest(answer=answer):
                self.server.transcribe.return_value = answer
                self.assertEqual(self.check()[0], RAW)
        self.server.transcribe.return_value = READ
        for readings in ((votes("words"), votes("words", 84.99)), (votes("Words"), votes("words")),
                         (votes("words"), votes("words", float("nan")))):
            self.probe.side_effect = readings
            self.assertEqual(self.check()[0], RAW)
        self.probe.side_effect = None
        self.assertEqual(self.check(RAW+"\n"+RAW, line(RAW))[0], RAW+"\n"+RAW)
        self.models.return_value = None
        draft, report = self.check()
        self.assertEqual((draft, report["reason"]), (RAW, "no-companion"))

    def test_model_failure_never_leaks_error_and_cancellation_propagates(self):
        self.server.transcribe.side_effect = Cancelled("cancel")
        with self.assertRaises(Cancelled):
            self.check()
        self.server.transcribe.side_effect = RuntimeError("private-token")
        for _ in range(2):
            draft, report = self.check()
            self.assertEqual(draft, RAW)
            self.assertNotIn("private-token", json.dumps(report))
            self.assertEqual(report["skipped"][0]["reason"], "qwen-unavailable")
        self.assertEqual(self.server.transcribe.call_count, 2)

    def test_limit_and_lowest_confidence_first(self):
        rows = "".join(line(RAW, i, i*28, 70-i) for i in range(1, 19))
        self.server.transcribe.return_value = RAW
        draft, report = self.check(RAW, rows)
        self.assertEqual(draft, RAW)
        self.assertEqual(self.server.transcribe.call_count, 16)
        self.assertEqual([r["line"][2] for r in report["lines"]], list(range(18, 2, -1)))
        self.assertEqual([r["reason"] for r in report["skipped"]], ["page-limit"]*2)

    def test_draft_never_changes_primary_text_or_pdf(self):
        self.job.opts["output"] = "both"

        def detector(args):
            base = Path(args[2])
            self.assertEqual(args.count("tsv"), 1)
            base.with_suffix(".txt").write_text(RAW+"\n", encoding="utf8")
            base.with_suffix(".tsv").write_text(HEADER+line(RAW), encoding="utf8")
            with fitz.open() as doc:
                doc.new_page().insert_text((20, 30), RAW)
                doc.save(base.with_suffix(".pdf"))

        with patch.object(ocr, "run_cmd", side_effect=detector), patch.object(ocr, "engine", return_value=("t", [])):
            result = ocr.recognize(self.job, [(self.page, "A"), (self.page, "B")], self.root, selected="tesseract")
        self.rec.return_value.__exit__.assert_called_once()
        self.assertIn("2 处", result.message)
        original = (self.job.outdir/"ocr.txt").read_text("utf8")
        self.assertEqual(original.count(RAW), 2)
        self.assertEqual((self.job.outdir/"ocr-reviewed.txt").read_text("utf8"), original.replace(RAW, READ))
        self.assertEqual(len(list(self.job.outdir.glob("*.review.json"))), 2)
        with fitz.open(self.job.outdir/"ocr_searchable.pdf") as doc:
            self.assertEqual([p.get_text().strip() for p in doc], [RAW, RAW])

    def test_region_alignment_uses_visual_order_and_never_another_column(self):
        records = HEADER+line("Used here", 2, 40)+line("First", 1, 4)+line("Next", 1, 4, block=2)
        text = "First Used here Next\nNext"
        regions = [dict(lines=[[1, 1, 1], [1, 1, 2]], text_start=0, text_end=20),
                   dict(lines=[[2, 1, 1]], text_start=21, text_end=25)]
        report = ocr_alignment.align(text, records, 500, 540, regions)
        self.assertEqual(report["transcription_source"], "qwen-measured-columns")
        self.assertEqual([m["text"] for m in report["matches"]], ["First", "Used", "here", "Next"])
        self.assertEqual(report["matches"][-1]["text_start"], 21)
        self.assertEqual(report["unplaced"][0]["text"], "Next")

    def test_auto_columns_uses_qwen_only_when_selected_and_preserves_the_reference(self):
        self.job.opts.update({"engine": "auto", "qwen-transcription": "columns",
                              "english-review": "0", "output": "text"})
        with patch.object(vlm, "model_files") as models, patch.object(ocr, "engine", return_value=("t", [])):
            self.assertEqual(ocr.select_engine(self.job), "qwen")
            models.assert_called_once()
            self.job.opts["qwen-transcription"] = "page"
            self.assertEqual(ocr.select_engine(self.job), "tesseract")
            self.job.opts["qwen-transcription"] = "columns"
            left = ["Check these words", "Keep the page", "Preserve each line"]
            right = ["Read this column", "Count all words", "Keep both versions"]
            rows = HEADER
            for i in range(3):
                rows += line(left[i], i+1, 35*i, 95)
                rows += line(right[i], i+1, 35*i, 95, block=2, x=255)
            self.server.transcribe.side_effect = [left[0], "\n".join(left), "\n".join(right)]
            with patch.object(ocr, "measured_layout", return_value=(rows, "", None)):
                result = ocr.recognize(self.job, [(self.page, "A")], self.root)
        self.assertEqual(self.server.transcribe.call_count, 3)
        self.assertEqual(next(p for p in result.files if p.name.endswith(".page.txt")).read_text("utf8"), left[0])
        merged = "\n".join(left)+"\n\n"+"\n".join(right)
        self.assertEqual(result.files[0].read_text("utf8"), "===== A =====\n"+merged)
        report = json.loads(next(p for p in result.files if p.name.endswith(".recognition.json")).read_bytes())
        self.assertEqual(report["transcript"], merged)
        self.assertEqual(len(report["regions"]), 2)
