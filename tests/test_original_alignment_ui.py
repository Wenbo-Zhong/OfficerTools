"""Exercise new shared policies through real macOS Tk controls and workers."""
import gc
import io
from pathlib import Path
import tempfile
import time
import tkinter as tk
from tkinter import messagebox
import unittest
from unittest.mock import patch
import zipfile

import fitz
from PIL import Image

from officertools import ui
from officertools.catalog import BY_ID
from officertools.photo_review import PhotoReview
from test_watermark_matching import stream_fixture

ROOT = Path(__file__).resolve().parents[1]


class OriginalAlignmentUiTests(unittest.TestCase):
    def setUp(self):
        # Collect cycles from previous Tk interpreters on their owning thread.
        # Otherwise the next worker may run Tcl variable finalizers during GC.
        gc.collect()
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        self.root = tk.Tk()
        self.root.withdraw()
        self.errors = []
        self.root.report_callback_exception = lambda *error: self.errors.append(error)
        with patch("officertools.ui.app.load_state", return_value={"favorites": [], "recent": []}):
            self.app = ui.App(self.root)

    def tearDown(self):
        self.root.destroy()
        self.temp.cleanup()
        self.assertEqual(self.errors, [])

    def wait(self, done):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            self.root.update()
            if done():
                return
            time.sleep(.01)
        self.fail("Tk worker did not finish within ten seconds")

    def tool(self, name):
        host = ui.ToolWindow(self.app, BY_ID[name])
        host.win.withdraw()
        host.output_folder = self.folder / name
        self.root.update()
        return host

    def execute(self, host):
        host.execute()
        self.wait(lambda: not host.worker.is_alive() and host.events.empty())

    def test_photo_controls_score_and_nonmatching_pair_cannot_be_cleaned(self):
        source = self.folder / "photos"
        source.mkdir()
        for name, value in (("a", 110), ("b", 100), ("c", 120)):
            Image.new("RGB", (8, 8), (value,) * 3).save(source / (name + ".png"))
        host = self.tool("dup-photos")
        self.assertEqual(host.vars["comparison"].get(), "safe")
        host.vars["comparison"].set("original-pixels")
        host.vars["similarity"].set("95")
        host.vars["dir"].set(str(source))
        panel = PhotoReview(self.root, host.values(), self.folder / "photo-out")
        self.wait(lambda: hasattr(panel, "comparison"))
        self.assertEqual(len(panel.groups[0]), 3)
        self.assertIn("原版亮度差评分 96.1%", panel.comparison.cget("text"))
        panel.panes[0][0].current(1)
        panel.panes[1][0].current(2)
        panel.compare()
        self.assertIn("未达到", panel.comparison.cget("text"))
        with patch.object(messagebox, "askyesno", return_value=True), \
                patch.object(messagebox, "showerror") as error:
            panel.move_to_backup(0)
            self.wait(lambda: not panel.busy)
            error.assert_called_once()
        self.assertTrue((source / "b.png").is_file())
        self.assertTrue((source / "c.png").is_file())
        panel.window.destroy()
        host.win.destroy()

    def test_dicom_start_exports_three_stored_frames_with_top_window(self):
        source = self.folder / "frames.dcm"
        with zipfile.ZipFile(ROOT / "docs/assets/dcm1222.zip") as z:
            source.write_bytes(z.read("frames.dcm"))
            expected = [Image.open(io.BytesIO(z.read(f"frames{i}.bmp"))).convert("RGB").tobytes()
                        for i in range(1, 4)]
        host = self.tool("dicom-preview")
        host.vars["file"].set(str(source))
        host.vars["display-profile"].set("original-gray")
        self.execute(host)
        files = sorted(host.outdir().glob("frames_*.png"))
        self.assertEqual(len(files), 3)
        for path, golden in zip(files, expected):
            with Image.open(path) as image:
                self.assertEqual(image.convert("RGB").tobytes(), golden)
        self.assertIn("按存储顺序导出", host.log.get("1.0", "end"))
        host.win.destroy()

    def test_scan_picker_cancel_reverse_drag_and_preview(self):
        source = self.folder / "含水印的扫描件.pdf"
        stream = io.BytesIO()
        Image.new("L", (301, 199), 230).save(stream, "PNG")
        with fitz.open() as document:
            document.new_page()
            page = document.new_page(width=602, height=398)
            page.insert_image(page.rect, stream=stream.getvalue())
            document.save(source)
        host = self.tool("pdf-remove-watermark")
        for key, value in (("file", str(source)), ("ranges", "2"), ("preview", "0"),
                           ("repair-mask", "keep.png")):
            host.vars[key].set(value)
        before = host.values()
        picker = host.choose_scan_repair()
        picker.window.destroy()
        self.assertEqual(host.values(), before)
        host.win.deiconify()
        host.win.update()
        picker = host.choose_scan_repair()
        picker.window.update()
        picker.canvas.event_generate("<Button-1>", x=91, y=72)
        picker.canvas.event_generate("<B1-Motion>", x=0, y=37)
        self.assertIsNone(picker.rect)
        picker.canvas.event_generate("<ButtonRelease-1>", x=32, y=37)
        self.assertEqual(picker.rect, "32,37,59,35")
        picker.apply.invoke()
        self.assertEqual(host.vars["match"].get(), "scan-repair")
        self.assertEqual(host.vars["preview"].get(), "1")
        self.assertEqual(host.vars["repair-mask"].get(), "")
        self.assertEqual(host.vars["repair-rect"].get(), "32,37,59,35")
        self.assertEqual(host.vars["ranges"].get(), "2")
        host.win.destroy()

    def test_watermark_picker_across_pages_accept_cancel_and_preview(self):
        source = self.folder / "水印.pdf"
        stream_fixture(source, masks=True)
        host = self.tool("pdf-remove-watermark")
        host.vars["file"].set(str(source))
        host.vars["preview"].set("0")
        picker = host.choose_watermark_samples()
        self.assertTrue(picker.checks[1, 4].image)
        picker.checks[1, 4].invoke()
        picker.next.invoke()
        picker.checks[2, 1].invoke()
        picker.apply.invoke()
        self.assertTrue(picker.doc.is_closed)
        self.assertEqual(host.vars["sample-index"].get(), "1:4,2:1")
        self.assertEqual(host.vars["match"].get(), "stream-md5")
        self.assertEqual(host.vars["preview"].get(), "1")
        host.vars["sample-page"].set("2.0")  # Saved jobs used a numeric field.
        again = host.choose_watermark_samples()
        self.assertEqual(again.page, 2)
        self.assertEqual(again.selected, {(1, 4), (2, 1)})
        again.clear()
        self.assertTrue(again.apply.instate(["disabled"]))
        again.window.destroy()
        self.assertEqual(host.vars["sample-index"].get(), "1:4,2:1")
        self.execute(host)
        self.assertIn("找到 5", host.log.get("1.0", "end"))
        host.win.destroy()

    def test_watermark_controls_preview_then_remove_stream_matches(self):
        source, sample = self.folder / "input.pdf", self.folder / "sample.pdf"
        stream_fixture(source)
        stream_fixture(sample, sample_only=True)
        before = source.read_bytes()
        host = self.tool("pdf-remove-watermark")
        self.assertEqual(host.vars["preview"].get(), "1")
        for key, value in {"file": str(source), "sample-pdf": str(sample),
                           "match": "stream-md5", "ranges": "1"}.items():
            host.vars[key].set(value)
        self.execute(host)
        self.assertIn("找到 3", host.log.get("1.0", "end"))
        self.assertFalse(list(host.outdir().glob("*_no_watermark.pdf")))
        host.vars["preview"].set("0")
        self.execute(host)
        self.assertIn("已移除 3", host.log.get("1.0", "end"))
        with fitz.open(next(host.outdir().glob("*_no_watermark.pdf"))) as doc:
            self.assertEqual(doc[0].get_pixmap().pixel(15, 25), (255, 255, 255))
            self.assertEqual(doc[0].get_pixmap().pixel(15, 65), (255, 0, 0))
        self.assertEqual(source.read_bytes(), before)
        host.win.destroy()

    def test_reopen_picker_keeps_pdf_similarity_and_requires_preview(self):
        source = self.folder / "样本.pdf"
        stream_fixture(source, masks=True)
        host = self.tool("pdf-remove-watermark")
        host.vars["file"].set(str(source))
        host.vars["match"].set("pdf-similar")
        host.vars["preview"].set("0")
        picker = host.choose_watermark_samples()
        picker.checks[1, 1].invoke()
        picker.apply.invoke()
        self.assertEqual(host.vars["match"].get(), "pdf-similar")
        self.assertEqual(host.vars["preview"].get(), "1")
        again = host.choose_watermark_samples()
        self.assertEqual(again.selected, {(1, 1)})
        again.window.destroy()
        self.execute(host)
        self.assertIn("找到 5", host.log.get("1.0", "end"))
        self.assertFalse(list(host.outdir().glob("*_no_watermark.pdf")))
        host.win.destroy()


if __name__ == "__main__":
    unittest.main()
