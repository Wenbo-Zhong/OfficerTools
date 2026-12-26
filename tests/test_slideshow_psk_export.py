import gc
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import wave
import xml.etree.ElementTree as ET
import zipfile

from PIL import Image

from officertools.engine.common import Cancelled
from officertools.engine.slideshow_project import load_project
from officertools.engine.slideshow_psk import import_project, read_project, original_timing
from officertools.engine.slideshow_psk_export import export_project, extraction_directory
from test_slideshow_psk import fixture


class PskExportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.template = self.root / "template.psk"
        fixture(self.template)
        self.plan = read_project(self.template)
        self.photo = self.root / "中文图片.png"
        image = Image.new("RGBA", (80, 60), (255, 0, 0, 255))
        image.paste((0, 0, 255, 128), (40, 0, 80, 60))
        image.save(self.photo)
        self.music = self.root / "歌曲.wav"
        with wave.open(str(self.music), "wb") as audio:
            audio.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            audio.writeframes(b"\0\0" * 800)
        self.values = {"files": str(self.photo), "music": str(self.music), "interval": "3",
                       "transition": "fade", "transition-duration": ".4",
                       "background-color": "#123456", "border-color": "#aabbcc", "border-width": "3",
                       "loop": "0", "music-loop": "1", "image-scale": "0",
                       "image-center": "1", "image-aspect": "1"}
        self.directory = r"D:\用户数据\OfficeBox\PhotoSlideshow\project"
        self.effects = ["Reveal from right"]
        self.output = self.root / "portable.psk"

    def export(self, **kwargs):
        arguments = dict(template=self.plan, destination=self.output, values=self.values,
                         original_effects=self.effects, directory=self.directory)
        arguments.update(kwargs)
        return export_project(**arguments)

    def test_portable_archive_keeps_pixels_audio_order_and_explicit_original_timing(self):
        source_hashes = {p: hashlib.sha256(p.read_bytes()).hexdigest()
                         for p in (self.photo, self.music, self.template)}
        self.values["files"] = str(self.photo) + "|" + str(self.photo)
        self.effects.append("Unknown original effect")
        self.assertEqual(extraction_directory(self.plan), r"C:\old")
        self.export(timing={"DisplayInterval": "7", "ProgressStep": "5", "ProgressInterval": "20"})
        with zipfile.ZipFile(self.output) as archive:
            xml = ET.fromstring(archive.read("photo_slideshow.xml"))
            self.assertEqual([item.text for item in xml.findall("./Images/Image")], self.effects)
            for item in xml.findall("./Images/Image"):
                self.assertTrue(item.get("NewImage").startswith(self.directory + "\\"))
                self.assertEqual(item.get("NewImage"), item.get("NewImageName"))
                with Image.open(io.BytesIO(archive.read(Path(item.get("NewImage").replace("\\", "/")).name))) as image:
                    with Image.open(self.photo) as source:
                        self.assertEqual(image.tobytes(), source.tobytes())
            music = xml.find("./Musics/Music")
            self.assertEqual(music.get("Verified"), "No")
            self.assertEqual(archive.read("music-00001.wav"), self.music.read_bytes())
            self.assertEqual(archive.getinfo("image-00001.png").compress_type, zipfile.ZIP_STORED)
            self.assertEqual(archive.getinfo("photo_slideshow.xml").compress_type, zipfile.ZIP_DEFLATED)
        target = self.root / "moved" / self.output.name
        target.parent.mkdir()
        shutil.move(self.output, target)
        plan = read_project(target)
        self.assertEqual(plan.effects, self.effects)
        self.assertEqual((plan.configs["DisplayInterval"], plan.configs["ProgressStep"],
                          plan.configs["ProgressInterval"]), ("7", "5", "20"))
        self.assertEqual(plan.configs["CompressImage"], "0")
        self.assertEqual((plan.values["background-color"], plan.values["border-color"]), ("#123456", "#aabbcc"))
        self.assertEqual((plan.values["loop"], plan.values["music-loop"]), ("0", "1"))
        imported = import_project(plan, self.root / "imported",
                                  dict(zip(self.effects, ("fade", "wipe-left"))), "3", ".4")
        self.assertEqual(Path(imported["music"]).read_bytes(), self.music.read_bytes())
        self.assertEqual(load_project(self.root / "imported/project.json")["files"], imported["files"])
        self.assertTrue(all(hashlib.sha256(p.read_bytes()).hexdigest() == digest
                            for p, digest in source_hashes.items()))

    def test_edits_compression_and_background_are_materialized_once(self):
        self.values.update({"background-image": str(self.photo), "background-mode": "center",
                            "image-compress": "1", "image-preset": "custom",
                            "image-max-width": "20", "image-max-height": "20",
                            "image-edits": json.dumps([dict(file=str(self.photo), operations=[
                                {"kind": "crop", "box": [40, 0, 80, 60]},
                                {"kind": "rotate", "angle": 90, "smooth": True}])])})
        self.export()
        plan = read_project(self.output)
        self.assertEqual(plan.configs["CompressImage"], "0")
        self.assertEqual(plan.configs["BackgroundMode"], "3")
        self.assertTrue(plan.background)
        with zipfile.ZipFile(self.output) as archive:
            with Image.open(io.BytesIO(archive.read(plan.images[0]["member"]))) as image:
                self.assertEqual(image.size, (20, 13))
                self.assertEqual(image.getpixel((10, 6)), (0, 0, 255, 128))
            with Image.open(io.BytesIO(archive.read(plan.background))) as image:
                self.assertEqual(image.size, (80, 60))

    def test_player_and_editor_music_references_agree_for_same_named_tracks(self):
        second = self.root / "另一个文件夹" / self.music.name
        second.parent.mkdir()
        with wave.open(str(second), "wb") as audio:
            audio.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            audio.writeframes(b"\0\0" * 1200)
        tracks = [second, self.music, second]
        self.values["music"] = "|".join(map(str, tracks))
        self.export()
        with zipfile.ZipFile(self.output) as archive:
            nodes = ET.fromstring(archive.read("photo_slideshow.xml")).findall("./Musics/Music")
            self.assertEqual(len(nodes), len(tracks))
            for index, (node, track) in enumerate(zip(nodes, tracks), 1):
                name = f"music-{index:05d}.wav"
                self.assertEqual(node.get("OldMusic"), track.name)
                self.assertEqual(node.get("Verified"), "No")
                self.assertEqual(node.text, self.directory + "\\" + name)
                self.assertEqual(node.get("NewMusicName"), node.text)
                self.assertEqual(archive.read(name), track.read_bytes())

    def test_current_step_settings_survive_template_export_and_reimport(self):
        self.plan.configs["ExactTiming"] = "-1"
        for exact in ("0", "1"):
            settings = {"transition-timing": "step", "transition-step": "7",
                        "transition-delay": "51", "transition-exact": exact}
            self.values.update(settings)
            self.export()
            project = read_project(self.output)
            self.assertEqual(original_timing(project), settings)
            self.assertEqual(project.configs["DisplayInterval"], "1")
            values = import_project(project, self.root / ("恢复" + exact), {self.effects[0]: "fade"},
                                    "3", ".4", use_original_timing=True)
            self.assertEqual({k: values[k] for k in settings}, settings)
        self.export(timing={"ProgressStep": "5", "ExactTiming": "0"})
        self.assertEqual(original_timing(read_project(self.output)),
                         dict(settings, **{"transition-step": "5", "transition-exact": "0"}))
        before = self.output.read_bytes()
        with self.assertRaisesRegex(ValueError, "精确计时"):
            self.export(timing={"ExactTiming": "maybe"})
        self.assertEqual(self.output.read_bytes(), before)

    def test_individual_steps_keep_template_instead_of_using_first_slide(self):
        other = self.root / "另一个.png"
        shutil.copyfile(self.photo, other)
        self.plan.configs["ExactTiming"] = "0"
        self.values.update({"files": str(self.photo) + "|" + str(other),
                            "transition-timing": "step", "transition-step": "8",
                            "transition-delay": "50", "transition-exact": "1",
                            "slide-settings": json.dumps([{"file": str(other), "transition-step": "5"}])})
        self.export(original_effects=self.effects * 2)
        self.assertEqual(original_timing(read_project(self.output)),
                         {"transition-timing": "step", "transition-step": "3",
                          "transition-delay": "30", "transition-exact": "0"})

    def test_cancel_during_archive_write_preserves_destination_and_removes_temporary_files(self):
        self.output.write_bytes(b"previous project")
        def check():
            if list(self.root.glob(".psk-export-*/project.psk")):
                raise Cancelled("cancel while writing archive")
        with self.assertRaises(Cancelled):
            self.export(check=check)
        self.assertEqual(self.output.read_bytes(), b"previous project")
        self.assertFalse(list(self.root.glob(".psk-export-*")))

    def test_invalid_choices_paths_and_timing_do_not_overwrite_existing_project(self):
        self.output.write_bytes(b"previous project")
        for changes in ({"original_effects": []}, {"original_effects": ["invented effect"]},
                        {"directory": "relative/path"}, {"directory": r"C:\old\..\outside"},
                        {"timing": {"ProgressStep": "0"}}, {"timing": {"DisplayInterval": "nan"}},
                        {"timing": {"ProgressInterval": 1.5}}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.export(**changes)
            self.assertEqual(self.output.read_bytes(), b"previous project")
        before = self.photo.read_bytes()
        with self.assertRaisesRegex(ValueError, "不能覆盖"):
            self.export(destination=self.photo)
        self.assertEqual(self.photo.read_bytes(), before)
        self.values.update({"background-image": str(self.photo), "background-mode": "cover"})
        with self.assertRaisesRegex(ValueError, "仅支持"):
            self.export()
        self.assertFalse(list(self.root.glob(".psk-export-*")))

    def test_changed_template_and_same_size_music_rewrite_are_rejected(self):
        self.output.write_bytes(b"previous project")
        changed = []
        def check():
            if list(self.root.glob(".psk-export-*/project.psk")) and not changed:
                data = self.music.read_bytes()
                self.music.write_bytes(data[:-2] + b"\1\1")
                changed.append(True)
        with self.assertRaisesRegex(ValueError, "素材已改变"):
            self.export(check=check)
        self.assertEqual(self.output.read_bytes(), b"previous project")
        self.assertFalse(list(self.root.glob(".psk-export-*")))
        self.template.write_bytes(self.template.read_bytes() + b"changed")
        with self.assertRaisesRegex(ValueError, "样板已改变"):
            self.export()

    def test_windows_stat_and_fstat_may_use_different_ctime_baselines(self):
        fstat = os.fstat

        def handle_stat(fd):
            actual = fstat(fd)
            return SimpleNamespace(st_dev=actual.st_dev, st_ino=actual.st_ino,
                                   st_size=actual.st_size, st_mtime_ns=actual.st_mtime_ns,
                                   st_ctime_ns=actual.st_ctime_ns + 1)

        with patch("officertools.engine.slideshow_psk_export.os.fstat", side_effect=handle_stat):
            self.export()
        self.assertEqual(read_project(self.output).music, ["music-00001.wav"])

    def test_gui_export_requires_original_choices_and_keeps_current_queue(self):
        import tkinter as tk
        from officertools import ui
        from officertools.catalog import BY_ID
        # Reclaim prior tests' closed Tk roots on their owner thread. Otherwise
        # cyclic GC in the export worker can block in Variable.__del__.
        gc.collect()
        root = tk.Tk()
        root.withdraw()
        def cleanup():
            root.destroy()
            gc.collect()
        self.addCleanup(cleanup)
        with patch("officertools.ui.app.load_state", return_value={"favorites": [], "recent": []}):
            app = ui.App(root)
        host = ui.ToolWindow(app, BY_ID["slideshow"])
        host.win.withdraw()
        for key, value in self.values.items():
            host.vars[key].set(value)
        host.vars["transition-timing"].set("step")
        host.vars["transition-step"].set("7")
        host.vars["transition-delay"].set("51")
        host.vars["transition-exact"].set("1")
        before = host.values()
        with patch("tkinter.filedialog.askopenfilename", return_value=str(self.template)):
            host.slideshow_export_psk()
        dialog = host.slideshow_export_dialog
        dialog.window.withdraw()
        self.assertEqual(dialog.timing["ProgressStep"].get(), "7")
        self.assertEqual(dialog.timing["ProgressInterval"].get(), "51")
        self.assertTrue(dialog.exact.get())
        dialog.exact_button.invoke()
        with patch("officertools.slideshow_export_ui.messagebox.showerror") as error:
            dialog.export_button.invoke()
            error.assert_called_once()
        self.assertFalse(self.output.exists())
        for var in dialog.mapping.values():
            var.set(dialog.choices[0])
        dialog.directory.set(self.directory)
        with patch("officertools.slideshow_export_ui.filedialog.asksaveasfilename", return_value=str(self.output)):
            dialog.export_button.invoke()
        deadline = time.monotonic() + 5
        while dialog.busy and time.monotonic() < deadline:
            root.update()
            time.sleep(.01)
        self.assertFalse(dialog.busy)
        self.assertTrue(self.output.is_file())
        self.assertEqual(read_project(self.output).effects, self.effects)
        self.assertEqual(original_timing(read_project(self.output))["transition-exact"], "0")
        self.assertEqual(host.values(), before)
        self.assertEqual(dialog.window.winfo_exists(), 0)


if __name__ == "__main__":
    unittest.main()
