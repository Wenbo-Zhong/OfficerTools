import csv
import io
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

from officertools.catalog import TOOLS
from officertools.engine import ocr, ocr_alignment, ocr_lines, vlm
from officertools.engine.common import Cancelled, Job
from officertools.engine.pdf import _cjk_font


def layout(records):
    stream = io.StringIO()
    writer = csv.writer(stream, delimiter="\t")
    writer.writerow(["level", "page_num", "block_num", "par_num", "line_num", "word_num",
                     "left", "top", "width", "height", "conf", "text"])
    writer.writerows(records)
    return stream.getvalue()


class QwenLineTests(unittest.TestCase):
    def test_detector_order_columns_and_word_bounds_are_preserved(self):
        tsv = layout([[4, 1, 1, 1, 1, 0, 120, 10, 60, 20, -1, ""],
                      [5, 1, 1, 1, 1, 1, 120, 8, 60, 22, 90, "RIGHT"],
                      [4, 1, 2, 1, 1, 0, 10, 10, 60, 20, -1, ""],
                      [5, 1, 2, 1, 1, 1, 10, 10, 60, 20, 90, "LEFT"],
                      [5, 1, 2, 1, 2, 1, 10, 32, 60, 20, 90, "BELOW"]])
        rows = ocr_lines.measured_rows(tsv, 200, 100)
        self.assertEqual([row["line"] for row in rows], [[1, 1, 1], [2, 1, 1], [2, 1, 2]])
        self.assertEqual(rows[0]["box"], [120, 8, 180, 30])
        self.assertLessEqual(rows[1]["crop"][3], rows[2]["box"][1])
        self.assertGreaterEqual(rows[2]["crop"][1], rows[1]["box"][3])

    def test_missing_invalid_or_overlapping_lines_fail_without_guessed_crops(self):
        cases = [layout([]),
                 layout([[5, 1, 1, 1, 1, 1, -1, 10, 50, 20, 90, "BAD"]]),
                 layout([[5, 1, 1, 1, 1, 1, 10, 10, 60, 20, 90, "FIRST"],
                         [5, 1, 1, 1, 2, 1, 20, 20, 60, 20, 90, "SECOND"]])]
        for tsv in cases:
            with self.subTest(tsv=tsv), self.assertRaisesRegex(RuntimeError, "整页识别"):
                ocr_lines.measured_rows(tsv, 200, 100)
        merged_columns = layout([[5, 1, 1, 1, 1, 1, 10, 10, 60, 20, 90, "LEFT"],
                                 [5, 1, 1, 1, 1, 2, 600, 10, 60, 20, 90, "RIGHT"]])
        with self.assertRaisesRegex(RuntimeError, "多栏"):
            ocr_lines.measured_rows(merged_columns, 700, 100)

    def test_identical_rows_cannot_borrow_coordinates_from_another_line(self):
        tsv = layout([[5, 1, 1, 1, 1, 1, 10, 10, 60, 20, 90, "SAME"],
                      [5, 1, 1, 1, 2, 1, 10, 50, 60, 20, 90, "SAME"]])
        # The first crop contains an extra model word; the second must remain
        # grounded to its own measured row even with repeated detector text.
        text = "SAME EXTRA\nSAME"
        regions = [{"line": [1, 1, 1], "text_start": 0, "text_end": 10},
                   {"line": [1, 1, 2], "text_start": 11, "text_end": 15}]
        report = ocr_alignment.align(text, tsv, 200, 100, regions=regions)
        self.assertEqual([(row["text"], row["box"][1]) for row in report["matches"]],
                         [("SAME", 10), ("SAME", 50)])
        self.assertEqual([row["text"] for row in report["unplaced"]], ["EXTRA"])

    def test_real_layout_outputs_keep_full_page_reference_and_line_transcript(self):
        stage = Path(os.environ.get("OFFICERTOOLS_OCR_STAGE",
                                    str(Path(__file__).resolve().parents[1]/".toolchain/test-ocr")))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            image = root/"source.png"
            canvas = Image.new("RGB", (700, 220), "white")
            draw = ImageDraw.Draw(canvas)
            for y, text in [(25, "FIRST LINE 123"), (120, "SECOND LINE 456")]:
                draw.text((30, y), text, font=_cjk_font(36), fill="black")
            canvas.save(image)
            for output in ("text", "both", "hocr", "tsv"):
                with self.subTest(output=output):
                    destination = root/output
                    options = {"lang": "auto", "layout-lang": "eng", "psm": "6",
                               "qwen-transcription": "lines", "output": output}
                    with patch("officertools.engine.common.application_root", return_value=stage), \
                            patch.object(vlm, "Recognizer") as recognizer:
                        recognizer.return_value.__enter__.return_value.transcribe.side_effect = [
                            "FIRST LINE 123\nSECOND LINE 456\nPAGE ONLY",
                            "FIRST LINE 123", "SECOND LINE 456"]
                        result = ocr.recognize(Job("ocr-image", options, destination),
                                               [(image, "source")], destination, selected="qwen")
                    self.assertIn("FIRST LINE 123\nSECOND LINE 456", result.files[0].read_text("utf-8"))
                    report = json.loads(next(path for path in result.files if path.name.endswith(
                        ".recognition.json")).read_text("utf-8"))
                    self.assertIn("PAGE ONLY", report["page_transcript"])
                    reference = next(path for path in result.files if path.name.endswith(".page.txt"))
                    self.assertEqual(reference.read_text("utf-8"), report["page_transcript"])
                    self.assertEqual(len(report["lines"]), 2)
                    self.assertTrue(report["page_line_differences"])
                    if output != "text":
                        alignment = json.loads(next(path for path in result.files if path.name.endswith(
                            ".alignment.json")).read_text("utf-8"))
                        self.assertEqual(alignment["transcript"], report["transcript"])
                        self.assertEqual(alignment["transcription_source"], "qwen-measured-lines")
                        self.assertEqual(len(alignment["characters"]), 25)
                    self.assertIn("整页参考正文", result.message)

    def test_cancel_or_empty_line_does_not_publish_partial_transcript(self):
        tsv = layout([[5, 1, 1, 1, 1, 1, 10, 10, 60, 20, 90, "FIRST"],
                      [5, 1, 1, 1, 2, 1, 10, 50, 60, 20, 90, "SECOND"]])
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            image = root/"source.png"
            Image.new("RGB", (200, 100), "white").save(image)
            for cancel in (True, False):
                destination = root/str(cancel)
                event = threading.Event()
                def transcribe(path, language):
                    if cancel:
                        event.set()
                    return "FIRST" if cancel else ""
                options = {"qwen-transcription": "lines", "output": "text"}
                with patch.object(ocr, "engine", return_value=("detector", [])), \
                        patch.object(ocr, "measured_layout", return_value=(tsv, "", None)), \
                        patch.object(vlm, "Recognizer") as recognizer:
                    instance = recognizer.return_value.__enter__.return_value
                    count = [0]
                    def response(path, language):
                        count[0] += 1
                        return "PAGE" if count[0] == 1 else transcribe(path, language)
                    instance.transcribe.side_effect = response
                    error = Cancelled if cancel else RuntimeError
                    with self.assertRaises(error):
                        ocr.recognize(Job("ocr-image", options, destination, cancel=event),
                                      [(image, "source")], destination, selected="qwen")
                    recognizer.return_value.__exit__.assert_called_once()
                self.assertFalse(list(destination.glob("*.json")))
                self.assertFalse((destination/"ocr.txt").exists())

    def test_missing_line_model_and_default_page_text_behavior(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            image = root/"source.png"
            Image.new("RGB", (100, 100), "white").save(image)
            with patch.object(ocr, "engine", side_effect=ocr.MissingLanguage("missing")), \
                    patch.object(vlm, "Recognizer") as recognizer:
                with self.assertRaisesRegex(ocr.MissingLanguage, "逐行识别"):
                    ocr.recognize(Job("ocr-image", {"qwen-transcription": "lines"}, root/"lines"),
                                  [(image, "source")], root, selected="qwen")
                recognizer.assert_not_called()
                recognizer.return_value.__enter__.return_value.transcribe.return_value = "PAGE"
                result = ocr.recognize(Job("ocr-image", {}, root/"page"),
                                       [(image, "source")], root, selected="qwen")
                self.assertIn("PAGE", result.files[0].read_text("utf-8"))
                self.assertEqual(recognizer.return_value.__enter__.return_value.transcribe.call_count, 1)
            for tool in TOOLS:
                if tool.id.startswith("ocr-"):
                    field = next(field for field in tool.fields if field.key == "qwen-transcription")
                    self.assertEqual(field.default, "page")


if __name__ == "__main__":
    unittest.main()
