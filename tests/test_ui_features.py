import _tkinter
import tempfile
import time
import sys
import tkinter as tk
from tkinter import filedialog, messagebox
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import fitz
from PIL import Image
from officertools import ui
from officertools.catalog import BY_ID


class FeatureUiTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=tk.Tk()
        self.root.withdraw()
        with patch("officertools.ui.app.load_state",return_value={"favorites":[],"recent":[]}):
            self.app=ui.App(self.root)
        self.root.withdraw()

    def tearDown(self):
        self.root.destroy()
        self.temp.cleanup()

    def window(self,name):
        host=ui.ToolWindow(self.app,BY_ID[name])
        host.win.withdraw()
        host.output_folder=Path(self.temp.name)/name
        self.root.update()
        return host

    def test_theme_updates_existing_and_new_windows_across_modules(self):
        from officertools.ui import theme
        from officertools.ui.widgets import ScrollArea
        self.app.apply_theme("light")
        existing = self.window("pdf-watermark")
        existing.vars["text"].set("保留输入")
        existing.write("保留日志")
        self.app.apply_theme("dark")
        opened = self.window("pdf-reader")
        self.assertEqual(existing.win.cget("background"), theme.PAGE)
        self.assertEqual(opened.win.cget("background"), theme.PAGE)
        self.assertEqual(opened.area.bar.cget("style"), "Page.dark.Vertical.TScrollbar")
        sidebar = ScrollArea(tk.Frame(self.root, bg=theme.SIDE), theme.SIDE)
        self.assertEqual(sidebar.bar.cget("style"), "Side.dark.Vertical.TScrollbar")
        self.assertEqual(existing.vars["text"].get(), "保留输入")
        self.assertIn("保留日志", existing.log.get("1.0", "end"))
        sidebar.inner.master.master.destroy()
        self.app.apply_theme("light")
        self.assertEqual(existing.win.cget("background"), theme.PAGE)
        self.assertEqual(opened.win.cget("background"), theme.PAGE)

    def test_actual_pdf_view_and_search(self):
        path=Path(self.temp.name)/"sample.pdf"
        doc=fitz.open()
        for word in ("first","needle"):
            page=doc.new_page(width=100,height=120)
            page.insert_text((10,30),word)
        doc.save(str(path));doc.close()
        host=self.window("pdf-reader")
        viewer=host.special
        viewer.document=fitz.open(str(path))
        viewer.go(0)
        self.assertEqual(viewer.image.size,(167,200))
        viewer.search.set("needle");viewer.find()
        self.assertEqual(viewer.page,1)
        viewer.set_zoom(2)
        self.assertEqual(viewer.photo.width(),334)
        host.win.destroy()
        self.assertIsNone(viewer.document)

    @unittest.skipUnless(sys.platform == "darwin", "Native macOS navigation")
    def test_native_search_shortcuts_and_pdf_wheel_page_navigation(self):
        self.assertTrue(self.root.bind("<Command-f>"))
        self.assertTrue(self.root.bind("<Control-f>"))
        self.assertEqual(tk.ttk.Style(self.root).theme_use(), "aqua")
        host = self.window("pdf-reader")
        viewer = host.special
        viewer.document = fitz.open()
        for _ in range(2):
            viewer.document.new_page(width=100, height=120)
        viewer.go(0)
        viewer.canvas.yview_moveto(1)
        viewer._wheel_page(SimpleNamespace(delta=-1))
        self.assertEqual(viewer.page, 1)
        viewer.canvas.yview_moveto(0)
        viewer._wheel_page(SimpleNamespace(delta=1))
        self.assertEqual(viewer.page, 0)
        host.win.destroy()
        self.assertIsNone(viewer.document)

    def test_annotation_undo_and_original_pixel_output(self):
        path=Path(self.temp.name)/"sample.png"
        Image.new("RGB",(200,150),"white").save(path)
        host=self.window("annotate")
        editor=host.special
        editor._open(path)
        editor.strokes=[("矩形",[(10,10),(100,100)],"#ff0000",3,""),
                        ("文字",[(30,30),(30,30)],"#0000ff",3,"文字")]
        editor.redraw_annotations()
        self.assertEqual(editor.rendered.getpixel((10,10)),(255,0,0))
        editor.undo();self.assertEqual(len(editor.strokes),1)
        editor.save()
        with Image.open(host.outdir()/"annotated.png") as image:
            self.assertEqual(image.size,(200,150))
            self.assertEqual(image.getpixel((10,10)),(255,0,0))
        host.win.destroy()

    def test_background_task_returns_without_blocking_tk(self):
        host=self.window("calc")
        host.vars["expr"].set("sqrt(16)+25%")
        host.execute()
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            self.root.update()
            if not host.worker.is_alive() and host.events.empty(): break
            time.sleep(.01)
        self.assertIn("4.25",host.log.get("1.0","end"))
        self.assertEqual(float(host.progress["value"]),100)
        host.win.destroy()

    def test_dicom_window_preset_executes_from_tool_window(self):
        import pydicom
        path = Path(self.temp.name) / "windows.dcm"
        ds = pydicom.dcmread(Path(pydicom.__file__).parent / "data/test_files/MR_small.dcm")
        ds.WindowWidth, ds.WindowCenter = [1, 4096], [0, 2048]
        ds.save_as(path)
        host = self.window("dicom-preview")
        host.vars["file"].set(str(path))
        host.vars["voi-mode"].set("window")
        host.vars["voi-preset"].set("2")
        host.execute()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            self.root.update()
            if not host.worker.is_alive() and host.events.empty():
                break
            time.sleep(.01)
        self.assertIn("已导出 1 帧", host.log.get("1.0", "end"))
        images = list(host.outdir().glob("*.png"))
        self.assertEqual(len(images), 1)
        with Image.open(images[0]) as image:
            self.assertGreater(len(set(image.getdata())), 100)
        host.win.destroy()

    def test_qwen_line_mode_executes_from_ocr_window_and_retains_reference(self):
        import json
        import os
        from PIL import ImageDraw
        from officertools.engine import vlm
        from officertools.engine.pdf import _cjk_font
        stage = Path(os.environ.get("OFFICERTOOLS_OCR_STAGE",
                                    str(Path(__file__).resolve().parents[1]/".toolchain/test-ocr")))
        path = Path(self.temp.name)/"lines.png"
        canvas = Image.new("RGB", (700, 220), "white")
        draw = ImageDraw.Draw(canvas)
        for y, text in [(25, "FIRST LINE 123"), (120, "SECOND LINE 456")]:
            draw.text((30, y), text, font=_cjk_font(36), fill="black")
        canvas.save(path)
        host = self.window("ocr-image")
        self.assertEqual(host.vars["qwen-transcription"].get(), "page")
        for key, value in {"files": str(path), "engine": "qwen", "lang": "auto",
                           "layout-lang": "eng", "psm": "6", "output": "text",
                           "qwen-transcription": "lines"}.items():
            host.vars[key].set(value)
        with patch("officertools.engine.common.application_root", return_value=stage), \
                patch.object(vlm, "model_files"), \
                patch.object(vlm, "Recognizer") as recognizer:
            recognizer.return_value.__enter__.return_value.transcribe.side_effect = [
                "FIRST LINE 123\nSECOND LINE 456\nPAGE ONLY", "FIRST LINE 123", "SECOND LINE 456"]
            host.execute()
            deadline = time.monotonic()+20
            while time.monotonic() < deadline:
                self.root.update()
                if not host.worker.is_alive() and host.events.empty():
                    break
                time.sleep(.01)
            self.assertFalse(host.worker.is_alive())
        self.assertIn("整页参考正文", host.log.get("1.0", "end"))
        report = json.loads(next(host.outdir().glob("*.recognition.json")).read_text("utf-8"))
        self.assertIn("PAGE ONLY", report["page_transcript"])
        self.assertEqual(len(report["lines"]), 2)
        host.win.destroy()

    def test_dicom_overlay_can_be_enabled_and_colored_from_tool_window(self):
        import pydicom
        path = Path(self.temp.name) / "overlay.dcm"
        ds = pydicom.dcmread(Path(pydicom.__file__).parent / "data/test_files/MR_small.dcm")
        for element, vr, value in (
            (0x0010, "US", 2), (0x0011, "US", 2), (0x0040, "CS", "G"),
            (0x0050, "SS", [2, 2]), (0x0100, "US", 1), (0x0102, "US", 0),
            (0x3000, "OW", b"\x0f\0"),
        ):
            ds.add_new((0x6000, element), vr, value)
        ds.save_as(path)
        host = self.window("dicom-preview")
        host.vars["file"].set(str(path))
        host.vars["show-overlays"].set(True)
        host.vars["overlay-color"].set("#FF0000")
        host.vars["scale"].set("200")
        host.vars["scale-filter"].set("nearest")
        host.execute()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            self.root.update()
            if not host.worker.is_alive() and host.events.empty():
                break
            time.sleep(.01)
        self.assertIn("1 个独立覆盖层", host.log.get("1.0", "end"))
        output = next(host.outdir().glob("*.png"))
        with Image.open(output) as image:
            self.assertEqual(image.size, (int(ds.Columns) * 2, int(ds.Rows) * 2))
            self.assertEqual(image.getpixel((2, 2)), (255, 0, 0))
            self.assertEqual(image.getpixel((5, 5)), (255, 0, 0))
            self.assertNotEqual(image.getpixel((0, 0)), (255, 0, 0))
        host.win.destroy()

    def test_import_file_list_updates_queue_and_preserves_it_on_bad_input(self):
        root = Path(self.temp.name)
        paths = [root / name for name in ("first.dcm", "中文 空格.dcm")]
        for path in paths:
            path.write_bytes(b"fixture")
        source = root / "list.txt"
        source.write_text("\n".join([path.name for path in paths] + [paths[0].name]), encoding="utf-8")
        host = self.window("dicom-preview")
        with patch.object(filedialog, "askopenfilename", return_value=str(source)):
            host.import_file_list(host.vars["file"])
        self.assertEqual(host.vars["file"].get().split("|"), [str(path.resolve()) for path in paths])
        self.assertIn("添加 2 个文件，忽略 1 个重复路径", host.log.get("1.0", "end"))
        previous = host.vars["file"].get()
        source.write_text(paths[0].name + "\nmissing.dcm", encoding="utf-8")
        with patch.object(filedialog, "askopenfilename", return_value=str(source)), \
                patch.object(messagebox, "showerror") as error:
            host.import_file_list(host.vars["file"])
            error.assert_called_once()
        self.assertEqual(host.vars["file"].get(), previous)
        self.assertIn("第 2 行", host.log.get("1.0", "end"))
        host.win.destroy()

    def test_acr_embedded_overlay_and_manual_origin_execute_from_tool_window(self):
        import struct
        import pydicom

        path = Path(self.temp.name) / "legacy-overlay.dcm"
        ds = pydicom.dcmread(Path(pydicom.__file__).parent / "data/test_files/MR_small.dcm")
        ds.RecognitionCode = "ACR-NEMA 1.0"
        ds.Rows, ds.Columns, ds.BitsAllocated, ds.BitsStored = 2, 2, 16, 12
        ds.HighBit, ds.PixelRepresentation = 11, 0
        del ds.SamplesPerPixel
        del ds.PhotometricInterpretation
        ds.PixelData = struct.pack("<4H", 4096, 1, 2, 4099)
        ds["PixelData"].VR = "OW"
        for element, vr, value in (
            (0x0010, "US", 2), (0x0011, "US", 2), (0x0040, "CS", "G"),
            (0x0050, "SS", [23601, 8241]), (0x0100, "US", 16), (0x0102, "US", 12),
        ):
            ds.add_new((0x6000, element), vr, value)
        ds.save_as(path)
        original = path.read_bytes()
        host = self.window("dicom-preview")
        self.assertEqual(host.vars["acr-nema"].get(), "0")
        self.assertEqual(host.vars["show-overlays"].get(), "0")
        host.vars["file"].set(str(path))
        host.vars["acr-nema"].set(True)
        host.vars["show-overlays"].set(True)
        host.vars["overlay-origin"].set("1,1")
        host.vars["overlay-color"].set("#00FF00")
        host.execute()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            self.root.update()
            if not host.worker.is_alive() and host.events.empty():
                break
            time.sleep(.01)
        self.assertIn("1 个嵌入覆盖层", host.log.get("1.0", "end"))
        self.assertIn("手动指定原点", host.log.get("1.0", "end"))
        with Image.open(next(host.outdir().glob("*.png"))) as image:
            self.assertEqual(image.getpixel((0, 0)), (0, 255, 0))
            self.assertEqual(image.getpixel((1, 1)), (0, 255, 0))
        self.assertEqual(path.read_bytes(), original)
        host.win.destroy()

    def test_slideshow_project_restores_order_and_export_settings(self):
        host = self.window("slideshow")
        root = Path(self.temp.name)
        paths = [root / name for name in ("second.png", "first.png")]
        for index, path in enumerate(paths):
            Image.new("RGB", (80, 60), ("red", "blue")[index]).save(path)
        host.vars["files"].set("|".join(str(path) for path in paths))
        host.vars["interval"].set("2.5")
        host.vars["format"].set("scr")
        host.vars["transition"].set("wipe-left")
        host.vars["transition-duration"].set("0.4")
        project = root / "slides.json"
        with patch.object(filedialog, "asksaveasfilename", return_value=str(project)):
            host.slideshow_project(save=True)
        import json
        data = json.loads(project.read_text())
        self.assertEqual(data["files"], ["second.png", "first.png"])
        host.vars["files"].set("")
        host.vars["format"].set("html")
        host.vars["transition"].set("cut")
        with patch.object(filedialog, "askopenfilename", return_value=str(project)):
            host.slideshow_project()
        self.assertEqual(host.vars["files"].get(), "|".join(str(path.resolve()) for path in paths))
        self.assertEqual(host.vars["format"].get(), "scr")
        self.assertEqual(host.vars["interval"].get(), "2.5")
        self.assertEqual(host.vars["transition"].get(), "wipe-left")
        self.assertEqual(host.vars["transition-duration"].get(), "0.4")
        paths[1].unlink()
        before = host.values()
        with patch.object(filedialog, "askopenfilename", return_value=str(project)), \
             patch.object(messagebox, "showerror") as error:
            host.slideshow_project()
        self.assertIn("素材不存在", error.call_args.args[1])
        self.assertEqual(host.values(), before)
        host.win.destroy()

    def test_slideshow_per_picture_apply_all_and_queue_reorder(self):
        import json
        from officertools.engine.slideshow_effects import EFFECT_LABELS, EFFECTS, slides
        from officertools.engine.common import Job
        host = self.window("slideshow")
        field = next(field for field in host.tool.fields if field.key == "transition")
        self.assertEqual(field.options, EFFECTS)
        root = Path(self.temp.name)
        paths = [root / name for name in ("one.png", "two.png")]
        for path in paths:
            Image.new("RGB", (80, 60), "red").save(path)
        host.vars["files"].set("|".join(map(str, paths)))
        host.slideshow_settings()
        editor = host.slideshow_editor
        editor.vars["interval"].set("2")
        editor.vars["transition"].set(EFFECT_LABELS[EFFECTS.index("slide-down")])
        editor.vars["transition-duration"].set(".4")
        editor.apply()
        self.assertEqual(len(json.loads(host.vars["slide-settings"].get())), 1)
        host.vars["files"].set("|".join(map(str, reversed(paths))))
        actual = slides(Job("slideshow", host.values(), host.outdir()))
        self.assertEqual([item["effect"] for item in actual], ["fade", "slide-down"])
        editor.apply(True)
        self.assertEqual(len(json.loads(host.vars["slide-settings"].get())), 2)
        self.assertEqual([item["effect"] for item in slides(Job("slideshow", host.values(), host.outdir()))],
                         ["slide-down", "slide-down"])
        editor.reset()
        self.assertEqual(json.loads(host.vars["slide-settings"].get()), [])
        host.win.destroy()

    def test_slideshow_layout_preview_apply_and_project_restore(self):
        host = self.window("slideshow")
        root = Path(self.temp.name)
        for name in ("slide.png", "background.png"):
            Image.new("RGB", (80, 60), "red").save(root / name)
        host.vars["files"].set(str(root / "slide.png"))
        host.slideshow_layout()
        editor = host.slideshow_layout_editor
        editor.vars["background-image"].set(str(root / "background.png"))
        editor.vars["background-color"].set("#234567")
        editor.vars["border-width"].set("8")
        editor.vars["image-aspect"].set("0")
        editor.render()
        self.assertIn("1920×1080", editor.status.get())
        self.assertTrue(editor.preview.cget("image"))
        editor.apply()
        self.assertEqual(host.vars["border-width"].get(), "8")
        project = root / "layout.json"
        with patch.object(filedialog, "asksaveasfilename", return_value=str(project)):
            host.slideshow_project(save=True)
        host.vars["background-image"].set("")
        host.vars["image-aspect"].set("1")
        with patch.object(filedialog, "askopenfilename", return_value=str(project)):
            host.slideshow_project()
        self.assertEqual(host.vars["background-image"].get(), str((root / "background.png").resolve()))
        self.assertEqual(host.vars["image-aspect"].get(), "0")
        host.win.destroy()

    def test_slideshow_compression_preview_cancel_apply_and_project(self):
        import json
        host = self.window("slideshow")
        source = Path(self.temp.name) / "photo.png"
        Image.new("RGBA", (400, 200), (255, 0, 0, 128)).save(source)
        host.vars["files"].set(str(source))
        host.vars["image-edits"].set(json.dumps([{"file": str(source), "operations": [
            {"kind": "crop", "box": [0, 0, 200, 200]}]}]))
        host.slideshow_compression()
        editor = host.slideshow_compression_editor
        editor.vars["image-compress"].set("1")
        editor.vars["image-preset"].set("custom")
        editor.vars["image-max-width"].set("100")
        editor.vars["image-max-height"].set("80")
        editor.render()
        self.assertIn("200×200 → 80×80", editor.status.get())
        self.assertTrue(editor.preview.cget("image"))
        editor.close()
        self.assertEqual(host.vars["image-compress"].get(), "0")
        host.slideshow_compression()
        editor = host.slideshow_compression_editor
        editor.vars["image-compress"].set("1")
        editor.vars["image-preset"].set("custom")
        editor.vars["image-max-width"].set("100")
        editor.vars["image-max-height"].set("80")
        editor.apply()
        self.assertEqual(host.vars["image-max-height"].get(), "80")
        host.vars["image-scale"].set("0")
        host.slideshow_layout()
        editor = host.slideshow_layout_editor
        editor.render()
        self.assertIn("80×80", editor.status.get())
        editor.close()
        project = Path(self.temp.name) / "compressed.json"
        with patch.object(filedialog, "asksaveasfilename", return_value=str(project)):
            host.slideshow_project(save=True)
        host.vars["image-compress"].set("0")
        with patch.object(filedialog, "askopenfilename", return_value=str(project)):
            host.slideshow_project()
        self.assertEqual(host.vars["image-compress"].get(), "1")
        self.assertEqual(host.vars["image-max-height"].get(), "80")
        data = json.loads(project.read_text())
        data["settings"] = {}
        data["version"] = 4
        project.write_text(json.dumps(data))
        with patch.object(filedialog, "askopenfilename", return_value=str(project)):
            host.slideshow_project()
        self.assertEqual(host.vars["image-compress"].get(), "0")
        host.win.destroy()

    def test_slideshow_transition_preview_scrub_replay_and_cancel_on_close(self):
        from officertools.engine.slideshow_effects import EFFECTS, EFFECT_LABELS
        host = self.window("slideshow")
        paths = [Path(self.temp.name) / (color + ".png") for color in ("red", "blue")]
        for color, path in zip(("red", "blue"), paths):
            Image.new("RGB", (160, 90), color).save(path)
        host.vars["files"].set("|".join(map(str, paths)))
        host.vars["width"].set("160")
        host.vars["height"].set("90")
        host.slideshow_settings()
        editor = host.slideshow_editor
        editor.listing.selection_clear(0, "end")
        editor.listing.selection_set(1)
        editor.select()
        editor.vars["transition"].set(EFFECT_LABELS[EFFECTS.index("close-horizontal")])
        editor.vars["transition-duration"].set(".1")
        editor.scrub(50)
        self.assertEqual(editor.rendered.getpixel((80, 45)), (255, 0, 0))
        self.assertEqual(editor.rendered.getpixel((10, 45)), (0, 0, 255))
        self.assertIsNone(editor.preview_after)
        editor.play_preview()
        deadline = time.monotonic() + 2
        while editor.preview_after and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        self.assertEqual(editor.progress.get(), 100)
        self.assertEqual(editor.rendered.getpixel((80, 45)), (0, 0, 255))
        editor.play_preview()
        editor.close()
        self.assertIsNone(editor.preview_after)
        host.win.destroy()

    def test_slideshow_step_preview_pause_resume_and_project_restore(self):
        from officertools.engine.slideshow_timing import LABELS
        host = self.window("slideshow")
        paths = [Path(self.temp.name) / (color + ".png") for color in ("red", "blue")]
        for path, color in zip(paths, ("red", "blue")):
            Image.new("RGB", (160, 90), color).save(path)
        host.vars["files"].set("|".join(map(str, paths)))
        host.vars["width"].set("160")
        host.vars["height"].set("90")
        host.vars["transition-timing"].set("step")
        self.assertEqual(host.slideshow_timing_label.get(), LABELS[1])
        host.vars["transition-step"].set("25")
        host.vars["transition-delay"].set("60")
        host.vars["transition-exact"].set("0")
        host.slideshow_settings()
        editor = host.slideshow_editor
        editor.listing.selection_clear(0, "end")
        editor.listing.selection_set(1)
        editor.select()
        editor.play_preview()
        deadline = time.monotonic() + 2
        while editor.progress.get() == 0 and time.monotonic() < deadline:
            # update() drains the entire queue. A slow repaint can let the
            # second timer fire before we get a chance to pause the first.
            if not self.root.tk.dooneevent(_tkinter.DONT_WAIT):
                time.sleep(.005)
        self.assertEqual(editor.progress.get(), 25)
        editor.stop_preview()
        paused_pixel = editor.rendered.getpixel((80, 45))
        until = time.monotonic() + .15
        while time.monotonic() < until:
            self.root.update()
            time.sleep(.005)
        self.assertEqual(editor.progress.get(), 25)
        self.assertEqual(editor.rendered.getpixel((80, 45)), paused_pixel)
        editor.resume_preview()
        deadline = time.monotonic() + 2
        while editor.preview_after and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.005)
        self.assertEqual(editor.progress.get(), 100)
        self.assertEqual(editor.rendered.getpixel((80, 45)), (0, 0, 255))
        editor.apply()
        editor.close()
        project = Path(self.temp.name) / "step.json"
        with patch.object(filedialog, "asksaveasfilename", return_value=str(project)):
            host.slideshow_project(save=True)
        host.vars["transition-timing"].set("duration")
        with patch.object(filedialog, "askopenfilename", return_value=str(project)):
            host.slideshow_project()
        self.assertEqual(host.vars["transition-timing"].get(), "step")
        self.assertEqual(host.slideshow_timing_label.get(), LABELS[1])
        host.slideshow_settings()
        self.assertEqual(host.slideshow_editor.vars["transition-timing"].get(), LABELS[1])
        host.win.destroy()

    def test_slideshow_region_choices_preview_and_project_use_original_pixels(self):
        import hashlib
        import json
        from officertools.engine.slideshow_effects import EFFECTS, EFFECT_LABELS
        rows = [row for name in ("slideshow_original_blinds.json", "slideshow_original_rectangular.json",
                                "slideshow_original_bars.json", "slideshow_original_intersection.json",
                                "slideshow_original_polygons.json")
                for row in json.loads((Path(__file__).parent / "fixtures" / name).read_text())["records"]]
        rows += [row for row in json.loads((Path(__file__).parent /
                                           "fixtures/slideshow_original_random.json").read_text())["records"]
                 if row["seed_kind"] == "bitmap-crc32"]
        rows = [row for row in rows if row["size"] == [65, 49]]
        host = self.window("slideshow")
        paths = [Path(self.temp.name) / (name + ".png") for name in ("before", "after")]
        for index, path in enumerate(paths):
            image = Image.new("RGB", (65, 49))
            image.putdata([((x*7+y*23+41)%256, (x*29+y*5+89)%256, (x*11+y*31+173)%256)
                           if index else ((x*17+y*11)%256, (x*3+y*19)%256, (x*13+y*7)%256)
                           for y in range(49) for x in range(65)])
            image.save(path)
        host.vars["files"].set("|".join(map(str, paths)))
        host.vars["width"].set("65")
        host.vars["height"].set("49")
        host.slideshow_settings()
        editor = host.slideshow_editor
        editor.listing.selection_clear(0, "end")
        editor.listing.selection_set(1)
        editor.select()
        for row in rows:
            with self.subTest(effect=row["effect"], progress=row["progress"]):
                editor.vars["transition"].set(EFFECT_LABELS[EFFECTS.index(row["effect"])])
                editor.scrub(row["progress"])
                self.assertEqual(hashlib.sha256(editor.rendered.tobytes()).hexdigest(), row["sha256"])
        editor.apply()
        editor.close()
        project = Path(self.temp.name) / "regions.json"
        with patch.object(filedialog, "asksaveasfilename", return_value=str(project)):
            host.slideshow_project(save=True)
        host.vars["slide-settings"].set("")
        with patch.object(filedialog, "askopenfilename", return_value=str(project)):
            host.slideshow_project()
        host.slideshow_settings()
        editor = host.slideshow_editor
        editor.listing.selection_clear(0, "end")
        editor.listing.selection_set(1)
        editor.select()
        self.assertEqual(editor.vars["transition"].get(), EFFECT_LABELS[EFFECTS.index(rows[-1]["effect"])])
        editor.close()
        host.win.destroy()

    def test_slideshow_random_preview_releases_buffers_at_end_and_parent_destroy(self):
        from officertools.engine.slideshow_effects import EFFECTS, EFFECT_LABELS
        for action in ("complete", "parent-destroy"):
            with self.subTest(action=action):
                host = self.window("slideshow")
                paths = [Path(self.temp.name) / (color + ".png") for color in ("red", "blue")]
                for path, color in zip(paths, ("red", "blue")):
                    Image.new("RGB", (160, 90), color).save(path)
                host.vars["files"].set("|".join(map(str, paths)))
                host.vars["width"].set("160")
                host.vars["height"].set("90")
                host.slideshow_settings()
                editor = host.slideshow_editor
                editor.vars["transition"].set(EFFECT_LABELS[EFFECTS.index("dissolve")])
                editor.scrub(50)
                plan, frames, rendered = editor.random_state, editor.frames, editor.rendered
                self.assertIsNotNone(plan.thresholds)
                if action == "complete":
                    editor.scrub(100)
                    self.assertIsNone(editor.random_state)
                    self.assertIsNone(plan.thresholds)
                    self.assertEqual(editor.rendered.tobytes(), editor.frames[1].tobytes())
                    host.win.destroy()
                else:
                    editor.play_preview()
                    host.win.destroy()
                    self.assertIsNone(editor.preview_after)
                    self.assertIsNone(editor.random_state)
                    self.assertIsNone(plan.thresholds)
                    self.assertIsNone(editor.frames)
                    for image in frames + [rendered]:
                        with self.assertRaises(ValueError):
                            image.getpixel((0, 0))

    def test_slideshow_pixelate_controls_scrub_pause_reverse_and_close(self):
        import hashlib
        from tests.test_slideshow_pixelate import fixture, patterns
        from officertools.engine.slideshow_effects import EFFECTS, EFFECT_LABELS
        sequences = [row for row in fixture()["sequences"] if row["size"] == [31, 19]]
        before, after = patterns(31, 19)
        files = [Path(self.temp.name)/"pixelate-before.png", Path(self.temp.name)/"pixelate-after.png"]
        before.save(files[0])
        after.save(files[1])
        before.close()
        after.close()
        host = self.window("slideshow")
        for key, value in {"files":"|".join(map(str,files)), "width":"31", "height":"19"}.items():
            host.vars[key].set(value)
        host.slideshow_settings()
        editor = host.slideshow_editor
        editor.window.withdraw()
        editor.listing.selection_clear(0,"end")
        editor.listing.selection_set(1)
        editor.select()
        editor.stop_preview()
        editor.loading=True
        editor.vars["transition"].set(EFFECT_LABELS[EFFECTS.index("pixelate")])
        editor.vars["transition-timing"].set("按原版百分比步进")
        editor.loading=False
        # The completed transition releases state. Check reverse setter calls
        # within an active transition, before the explicit 100% completion.
        sequence = next(row for row in sequences if row["percentages"][:4] == [0,60,50,41])
        for percent, row in zip(sequence["percentages"], sequence["frames"]):
            if percent == 100:
                break
            editor.scrub(str(percent))
            self.assertEqual(hashlib.sha256(editor.rendered.tobytes()).hexdigest(),row["sha256"])
            self.assertEqual((editor.photo.width(),editor.photo.height()),(31,19))
            if percent:
                retained = editor.random_state
                pixel = retained.current.copy()
                editor.stop_preview()
                self.assertTrue((pixel == retained.current).all())
        editor.release_random()
        editor.loading=True
        editor.vars["transition-timing"].set("按转场时长")
        editor.loading=False
        continuous=next(row for row in sequences if row["percentages"] == list(range(101)))
        for percent in (25,50,50,80,20,0,60):
            editor.scrub(str(percent))
            self.assertEqual(hashlib.sha256(editor.rendered.tobytes()).hexdigest(),
                             continuous["frames"][percent]["sha256"])
        state=editor.random_state
        editor.scrub("100")
        self.assertIsNone(editor.random_state)
        self.assertIsNone(state.current)
        editor.scrub("50")
        state=editor.random_state
        host.win.destroy()
        self.assertIsNone(state.current)
        self.assertIsNone(editor.frames)
        self.assertIsNone(editor.preview_after)

    def test_slideshow_uneven_scrub_pixels_pause_and_replay_seed(self):
        import hashlib
        import json
        from officertools.engine.slideshow_effects import EFFECTS, EFFECT_LABELS
        from tests.test_slideshow_random import patterns
        sequences = []
        for name in ("slideshow_original_uneven.json", "slideshow_original_speckle.json"):
            reference = json.loads((Path(__file__).parent / "fixtures" / name).read_text())
            sequences.extend(row for row in reference["sequences"] if row["size"] == [31, 19]
                             and row["percentages"][:5] == [0, 1, 1, 10, 25])
        self.assertEqual(len(sequences), 22)
        before, after = patterns(31, 19)
        files = [Path(self.temp.name)/"uneven-before.png", Path(self.temp.name)/"uneven-after.png"]
        before.save(files[0])
        after.save(files[1])
        before.close()
        after.close()
        host = self.window("slideshow")
        for key, value in {"files": "|".join(map(str, files)), "width": "31", "height": "19"}.items():
            host.vars[key].set(value)
        host.slideshow_settings()
        editor = host.slideshow_editor
        editor.window.withdraw()
        editor.listing.selection_clear(0, "end")
        editor.listing.selection_set(1)
        editor.select()
        editor.stop_preview()
        editor.loading = True
        editor.vars["transition-timing"].set("按原版百分比步进")
        editor.loading = False
        for sequence in sequences:
            editor.loading = True
            editor.vars["transition"].set(EFFECT_LABELS[EFFECTS.index(sequence["effect"])])
            editor.loading = False
            editor.release_random()
            for percent, row in zip(sequence["percentages"], sequence["frames"]):
                editor.scrub(str(percent))
                self.assertEqual(hashlib.sha256(editor.rendered.tobytes()).hexdigest(), row["sha256"],
                                 (sequence["effect"], percent))
                self.assertEqual(editor.photo.width(), 31)
                self.assertEqual(editor.photo.height(), 19)
                if 0 < percent < 100:
                    self.assertEqual(editor.random_state.seed, row["seed_after"])
                    seed = editor.random_state.seed
                    editor.stop_preview()
                    self.assertEqual(editor.random_state.seed, seed)
            editor.scrub("50")
            editor.play_preview()
            editor.stop_preview()
            self.assertIsNone(editor.random_state)
            editor.scrub("1")
            self.assertEqual(editor.random_state.seed, sequence["frames"][1]["seed_after"])
        state = editor.random_state
        host.win.destroy()
        self.assertEqual(state.copies, ())

    def test_slideshow_duration_scrub_seek_and_pause_match_original_one_percent_sequence(self):
        import hashlib
        import json
        from officertools.engine.slideshow_effects import EFFECTS, EFFECT_LABELS
        from tests.test_slideshow_random import patterns
        sequences = []
        for name in ("slideshow_original_uneven.json", "slideshow_original_speckle.json"):
            reference = json.loads((Path(__file__).parent / "fixtures" / name).read_text())
            sequences.extend(row for row in reference["sequences"] if row["size"] == [65, 49]
                             and row["percentages"] == list(range(101)))
        self.assertEqual(len(sequences), 22)
        before, after = patterns(65, 49)
        files = [Path(self.temp.name)/"duration-before.png", Path(self.temp.name)/"duration-after.png"]
        before.save(files[0])
        after.save(files[1])
        before.close()
        after.close()
        host = self.window("slideshow")
        for key, value in {"files": "|".join(map(str, files)), "width": "65", "height": "49"}.items():
            host.vars[key].set(value)
        host.slideshow_settings()
        editor = host.slideshow_editor
        editor.window.withdraw()
        editor.listing.selection_clear(0, "end")
        editor.listing.selection_set(1)
        editor.select()
        editor.stop_preview()
        editor.loading = True
        editor.vars["transition-timing"].set("按转场时长")
        editor.loading = False
        for sequence in sequences:
            editor.loading = True
            editor.vars["transition"].set(EFFECT_LABELS[EFFECTS.index(sequence["effect"])])
            editor.loading = False
            editor.release_random()
            for percent in (50, 50, 10, 0, 99, 25, 100, 0, 1):
                editor.scrub(str(percent))
                expected = sequence["frames"][percent]
                self.assertEqual(hashlib.sha256(editor.rendered.tobytes()).hexdigest(), expected["sha256"],
                                 (sequence["effect"], percent))
                if 0 < percent < 100:
                    self.assertEqual(editor.random_state.seed, expected["seed_after"])
                    seed = editor.random_state.seed
                    editor.stop_preview()
                    self.assertEqual(editor.random_state.seed, seed)

    def test_slideshow_picture_crop_batch_undo_and_portable_restore(self):
        import json
        from types import SimpleNamespace
        from officertools.engine.slideshow_edits import edits
        host = self.window("slideshow")
        paths = [Path(self.temp.name) / name for name in ("picture.png", "second.png")]
        for path in paths:
            Image.new("RGBA", (200, 120), (255, 0, 0, 200)).save(path)
        source_bytes = [path.read_bytes() for path in paths]
        host.vars["files"].set("|".join(map(str, paths)))
        host.slideshow_images()
        editor = host.slideshow_image_editor
        self.root.update()
        editor.zoom.set("100%")
        editor.draw()
        x, y = editor.origin
        editor.crop_start(SimpleNamespace(x=x + 20, y=y + 10))
        editor.crop_end(SimpleNamespace(x=x + 180, y=y + 110))
        self.assertEqual(editor.crop_box, [20, 10, 180, 110])
        editor.crop()

        def finish():
            deadline = time.monotonic() + 10
            while editor.busy and time.monotonic() < deadline:
                self.root.update()
                time.sleep(.01)
            self.assertFalse(editor.busy)

        finish()
        self.assertEqual(editor.image.size, (160, 100))
        editor.listing.selection_set(0, 1)
        editor.apply_operation({"kind": "rotate", "angle": 90, "smooth": True})
        finish()
        self.assertEqual(editor.image.size, (100, 160))
        self.assertEqual([len(value) for value in edits(host.vars["image-edits"].get()).values()], [2, 1])
        editor.undo()
        self.assertEqual(editor.image.size, (160, 100))
        editor.redo()
        self.assertEqual(editor.image.size, (100, 160))
        editor.reset(True)
        self.assertEqual(json.loads(host.vars["image-edits"].get()), [])
        editor.undo()
        self.assertEqual(editor.image.size, (100, 160))
        project = Path(self.temp.name) / "edited.json"
        with patch.object(filedialog, "asksaveasfilename", return_value=str(project)):
            host.slideshow_project(save=True)
        editor.close()
        host.vars["image-edits"].set("[]")
        with patch.object(filedialog, "askopenfilename", return_value=str(project)):
            host.slideshow_project()
        host.slideshow_images()
        editor = host.slideshow_image_editor
        self.assertEqual(editor.image.size, (100, 160))
        editor.undo()
        self.assertEqual(editor.image.size, (160, 100))
        self.assertEqual([path.read_bytes() for path in paths], source_bytes)
        editor.close()
        host.win.destroy()

    def test_slideshow_picture_cancel_is_atomic_and_preserves_timing(self):
        import json
        import threading
        host = self.window("slideshow")
        path = Path(self.temp.name) / "picture.png"
        Image.new("RGB", (200, 120), "red").save(path)
        host.vars["files"].set(str(path))
        timing = json.dumps([{"file": str(path), "interval": "3"}])
        host.vars["slide-settings"].set(timing)
        host.slideshow_images()
        editor = host.slideshow_image_editor
        started = threading.Event()
        from officertools import slideshow_image_ui
        original = slideshow_image_ui.prepared_image
        def blocked(item, check):
            started.set()
            deadline = time.monotonic() + 5
            while not editor.cancel.is_set() and time.monotonic() < deadline:
                time.sleep(.005)
            check()
            return original(item, check)
        with patch.object(slideshow_image_ui, "prepared_image", side_effect=blocked):
            editor.apply_operation({"kind": "grayscale"})
            self.assertTrue(started.wait(2))
            editor.cancel.set()
            deadline = time.monotonic() + 5
            while editor.busy and time.monotonic() < deadline:
                self.root.update()
                time.sleep(.01)
        self.assertFalse(editor.busy)
        self.assertEqual(host.vars["image-edits"].get(), "[]")
        self.assertEqual(host.vars["slide-settings"].get(), timing)
        self.assertIn("取消", editor.status.get())
        editor.close()
        host.win.destroy()

    def test_slideshow_batch_deskew_corrects_both_directions(self):
        from PIL import ImageDraw
        from officertools.engine.pdf.analysis import estimate_angle
        host = self.window("slideshow")
        clean = Image.new("RGB", (300, 360), "white")
        draw = ImageDraw.Draw(clean)
        for y in range(40, 330, 22):
            for x in range(35, 260, 21):
                draw.rectangle((x, y, x + 13, y + 3), fill="black")
        paths = [Path(self.temp.name) / name for name in ("left.png", "right.png")]
        for path, angle in zip(paths, (-4, 4)):
            clean.rotate(angle, expand=True, fillcolor="white").save(path)
        host.vars["files"].set("|".join(map(str, paths)))
        host.slideshow_images()
        editor = host.slideshow_image_editor
        editor.listing.selection_set(0, 1)
        editor.maximum.set("8")
        editor.deskew()
        deadline = time.monotonic() + 15
        while editor.busy and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        self.assertFalse(editor.busy)
        from officertools.engine.slideshow_edits import edits, prepared_image
        changes = edits(host.vars["image-edits"].get())
        for path, expected in zip(paths, (4, -4)):
            operations = changes[str(path.resolve())]
            self.assertAlmostEqual(operations[0]["angle"], expected, delta=.4)
            image = prepared_image({"file": path, "edits": operations})
            white = Image.new("RGBA", image.size, "white")
            white.alpha_composite(image)
            self.assertAlmostEqual(estimate_angle(white, 8), 0, delta=.3)
        editor.close()
        host.win.destroy()


if __name__=="__main__": unittest.main()
