import io
import json
import tempfile
import tkinter as tk
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import fitz
import pyzipper
from PIL import Image
from pypdf import PdfReader

from officertools.engine.common import Job, find_tool, run_cmd
from officertools.engine.dispatch import run
from officertools.pdf_workspace import PdfWorkspace, export_pdf


class AlignmentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "source.pdf"
        with fitz.open() as doc:
            for n in range(2):
                page = doc.new_page(width=300, height=400)
                page.insert_text((12, 20), "Page {}".format(n+1))
                page.draw_rect(fitz.Rect(2, 2, 298, 398), color=(0, 0, 0), width=2)
            doc.save(self.source)

    def tearDown(self):
        self.temp.cleanup()

    def tool(self, tool, **options):
        options.setdefault("file", str(self.source))
        return run(Job(tool, options, self.root/tool))

    def test_workspace_copy_blank_delete_and_history_export(self):
        root = tk.Tk()
        root.withdraw()
        try:
            workspace = PdfWorkspace(root)
            with patch("officertools.pdf_workspace.filedialog.askopenfilename", return_value=str(self.source)):
                workspace.open()
            root.update()
            workspace.tree.selection_set("1")
            workspace.duplicate()
            self.assertEqual(len(workspace.pages), 3)
            workspace.insert_blank()
            self.assertEqual(len(workspace.pages), 4)
            workspace.tree.selection_set("0")
            workspace.delete()
            self.assertEqual(len(workspace.pages), 3)
            workspace.restore(workspace.undo, workspace.redo)
            self.assertEqual(len(workspace.pages), 4)
            output = self.root/"workspace.pdf"
            export_pdf(self.source, "", workspace.pages, output)
            with fitz.open(output) as doc:
                self.assertEqual(len(doc), 4)
                self.assertIn("Page 2", doc[2].get_text())
                self.assertEqual(doc[3].get_text(), "")
                self.assertEqual(doc[3].rect, doc[2].rect)
            workspace.win.destroy()
        finally:
            root.destroy()

    def test_rotated_link_canvas_and_border_and_internal_target(self):
        from officertools.pdf_link_editor import PdfLinkEditor
        with fitz.open(self.source) as doc:
            doc[0].set_rotation(90)
            doc.save(self.root/"rotated.pdf")
        self.source = self.root/"rotated.pdf"
        root = tk.Tk()
        root.withdraw()
        try:
            variables = {key: tk.StringVar(master=root, value=value) for key, value in {
                "file": str(self.source), "password": "", "rect": "", "ranges": ""
            }.items()}
            editor = PdfLinkEditor(root, variables)
            root.update()
            editor.rect = fitz.Rect(20, 30, 140, 80)
            editor.apply()
            self.assertEqual(variables["ranges"].get(), "1")
            result = self.tool("pdf-links", rect=variables["rect"].get(), ranges="1",
                               **{"link-kind": "page", "target-page": "2",
                                  "border-width": "2", "border-style": "dashed"})
            with fitz.open(result.files[0]) as doc:
                link = doc[0].get_links()[0]
                self.assertEqual(link["page"], 1)
                self.assertEqual(link["from"], fitz.Rect(20, 30, 140, 80))
                self.assertIn("/W 2", doc.xref_get_key(link["xref"], "BS")[1])
                self.assertEqual(doc[1].get_links(), [])
        finally:
            root.destroy()

    def test_preserve_deskew_expands_page_and_preserves_links(self):
        with fitz.open(self.source) as doc:
            doc[0].insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(12, 30, 120, 55), "uri": "https://example.com"})
            doc.save(self.root/"linked.pdf")
        self.source = self.root/"linked.pdf"
        original = self.source.read_bytes()
        with patch("officertools.engine.pdf.scan.estimate_angle", return_value=8):
            result = self.tool("pdf-deskew", ranges="1", mode="preserve", dpi="72")
        self.assertEqual(original, self.source.read_bytes())
        with fitz.open(result.files[0]) as doc:
            self.assertGreater(doc[0].rect.width, 300)
            self.assertGreater(doc[0].rect.height, 400)
            self.assertIn("Page 1", doc[0].get_text())
            link = doc[0].get_links()[0]
            self.assertEqual(link["uri"], "https://example.com")
            self.assertTrue(doc[0].rect.contains(link["from"]))
            for drawing in doc[0].get_drawings():
                self.assertTrue(doc[0].rect.contains(drawing["rect"]))
            self.assertEqual(doc[1].rect, fitz.Rect(0, 0, 300, 400))

    def test_scan_backup_and_preview_never_replaces_input(self):
        from officertools.engine.pdf.scan import scan_preview
        original = self.source.read_bytes()
        options = {"file": str(self.source), "dpi": "72", "replace-original": "1"}
        with patch("officertools.engine.pdf.scan.estimate_angle", return_value=5):
            scan_preview(Job("pdf-deskew", options, self.root/"preview"), 1)
        self.assertEqual(self.source.read_bytes(), original)
        self.assertFalse((self.root/"OfficerTools备份").exists())
        result = self.tool("pdf-deskew", dpi="72", **{"replace-original": "1"})
        self.assertEqual(result.files[1].read_bytes(), original)
        self.assertEqual(result.files[0], self.source)

    def test_pdf_and_shape_watermark_keep_vector_text_and_opacity(self):
        template = self.root/"stamp.pdf"
        with fitz.open() as doc:
            page = doc.new_page(width=180, height=100)
            page.insert_text((15, 55), "VECTOR STAMP", fontsize=16, color=(1, 0, 0))
            doc.save(template)
        with fitz.open(self.source) as doc:
            doc[0].insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(20, 30, 160, 60), "uri": "https://example.com"})
            doc[0].set_rotation(90)
            doc.save(self.root/"watermark-source.pdf")
        self.source = self.root/"watermark-source.pdf"
        with fitz.open(self.source) as doc:
            original_link = doc[0].get_links()[0]["from"]
        layers = [
            {"watermark-type": "pdf", "pdf": str(template), "opacity": ".3", "width": "180"},
            {"watermark-type": "shape", "shape": "ellipse", "opacity": ".2", "position": "bottom-right"},
        ]
        result = self.tool("pdf-watermark", layers=json.dumps(layers), ranges="1")
        with fitz.open(result.files[0]) as doc:
            self.assertIn("VECTOR STAMP", doc[0].get_text())
            self.assertIn("Page 1", doc[0].get_text())
            self.assertNotIn("VECTOR STAMP", doc[1].get_text())
            self.assertTrue(doc[0].get_drawings())
            self.assertEqual(doc[0].get_links()[0]["from"], original_link)

    def test_image_template_removal_is_scoped_to_page_and_nested_form(self):
        sample = self.root/"sample.png"
        Image.new("RGB", (40, 20), "red").save(sample)
        blob = io.BytesIO()
        Image.new("RGB", (40, 20), "blue").save(blob, "PNG")
        stamped = self.root/"stamped.pdf"
        with fitz.open(self.source) as doc:
            for page in doc:
                page.insert_image(fitz.Rect(100, 150, 180, 190), filename=str(sample))
                page.insert_image(fitz.Rect(100, 210, 180, 250), stream=blob.getvalue())
            doc.save(stamped)
        self.source = stamped
        preview = self.tool("pdf-remove-watermark", sample=str(sample), ranges="1")
        self.assertEqual(len(preview.files), 1)
        self.assertEqual(preview.files[0].suffix, ".txt")
        result = self.tool("pdf-remove-watermark", sample=str(sample), ranges="1", preview="0")
        fitz.TOOLS.mupdf_warnings(reset=True)
        with fitz.open(result.files[0]) as doc:
            pixels = doc[0].get_pixmap()
            self.assertEqual(pixels.pixel(130, 170), (255, 255, 255))
            self.assertEqual(pixels.pixel(130, 230), (0, 0, 255))
            self.assertEqual(doc[1].get_pixmap().pixel(130, 170), (255, 0, 0))
            self.assertIn("Page 1", doc[0].get_text())
            self.assertIn("Page 2", doc[1].get_text())
        self.assertEqual(fitz.TOOLS.mupdf_warnings(reset=True), "")
        nested = self.root/"nested.pdf"
        with fitz.open(stamped) as template, fitz.open() as doc:
            for n in range(2):
                page = doc.new_page(width=300, height=400)
                page.show_pdf_page(page.rect, template, 0)
            doc.save(nested)
        self.source = nested
        result = self.tool("pdf-remove-watermark", sample=str(sample), ranges="1", preview="0")
        with fitz.open(result.files[0]) as doc:
            self.assertEqual(doc[0].get_pixmap().pixel(130, 170), (255, 255, 255))
            self.assertEqual(doc[1].get_pixmap().pixel(130, 170), (255, 0, 0))
            self.assertEqual(doc[0].get_pixmap().pixel(130, 230), (0, 0, 255))
            self.assertIn("Page 1", doc[0].get_text())
            self.assertIn("Page 1", doc[1].get_text())
        self.assertEqual(fitz.TOOLS.mupdf_warnings(reset=True), "")

    def test_zip_aes_requires_correct_password_and_roundtrips(self):
        source = self.root/"你好.txt"
        source.write_text("confidential 你好", encoding="utf-8")
        result = self.tool("zip-batch", files=str(source), password=" secret ")
        with pyzipper.AESZipFile(result.files[0]) as archive:
            with self.assertRaises(RuntimeError):
                archive.read(source.name)
            with self.assertRaises(RuntimeError):
                archive.read(source.name, pwd=b"wrong")
            self.assertEqual(archive.read(source.name, pwd=b" secret "), source.read_bytes())
        extracted = self.tool("unzip-batch", files=str(result.files[0]), password=" secret ")
        self.assertEqual((extracted.files[0]/source.name).read_bytes(), source.read_bytes())

    @unittest.skipUnless(find_tool(["ffmpeg"]) and find_tool(["ffprobe"]), "FFmpeg not installed")
    def test_slideshow_video_pixels_duration_and_looped_music(self):
        first, second = self.root/"red.png", self.root/"blue.png"
        Image.new("RGB", (160, 90), "red").save(first)
        Image.new("RGB", (160, 90), "blue").save(second)
        music = self.root/"music.wav"
        with wave.open(str(music), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(8000)
            audio.writeframes(b"\0\0" * 2000)
        result = self.tool("slideshow", files="|".join((str(first), str(second))),
                           format="mp4", width="160", height="90", fps="10", interval=".5", music=str(music))
        info = json.loads(run_cmd([find_tool(["ffprobe"]), "-v", "error", "-show_streams",
                                  "-show_format", "-of", "json", str(result.files[0])]))
        self.assertAlmostEqual(float(info["format"]["duration"]), 1, delta=.15)
        self.assertEqual([stream["codec_type"] for stream in info["streams"]], ["video", "audio"])
        self.assertEqual(int(info["streams"][0]["nb_frames"]), 10)
        self.assertAlmostEqual(float(info["streams"][0]["duration"]), 1, delta=.01)
        for moment, dominant in (("0.1", 0), ("0.8", 2)):
            sample = self.root/("frame-"+moment+".png")
            run_cmd([find_tool(["ffmpeg"]), "-v", "error", "-ss", moment, "-i", str(result.files[0]),
                     "-frames:v", "1", str(sample)])
            with Image.open(sample) as image:
                pixel = image.getpixel((80, 45))
                self.assertGreater(pixel[dominant], 230)
                self.assertLess(pixel[(dominant + 1) % 3], 20)

    @unittest.skipUnless(find_tool(["tesseract"]), "Tesseract not installed")
    def test_real_orientation_corrects_rotated_pdf_and_keeps_text(self):
        from officertools.engine.pdf.analysis import detect_orientation
        from officertools.engine.pdf.document import page_image
        with fitz.open() as doc:
            page = doc.new_page(width=500, height=700)
            for line in range(26):
                page.insert_text((30, 40 + line * 23), "This office document contains readable text for orientation.", fontsize=12)
            page.set_rotation(90)
            doc.save(self.root/"sideways.pdf")
        self.source = self.root/"sideways.pdf"
        with fitz.open(self.source) as doc:
            angle, message = detect_orientation(page_image(doc[0], 200), Job("pdf-deskew", {}, self.root))
        self.assertEqual(angle, -270)
        result = self.tool("pdf-deskew", dpi="200", **{"auto-orient": "1"})
        with fitz.open(result.files[0]) as doc:
            self.assertLess(doc[0].rect.width, doc[0].rect.height)
            self.assertIn("readable text", doc[0].get_text())
            line = doc[0].get_text("dict")["blocks"][0]["lines"][0]
            self.assertAlmostEqual(line["dir"][0], 1, delta=.02)
            self.assertAlmostEqual(line["dir"][1], 0, delta=.02)
        self.assertIn("朝向", result.message)

    def test_low_confidence_orientation_preserves_original_direction(self):
        from officertools.engine.pdf.analysis import detect_orientation
        image = Image.new("RGB", (300, 400), "white")
        with patch("officertools.engine.common.find_tool", return_value="/missing/tesseract"), \
             patch("officertools.engine.common.run_cmd", return_value="Rotate: 90\nOrientation confidence: 1.50\n"):
            angle, message = detect_orientation(image, Job("pdf-deskew", {}, self.root))
        self.assertEqual(angle, 0)
        self.assertIn("保留原朝向", message)

    def test_dense_orientation_recovers_without_lowering_threshold(self):
        from officertools.engine.pdf.analysis import detect_orientation
        image = Image.new("RGB", (4200, 2700), "white")
        sizes = []

        def osd(command):
            with Image.open(command[1]) as sample:
                sizes.append(sample.size)
            confidence = 3.5 if len(sizes) == 1 else 16.0
            return f"Rotate: 270\nOrientation confidence: {confidence}\n"

        with patch("officertools.engine.common.find_tool", return_value="/missing/tesseract"), \
             patch("officertools.engine.common.run_cmd", side_effect=osd):
            angle, message = detect_orientation(image, Job("pdf-deskew", {}, self.root))
        self.assertEqual(angle, -270)
        self.assertEqual([max(size) for size in sizes], [2400, 4000])
        self.assertIn("高分辨率复核", message)
        self.assertIn("3.50", message)

    def test_orientation_recheck_rejects_conflicting_directions(self):
        from officertools.engine.pdf.analysis import detect_orientation
        image = Image.new("RGB", (4200, 2700), "white")
        with patch("officertools.engine.common.find_tool", return_value="/missing/tesseract"), \
             patch("officertools.engine.common.run_cmd", side_effect=[
                 "Rotate: 270\nOrientation confidence: 3.50\n",
                 "Rotate: 90\nOrientation confidence: 35.00\n",
             ]):
            angle, message = detect_orientation(image, Job("pdf-deskew", {}, self.root))
        self.assertEqual(angle, 0)
        self.assertIn("方向不一致", message)

    def test_orientation_without_initial_candidate_requires_two_strong_results(self):
        from officertools.engine.pdf.analysis import detect_orientation
        image = Image.new("RGB", (4200, 2700), "white")
        for last_confidence, expected in ((8, -90), (2, 0)):
            with self.subTest(confidence=last_confidence), \
                 patch("officertools.engine.common.find_tool", return_value="/missing/tesseract"), \
                 patch("officertools.engine.common.run_cmd", side_effect=[
                     RuntimeError("Too few characters. Skipping this page"),
                     "Rotate: 90\nOrientation confidence: 12.00\n",
                     f"Rotate: 90\nOrientation confidence: {last_confidence}\n",
                 ]):
                angle, message = detect_orientation(image, Job("pdf-deskew", {}, self.root))
                self.assertEqual(angle, expected)


if __name__ == "__main__":
    unittest.main()
