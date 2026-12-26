import json
import os
import tempfile
import unittest
import re
from pathlib import Path
from unittest.mock import patch

import fitz
from PIL import Image, ImageDraw, ImageFont, ImageOps
from lxml import html as html_parser

from officertools.engine import ocr
from officertools.engine.common import Job, find_tool, run_cmd
from officertools.engine.ocr_alignment import align, character_pdf, measured_characters, write_outputs
from officertools.engine.pdf import _cjk_font


class AlignmentTests(unittest.TestCase):
    def test_pdf_glyph_reuse_preserves_repeated_and_mixed_text_positions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image, result = root / "color.png", root / "text.pdf"
            pixels = Image.new("RGB", (480, 160), (10, 30, 40))
            pixels.save(image)
            text = "中AéA中é"
            boxes = [[10+i*30, 20, 35+i*30, 49+i%2*5] for i in range(len(text))]
            character_pdf(image, result, {"width": 480, "height": 160, "characters": [
                {"text": char, "selection_box": box} for char, box in zip(text, boxes)]}, 144)
            with fitz.open(result) as pdf:
                page = pdf[0]
                extracted = [char for block in page.get_text("rawdict", flags=fitz.TEXTFLAGS_RAWDICT
                             & ~fitz.TEXT_PRESERVE_IMAGES)["blocks"]
                             for line in block["lines"] for span in line["spans"] for char in span["chars"]
                             if not char["c"].isspace()]
                self.assertEqual("".join(char["c"] for char in extracted), text)
                for char, box in zip(extracted, boxes):
                    for bound, target in zip(char["bbox"], box):
                        self.assertAlmostEqual(bound, target / 2, delta=.05)
                self.assertEqual(page.get_pixmap(dpi=144).samples, pixels.tobytes())
                self.assertEqual(sum(obj[1].startswith("OTGlyph") for obj in page.get_xobjects()), 3)

    @unittest.skipUnless(find_tool(["tesseract"]), "Tesseract unavailable")
    def test_mixed_chinese_layer_confirms_individual_ink_bounds(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root/"mixed.png"
            text = "办公工具箱 OfficeBox\n中文英文混排 2026\n金额 Total 123.50"
            canvas = Image.new("RGB", (1000, 400), "white")
            for n, line in enumerate(text.splitlines()):
                ImageDraw.Draw(canvas).text((70, 45+n*85), line, fill="black", font=_cjk_font(48))
            canvas.save(image)
            opts = {"lang": "auto", "layout-lang": "chi_sim+eng", "psm": "6",
                    "output": "both", "qwen-layer": "aligned"}
            stage = Path(os.environ.get("OFFICERTOOLS_OCR_STAGE",
                                        str(Path(__file__).resolve().parents[1]/".toolchain/test-ocr")))
            with patch("officertools.engine.common.application_root", return_value=stage), \
                    patch("officertools.engine.vlm.Recognizer") as recognizer:
                recognizer.return_value.__enter__.return_value.transcribe.return_value = text
                result = ocr.recognize(Job("ocr-image", opts, root), [(image, "mixed")], root, selected="qwen")
            report = json.loads(next(p for p in result.files if p.suffix == ".json").read_text())
            self.assertEqual(report["character_coverage"], 1)
            self.assertFalse(report["rejected_characters"])
            chinese = [char for char in report["characters"] if ord(char["text"]) > 127]
            self.assertEqual(len(chinese), 13)
            latin = [char for char in report["characters"]
                     if report["matches"][char["word_index"]]["text"] == "OfficeBox"]
            self.assertEqual(len(latin), 9)
            font = _cjk_font(48)
            for char in chinese+latin:
                offset = char["text_start"]
                row = text[:offset].count("\n")
                prefix = text[:offset].split("\n")[-1]
                isolated = Image.new("L", canvas.size, 255)
                ImageDraw.Draw(isolated).text((70+font.getlength(prefix), 45+row*85),
                                             char["text"], font=font, fill=0)
                expected = ImageOps.invert(isolated).point(lambda p: 255 if p > 127 else 0).getbbox()
                for actual, wanted in zip(char["box"], expected):
                    self.assertAlmostEqual(actual, wanted, delta=1)
                self.assertEqual(char["coordinate_source"], "image-ink-confirmed")
                verification = char["geometry_verification"]
                if "context" in verification:
                    self.assertEqual(verification["detected"], verification["context"])
                else:
                    self.assertEqual(verification["detected"].casefold(), char["detected"].casefold())
            for left, right in zip(latin, latin[1:]):
                self.assertLessEqual(left["box"][2], right["box"][0])
            self.assertEqual(latin[3]["geometry_verification"]["context"], "fi")
            self.assertIn("办公工具箱", report["transcript"])
            with fitz.open(next(p for p in result.files if p.suffix == ".pdf")) as pdf:
                self.assertTrue(pdf[0].search_for("123.50"))
                self.assertTrue(pdf[0].search_for("办公工具箱"))
                self.assertTrue(pdf[0].search_for("中文英文混排"))
                self.assertTrue(pdf[0].search_for("金额"))

    def test_unverified_character_box_covering_neighbours_is_rejected(self):
        header = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        tsv = header+"5\t1\t1\t1\t1\t1\t10\t10\t100\t25\t90\t中文\n"
        report = align("中文", tsv, 200, 60)
        hocr = ('<div class="ocr_line" title="bbox 10 10 110 35">'
                '<span class="ocrx_word" title="bbox 10 10 110 35">'
                '<span class="ocrx_cinfo" title="x_bboxes 10 10 110 35">中</span>'
                '<span class="ocrx_cinfo" title="x_bboxes 40 10 65 35">文</span>'
                '</span></div>')
        measured_characters(report, hocr)
        self.assertEqual([char["text"] for char in report["rejected_characters"]], ["中"])
        self.assertEqual([char["text"] for char in report["unplaced_characters"]], ["中"])

    @unittest.skipUnless(find_tool(["tesseract"]), "Tesseract unavailable")
    def test_overlapping_latin_boxes_require_independent_matching_ink(self):
        from officertools.engine.ocr_geometry import refine_latin

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = Path(os.environ.get("OFFICERTOOLS_OCR_STAGE",
                                        str(Path(__file__).resolve().parents[1]/".toolchain/test-ocr")))
            with patch("officertools.engine.common.application_root", return_value=stage):
                detector = ocr.engine(Job("probe", {"lang": "eng", "psm": "6"}, root))
            for sample in ("wrong-letter", "connected-ink"):
                with self.subTest(sample=sample):
                    text = "OfXiceBox" if sample == "wrong-letter" else "OfficeBox"
                    font = _cjk_font(48)
                    image = Image.new("L", (500, 100), 255)
                    draw = ImageDraw.Draw(image)
                    draw.text((20, 20), text, font=font, fill=0)
                    if sample == "connected-ink":
                        draw.line((20, 40, 250, 40), fill=0, width=2)
                    path = root/"latin.png"
                    image.save(path)
                    region = ImageOps.invert(image).getbbox()
                    report = {"matches": [{"detected": "OfficeBox", "box": region}]}
                    characters = [{"detected": char, "text": char, "text_start": i,
                                   "word_index": 0, "box": [20+i*20, 20, 50+i*20, 65]}
                                  for i, char in enumerate("OfficeBox")]
                    original = [list(char["box"]) for char in characters]
                    refine_latin(path, report, characters, detector)
                    if sample == "connected-ink":
                        self.assertEqual([char["box"] for char in characters], original)
                        self.assertTrue(all("coordinate_source" not in char for char in characters))
                        self.assertTrue(all("geometry_rejection" in char for char in characters))
                        continue
                    # The image contains X, while the reported third glyph is
                    # f. Never place that false character; correct neighbours
                    # may use independently confirmed complete ink runs.
                    self.assertEqual(characters[2]["box"], original[2])
                    self.assertNotIn("coordinate_source", characters[2])
                    self.assertIn("geometry_rejection", characters[2])
                    confirmed = [char for char in characters if "geometry_rejection" not in char]
                    self.assertEqual(len(confirmed), 8)
                    for char in confirmed:
                        index = char["text_start"]
                        isolated = Image.new("L", image.size, 255)
                        ImageDraw.Draw(isolated).text((20+font.getlength(text[:index]), 20),
                                                      text[index], font=font, fill=0)
                        expected = ImageOps.invert(isolated).point(
                            lambda value: 255 if value > 127 else 0).getbbox()
                        self.assertEqual(char["coordinate_source"], "image-ink-confirmed")
                        for actual, wanted in zip(char["box"], expected):
                            self.assertAlmostEqual(actual, wanted, delta=1)

    @unittest.skipUnless(find_tool(["tesseract"]), "Tesseract unavailable")
    def test_repeated_capital_i_uses_identical_confirmed_ink_from_same_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = Path(os.environ.get("OFFICERTOOLS_OCR_STAGE",
                                        str(Path(__file__).resolve().parents[1]/".toolchain/test-ocr")))
            text, font = "WILLIAM IOWA 123458\nOOO III WWW 6789", _cjk_font(48)
            image = Image.new("L", (1000, 250), 255)
            for row, line in enumerate(text.splitlines()):
                ImageDraw.Draw(image).text((70, 45+85*row), line, font=font, fill=0)
            path = root/"widths.png"
            image.save(path)
            options = {"lang": "auto", "layout-lang": "chi_sim+eng", "psm": "6", "output": "both"}
            with patch("officertools.engine.common.application_root", return_value=stage), \
                    patch("officertools.engine.vlm.Recognizer") as recognizer:
                recognizer.return_value.__enter__.return_value.transcribe.return_value = text
                result = ocr.recognize(Job("ocr-image", options, root), [(path, "widths")], root, selected="qwen")
            report = json.loads(next(p for p in result.files if p.suffix == ".json").read_text())
            self.assertEqual(report["character_coverage"], 1)
            letters = [char for char in report["characters"] if char.get("coordinate_source") == "image-ink-confirmed"]
            self.assertEqual(len(letters), 10)
            for char in letters:
                index = char["text_start"]
                prefix = text[:index].split("\n")[-1]
                row = text[:index].count("\n")
                isolated = Image.new("L", image.size, 255)
                ImageDraw.Draw(isolated).text((70+font.getlength(prefix), 45+85*row), char["text"], font=font, fill=0)
                expected = ImageOps.invert(isolated).point(lambda p: 255 if p > 127 else 0).getbbox()
                for actual, wanted in zip(char["box"], expected):
                    self.assertAlmostEqual(actual, wanted, delta=1)
            repeated = [char for char in letters if report["matches"][char["word_index"]]["text"] == "III"]
            self.assertEqual(len(repeated), 3)
            for char in repeated:
                reference = char["geometry_verification"]
                self.assertEqual(reference["method"], "identical-confirmed-ink")
                self.assertEqual(text[reference["reference_text_start"]], "I")
                self.assertLess(reference["reference_text_start"], text.index("\n"))
            with fitz.open(next(p for p in result.files if p.suffix == ".pdf")) as pdf:
                self.assertTrue(pdf[0].search_for("WILLIAM"))
                self.assertTrue(pdf[0].search_for("III"))

    @unittest.skipUnless(find_tool(["tesseract"]), "Tesseract unavailable")
    def test_rejected_amount_line_recovers_confirmed_cjk_and_punctuation(self):
        font = _cjk_font(48)
        simhei = Path(r"C:\Windows\Fonts\simhei.ttf")
        if os.name == "nt" and simhei.is_file():
            # The bundled detector reads YaHei 48 on the first pass. Check
            # that path too, then use a real row that its noise filter drops.
            if font.getname()[0] == "Microsoft YaHei":
                with self.subTest(font="YaHei", recovery=False):
                    self._check_amount_line(font, expect_retry=False)
            font = ImageFont.truetype(str(simhei), 38)
        self._check_amount_line(font, expect_retry=True)

    def _check_amount_line(self, font, expect_retry):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = Path(os.environ.get("OFFICERTOOLS_OCR_STAGE",
                                        str(Path(__file__).resolve().parents[1]/".toolchain/test-ocr")))
            text = "金额：一百零一元。"
            image = Image.new("L", (1000, 120), 255)
            ImageDraw.Draw(image).text((30, 25), text, font=font, fill=0)
            path = root/"amount.png"
            image.save(path)
            options = {"lang": "auto", "layout-lang": "chi_sim+eng", "psm": "6", "output": "both"}
            with patch("officertools.engine.common.application_root", return_value=stage), \
                    patch("officertools.engine.vlm.Recognizer") as recognizer:
                recognizer.return_value.__enter__.return_value.transcribe.return_value = text
                result = ocr.recognize(Job("ocr-image", options, root), [(path, "amount")], root, selected="qwen")
            report = json.loads(next(p for p in result.files if p.suffix == ".json").read_text())
            if expect_retry:
                self.assertEqual(report["layout_recovery"]["reason"], "standard-layout-empty")
                self.assertEqual(report["layout_recovery"]["textord_noise_rejrows"], 0)
            else:
                self.assertNotIn("layout_recovery", report)
            self.assertEqual(report["character_coverage"], 1)
            self.assertFalse(report["rejected_characters"])
            for index, char in enumerate(report["characters"]):
                isolated = Image.new("L", image.size, 255)
                ImageDraw.Draw(isolated).text((30+font.getlength(text[:index]), 25), text[index], font=font, fill=0)
                expected = ImageOps.invert(isolated).point(lambda p: 255 if p > 127 else 0).getbbox()
                for actual, wanted in zip(char["box"], expected):
                    self.assertAlmostEqual(actual, wanted, delta=1)
                self.assertEqual(char["coordinate_source"], "image-ink-confirmed")
            colon = report["characters"][2]
            self.assertEqual(colon["text"], "：")
            self.assertEqual(colon["detected"], ":")
            with fitz.open(next(p for p in result.files if p.suffix == ".pdf")) as pdf:
                self.assertTrue(pdf[0].search_for(text))

            Image.new("L", image.size, 255).save(path)
            with patch("officertools.engine.common.application_root", return_value=stage):
                detector = ocr.engine(Job("probe", {"lang": "chi_sim+eng", "psm": "6"}, root))
                tsv, hocr, recovery = ocr.measured_layout(path.resolve(), root.resolve()/"blank", detector, 300)
            blank = write_outputs(path, root/"blank", text, tsv, 300, "both", hocr=hocr, detector=detector)
            self.assertIsNone(recovery)
            self.assertEqual(blank["character_coverage"], 0)
            self.assertEqual(blank["transcript"], text)
            with fitz.open(root/"blank.pdf") as pdf:
                self.assertEqual(pdf[0].get_text(), "")

    @unittest.skipUnless(find_tool(["tesseract"]), "Tesseract unavailable")
    def test_disconnected_radicals_and_inverse_text_have_independent_bounds(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = Path(os.environ.get("OFFICERTOOLS_OCR_STAGE",
                                        str(Path(__file__).resolve().parents[1]/".toolchain/test-ocr")))
            font, text = _cjk_font(48), "川从林明你好。"
            for inverse in (False, True):
                with self.subTest(inverse=inverse):
                    canvas = Image.new("L", (500, 100), 0 if inverse else 255)
                    ImageDraw.Draw(canvas).text((30, 25), text, font=font, fill=255 if inverse else 0)
                    image = root/"radicals.png"
                    canvas.save(image)
                    options = {"lang": "auto", "layout-lang": "chi_sim+eng", "psm": "6", "output": "hocr"}
                    with patch("officertools.engine.common.application_root", return_value=stage), \
                            patch("officertools.engine.vlm.Recognizer") as recognizer:
                        recognizer.return_value.__enter__.return_value.transcribe.return_value = text
                        result = ocr.recognize(Job("ocr-image", options, root), [(image, "radicals")], root, selected="qwen")
                    report = json.loads(next(p for p in result.files if p.suffix == ".json").read_text())
                    self.assertEqual(report["character_coverage"], 1)
                    for index, char in enumerate(report["characters"]):
                        isolated = Image.new("L", canvas.size, 255)
                        ImageDraw.Draw(isolated).text((30+font.getlength(text[:index]), 25), char["text"], font=font, fill=0)
                        expected = ImageOps.invert(isolated).point(lambda p: 255 if p > 127 else 0).getbbox()
                        for actual, wanted in zip(char["box"], expected):
                            self.assertAlmostEqual(actual, wanted, delta=1)
                    hocr = html_parser.fromstring(next(p for p in result.files if p.suffix == ".hocr").read_bytes())
                    for word in hocr.xpath("//*[@class='ocrx_word']"):
                        parent = list(map(int, re.search(r"bbox (\d+) (\d+) (\d+) (\d+)", word.get("title")).groups()))
                        for child in word.xpath(".//*[@class='ocrx_cinfo']"):
                            box = list(map(int, re.search(r"x_bboxes (\d+) (\d+) (\d+) (\d+)", child.get("title")).groups()))
                            self.assertTrue(parent[0] <= box[0] < box[2] <= parent[2])
                            self.assertTrue(parent[1] <= box[1] < box[3] <= parent[3])

    @unittest.skipUnless(find_tool(["tesseract"]), "Tesseract unavailable")
    def test_unconfirmed_ink_is_omitted_from_word_and_character_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = Path(os.environ.get("OFFICERTOOLS_OCR_STAGE",
                                        str(Path(__file__).resolve().parents[1]/".toolchain/test-ocr")))
            image = root/"wrong-ink.png"
            canvas = Image.new("L", (200, 100), 255)
            ImageDraw.Draw(canvas).text((20, 20), "XX", font=_cjk_font(48), fill=0)
            canvas.save(image)
            header = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
            tsv = (header+"5\t1\t1\t1\t1\t1\t10\t10\t100\t65\t90\t中文\n"
                   "5\t1\t1\t1\t1\t2\t120\t40\t15\t15\t90\t。\n")
            hocr = ('<div class="ocr_line" title="bbox 10 10 135 75"><span class="ocrx_word" title="bbox 10 10 110 75">'
                    '<span class="ocrx_cinfo" title="x_bboxes 10 10 60 75">中</span>'
                    '<span class="ocrx_cinfo" title="x_bboxes 60 10 110 75">文</span></span>'
                    '<span class="ocrx_word" title="bbox 120 40 135 55">'
                    '<span class="ocrx_cinfo" title="x_bboxes 120 40 135 55">。</span></span></div>')
            with patch("officertools.engine.common.application_root", return_value=stage):
                detector = ocr.engine(Job("probe", {"lang": "chi_sim+eng", "psm": "6"}, root))
                for granularity in ("word", "character"):
                    for fmt in ("both", "hocr", "tsv"):
                        with self.subTest(granularity=granularity, output=fmt):
                            report = write_outputs(image, root/"result", "中文。", tsv, 300, fmt,
                                                   hocr=hocr, granularity=granularity, detector=detector)
                            self.assertEqual(report["coverage"], 0)
                            self.assertEqual(report["character_coverage"], 0)
                            self.assertEqual(report["transcript"], "中文。")
                            self.assertEqual(report["unplaced"][0]["text"], "中文。")
                            self.assertEqual(len(report["rejected_characters"]), 3)
                            if fmt == "both":
                                with fitz.open(root/"result.pdf") as pdf:
                                    self.assertEqual(pdf[0].get_text(), "")
                            else:
                                self.assertNotIn("中", (root/("result."+fmt)).read_text())
                                self.assertNotIn("。", (root/("result."+fmt)).read_text())

    def test_alignment_preserves_corrections_and_exposes_missing_text(self):
        header = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        tsv = header + "".join("5\t1\t1\t1\t1\t{}\t{}\t40\t80\t20\t95\t{}\n".format(i+1, i*100, word)
                               for i, word in enumerate(("Invoice", "123456", "Total")))
        report = align("Invoice 123458 Total\nMissing paragraph", tsv, 500, 100)
        self.assertEqual([m["text"] for m in report["matches"]], ["Invoice", "123458", "Total"])
        self.assertEqual(report["matches"][1]["relation"], "corrected")
        self.assertEqual(report["matches"][1]["box"], [100, 40, 180, 60])
        self.assertEqual(report["unplaced"][0]["text"], "Missing paragraph")
        self.assertLess(report["coverage"], 1)
        self.assertEqual(align("无坐标", header, 500, 100)["matches"], [])
        report = align("Invoice forged Total", tsv, 500, 100)
        self.assertNotIn("forged", [m["text"] for m in report["matches"]])

    @unittest.skipUnless(find_tool(["tesseract"]), "Tesseract unavailable")
    def test_unmatched_detected_word_does_not_enter_adjacent_chinese_crop(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            stage = Path(os.environ.get("OFFICERTOOLS_OCR_STAGE",
                                        str(Path(__file__).resolve().parents[1]/".toolchain/test-ocr")))
            canvas = Image.new("L", (600, 100), 255)
            font = _cjk_font(48)
            ImageDraw.Draw(canvas).text((20, 20), "中文 UNMATCHED", font=font, fill=0)
            image = root/"omitted-word.png"
            canvas.save(image)
            with patch("officertools.engine.common.application_root", return_value=stage):
                detector = ocr.engine(Job("probe", {"lang": "chi_sim+eng", "psm": "6"}, root))
                tsv, hocr, _ = ocr.measured_layout(image, root/"detected", detector, 300)
                self.assertIn("UNMATCHED", tsv)
                report = write_outputs(image, root/"result", "中文", tsv, 300, "both",
                                       hocr=hocr, detector=detector)
            self.assertEqual(report["character_coverage"], 1)
            self.assertEqual([char["text"] for char in report["characters"]], ["中", "文"])
            for index, char in enumerate(report["characters"]):
                isolated = Image.new("L", canvas.size, 255)
                ImageDraw.Draw(isolated).text((20+font.getlength("中文"[:index]), 20),
                                              char["text"], font=font, fill=0)
                expected = ImageOps.invert(isolated).point(lambda value: 255 if value > 127 else 0).getbbox()
                for actual, wanted in zip(char["box"], expected):
                    self.assertAlmostEqual(actual, wanted, delta=1)
            with fitz.open(root/"result.pdf") as pdf:
                self.assertTrue(pdf[0].search_for("中文"))
                self.assertNotIn("UNMATCHED", pdf[0].get_text())

    @unittest.skipUnless(find_tool(["tesseract"]), "Tesseract unavailable")
    def test_same_qwen_transcript_grounded_to_real_word_boxes_in_all_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root/"input.png"
            canvas = Image.new("RGB", (1000, 400), "white")
            ImageDraw.Draw(canvas).text((100, 180), "OFFLINE OCR 123456", fill="black", font=_cjk_font(44))
            canvas.save(image)
            executable, options = ocr.engine(Job("probe", {"lang": "eng", "psm": "6"}, root))
            run_cmd([executable, str(image), str(root/"ground-truth")]+options+["-c", "hocr_char_boxes=1", "hocr"])
            measured = html_parser.fromstring((root/"ground-truth.hocr").read_bytes())
            ground = []
            for node in measured.xpath("//*[@class='ocrx_cinfo']"):
                box = list(map(int, re.search(r"x_bboxes (\d+) (\d+) (\d+) (\d+)", node.get("title")).groups()))
                ground.append((node.text_content(), box))
            for fmt in ("both", "tsv", "hocr"):
                opts = {"lang": "auto", "layout-lang": "eng", "psm": "6", "output": fmt, "qwen-layer": "aligned"}
                with patch("officertools.engine.vlm.Recognizer") as recognizer:
                    recognizer.return_value.__enter__.return_value.transcribe.return_value = "OFFLINE OCR 123458\nUngrounded"
                    result = ocr.recognize(Job("ocr-image", opts, root/fmt), [(image, "page")], root, selected="qwen")
                report = json.loads(next(p for p in result.files if p.suffix == ".json").read_text())
                self.assertEqual([m["text"] for m in report["matches"]], ["OFFLINE", "OCR", "123458"])
                self.assertEqual(len(report["characters"]), 16)
                self.assertEqual([(c["detected"], c["box"]) for c in report["characters"]], ground)
                letter_o, letter_i = report["characters"][0], report["characters"][4]
                self.assertGreater(letter_o["box"][2]-letter_o["box"][0], 4*(letter_i["box"][2]-letter_i["box"][0]))
                self.assertEqual(report["characters"][-1]["relation"], "corrected")
                self.assertEqual(report["characters"][-1]["text"], "8")
                self.assertTrue(report["unplaced_characters"])
                self.assertTrue(report["unplaced"])
                self.assertIn("Ungrounded", result.files[0].read_text())
                if fmt == "both":
                    with fitz.open(next(p for p in result.files if p.suffix == ".pdf")) as pdf:
                        self.assertIn("123458", pdf[0].get_text())
                        self.assertNotIn("123456", pdf[0].get_text())
                        self.assertNotIn("Ungrounded", pdf[0].get_text())
                        box = pdf[0].search_for("123458")[0]
                        self.assertTrue(35 < box.y0 < 60)
                        letter = pdf[0].search_for("I")[0]
                        self.assertAlmostEqual(letter.x0, letter_i["box"][0]*72/300, delta=.02)
                        self.assertAlmostEqual(letter.x1, letter_i["selection_box"][2]*72/300, delta=.02)
                else:
                    content = next(p for p in result.files if p.suffix == "."+fmt).read_text()
                    if fmt == "hocr":
                        content = html_parser.fromstring(content).text_content()
                    self.assertIn("123458", content)
                    self.assertNotIn("123456", content)
                    self.assertNotIn("Ungrounded", content)
