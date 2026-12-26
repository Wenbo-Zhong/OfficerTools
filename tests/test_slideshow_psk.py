import hashlib
import io
import json
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
import zipfile

from PIL import Image

from officertools.engine.slideshow_project import load_project
from officertools.engine.common import Job
from officertools.engine.slideshow_effects import slides
from officertools.engine.slideshow_psk import read_project, import_project, original_timing


def fixture(path, extra=None, *, configure=None):
    root = ET.Element("PhotoSlideshow")
    configs = ET.SubElement(root, "Configs")
    for key, value in {"Center": "-1", "StretchShrink": "0", "AspectRatio": "-1",
                       "BackgroundColor": str(0x563412), "FrameColor": str(0xCCBBAA),
                       "FrameWidth": "3", "BackgroundMode": "3", "BackgroundImage": r"C:\old\bg.png",
                       "ImageLoop": "0", "MusicLoop": "-1", "CompressImage": "-1",
                       "CompressWidth": "120", "CompressHeight": "90",
                       "DisplayInterval": "1", "ProgressStep": "3", "ProgressInterval": "30"}.items():
        ET.SubElement(configs, key).text = value
    images = ET.SubElement(root, "Images")
    for effect in ("Reveal from right", "Unknown original effect"):
        ET.SubElement(images, "Image", OldImage="original.jpg", NewImage=r"C:\old\photo.png",
                      NewImageName=r"C:\old\photo.png").text = effect
    music = ET.SubElement(root, "Musics")
    ET.SubElement(music, "Music", OldMusic="track.wav", NewMusicName=r"C:\old\track.wav").text = "track"
    if configure:
        configure(root)
    image = io.BytesIO()
    Image.new("RGB", (80, 60), "#123456").save(image, "PNG")
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("photo_slideshow.xml", ET.tostring(root, encoding="utf-8"))
        archive.writestr("photo.png", image.getvalue())
        archive.writestr("bg.png", image.getvalue())
        archive.writestr("track.wav", b"music bytes retained without rewriting")
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
    return image.getvalue()


class PskImportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.source = self.root / "original.psk"
        self.image = fixture(self.source)
        self.mapping = {"Reveal from right": "wipe-left", "Unknown original effect": "fade"}

    def test_music_text_fallback_uses_only_unique_archived_tracks_in_xml_order(self):
        def configure(root):
            music = root.find("Musics")
            music[0].set("NewMusicName", r"C:\失效\旧名字.wav")
            music[0].text = "\n  D:\\音乐\\曲目.wav\n"
            ET.SubElement(music, "Music").text = "track.wav"
            ET.SubElement(music, "Music").text = "曲目.wav"

        fixture(self.source, {"音乐/曲目.wav": b"second"}, configure=configure)
        plan = read_project(self.source)
        self.assertEqual(plan.music, ["音乐/曲目.wav", "track.wav", "音乐/曲目.wav"])
        values = import_project(plan, self.root / "导入", self.mapping, "2", ".5")
        self.assertEqual([Path(name).read_bytes() for name in values["music"].split("|")],
                         [b"second", b"music bytes retained without rewriting", b"second"])
        fixture(self.source, {"一/曲目.wav": b"a", "二/曲目.wav": b"b"}, configure=configure)
        with self.assertRaisesRegex(ValueError, "同名不唯一"):
            read_project(self.source)
        (self.root / "曲目.wav").write_bytes(b"external")
        fixture(self.source, configure=configure)
        with self.assertRaisesRegex(ValueError, "素材缺失"):
            read_project(self.source)

    def test_original_steps_and_exact_timing_survive_moving_project(self):
        for exact in ("-1", "0"):
            fixture(self.source, configure=lambda root: setattr(
                ET.SubElement(root.find("Configs"), "ExactTiming"), "text", exact))
            plan = read_project(self.source)
            directory = self.root / ("导入" + exact)
            import_project(plan, directory, self.mapping, "4", ".5", use_original_timing=True)
            moved = directory.rename(self.root / ("搬移" + exact))
            loaded = load_project(moved / "project.json")
            items = slides(Job("slideshow", loaded, moved))
            self.assertEqual([item["duration"] for item in items], [1.02, 1.02])
            self.assertEqual(items[0]["timing"], dict(mode="step", step=3, delay=30, exact=exact == "-1"))
            manual = import_project(plan, directory, self.mapping, "4", ".5")
            self.assertEqual(manual["transition-timing"], "duration")

    def test_relocated_nested_assets_resolve_by_complete_archive_path_only(self):
        def configure(root):
            first, second = root.findall("./Images/Image")
            first.set("NewImageName", r"C:\失效\不存在.png")
            first.set("NewImage", r"C:\旧工程\相册\甲\透明.png")
            second.set("NewImageName", r"D:\另一个路径\相册\乙\透明.png")
            track = root.find("./Musics/Music")
            track.set("NewMusicName", r"X:\失效\甲\同名.wav")
            track.text = r"D:\迁移后\乙\同名.wav"
            ET.SubElement(root.find("Musics"), "Music").text = r"D:\迁移后\乙\同名.wav"
            root.find("./Configs/BackgroundImage").text = r"X:\旧目录\相册\乙\透明.png"

        def png(color):
            stream = io.BytesIO()
            Image.new("RGBA", (8, 9), color).save(stream, "PNG")
            return stream.getvalue()

        left, right = png((10, 20, 30, 64)), png((20, 30, 40, 128))
        extra = {"相册/甲/透明.png": left, "相册/乙/透明.png": right,
                 "乙/同名.wav": b"second", "甲/同名.wav": b"first"}
        fixture(self.source, extra, configure=configure)
        plan = read_project(self.source)
        self.assertEqual(plan.music, ["甲/同名.wav", "乙/同名.wav"])
        folder = self.root / "导入"
        import_project(plan, folder, self.mapping, "4", ".5")
        moved = folder.rename(self.root / "移动后")
        values = load_project(moved / "project.json")
        self.assertEqual([Path(p).read_bytes() for p in values["files"].split("|")], [left, right])
        self.assertEqual(Path(values["background-image"]).read_bytes(), right)
        self.assertEqual([Path(p).read_bytes() for p in values["music"].split("|")], [b"first", b"second"])
        # Matching only the leaf folder cannot disambiguate a partial path.
        extra["另一个相册/甲/透明.png"] = right
        del extra["相册/甲/透明.png"]
        fixture(self.source, extra, configure=configure)
        with self.assertRaisesRegex(ValueError, "同名不唯一"):
            read_project(self.source)

    def test_partial_or_invalid_timing_requires_manual_choice(self):
        plan = read_project(self.source)
        self.assertIsNone(original_timing(plan))
        for key, value in (("ProgressStep", "26"), ("ProgressInterval", "4"), ("ExactTiming", "yes")):
            with self.subTest(key=key):
                plan = read_project(self.source)
                plan.configs.update(ExactTiming="-1")
                plan.configs[key] = value
                self.assertIsNone(original_timing(plan))
                with self.assertRaisesRegex(ValueError, "步进参数"):
                    import_project(plan, self.root / "bad", self.mapping, "4", ".7", use_original_timing=True)
                self.assertFalse((self.root / "bad").exists())

    def test_original_paths_repeated_photos_layout_and_portable_roundtrip(self):
        before = hashlib.sha256(self.source.read_bytes()).hexdigest()
        plan = read_project(self.source)
        self.assertEqual(plan.effects, list(self.mapping))
        values = import_project(plan, self.root / "imported", self.mapping, "2", ".5")
        files = values["files"].split("|")
        self.assertEqual(len(set(files)), 2)
        self.assertTrue(all(Path(file).read_bytes() == self.image for file in files))
        self.assertEqual(values["background-color"], "#123456")
        self.assertEqual(values["border-color"], "#aabbcc")
        self.assertEqual(values["image-scale"], "0")
        self.assertEqual(values["background-mode"], "center")
        self.assertEqual((values["loop"], values["music-loop"]), ("0", "1"))
        self.assertEqual((values["image-max-width"], values["image-max-height"]), ("120", "90"))
        self.assertEqual([item["transition"] for item in json.loads(values["slide-settings"])], ["wipe-left", "fade"])
        shutil.copytree(self.root / "imported", self.root / "moved")
        shutil.rmtree(self.root / "imported")
        loaded = load_project(self.root / "moved/project.json")
        self.assertTrue(all(Path(file).is_file() for file in loaded["files"].split("|")))
        self.assertEqual(Path(loaded["music"]).read_bytes(), b"music bytes retained without rewriting")
        self.assertEqual(Path(loaded["background-image"]).read_bytes(), self.image)
        original = json.loads((self.root / "moved/原版工程参数.json").read_text())
        self.assertEqual(original["configs"]["ProgressStep"], "3")
        self.assertTrue((self.root / "moved/原版工程.xml").is_file())
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).hexdigest(), before)

    def test_missing_mapping_invalid_timing_and_changed_source_do_not_write(self):
        plan = read_project(self.source)
        destination = self.root / "imported"
        for mapping, interval, duration in (({}, "2", ".5"), (self.mapping, "nan", ".5"),
                                            (self.mapping, "2", "3")):
            with self.assertRaises(ValueError):
                import_project(plan, destination, mapping, interval, duration)
            self.assertFalse(destination.exists())
        self.source.write_bytes(self.source.read_bytes() + b"changed")
        with self.assertRaisesRegex(ValueError, "已改变"):
            import_project(plan, destination, self.mapping, "2", ".5")
        self.assertFalse(destination.exists())

    def test_traversal_duplicate_basenames_and_xml_entities_are_rejected(self):
        fixture(self.source, {"../escape.png": self.image})
        with self.assertRaisesRegex(ValueError, "不安全"):
            read_project(self.source)
        fixture(self.source, {"nested/PHOTO.PNG": self.image})
        with self.assertRaisesRegex(ValueError, "同名不唯一"):
            read_project(self.source)
        with zipfile.ZipFile(self.source, "w") as archive:
            archive.writestr("photo_slideshow.xml", '<!DOCTYPE a [<!ENTITY b "bad">]><PhotoSlideshow/>')
        with self.assertRaisesRegex(ValueError, "实体"):
            read_project(self.source)
        self.assertFalse((self.root.parent / "escape.png").exists())

    def test_failed_image_decode_rolls_back_and_existing_destination_is_untouched(self):
        plan = read_project(self.source)
        destination = self.root / "imported"
        with patch("officertools.engine.slideshow_psk.Image.open", side_effect=OSError("bad image")):
            with self.assertRaisesRegex(ValueError, "无法解码"):
                import_project(plan, destination, self.mapping, "2", ".5")
        self.assertFalse(destination.exists())
        self.assertFalse(list(self.root.glob(".psk-import-*")))
        destination.mkdir()
        sentinel = destination / "keep.txt"
        sentinel.write_text("keep")
        with self.assertRaisesRegex(ValueError, "已存在"):
            import_project(plan, destination, self.mapping, "2", ".5")
        self.assertEqual(sentinel.read_text(), "keep")

    def test_gui_open_requires_effect_choices_then_restores_imported_queue(self):
        import tkinter as tk
        from officertools import ui
        from officertools.catalog import BY_ID
        from officertools.engine.slideshow_effects import EFFECT_LABELS
        fixture(self.source, configure=lambda root: setattr(
            ET.SubElement(root.find("Configs"), "ExactTiming"), "text", "-1"))
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        with patch("officertools.ui.app.load_state", return_value={"favorites": [], "recent": []}):
            app = ui.App(root)
        host = ui.ToolWindow(app, BY_ID["slideshow"])
        host.win.withdraw()
        with patch("tkinter.filedialog.askopenfilename", return_value=str(self.source)):
            host.slideshow_project()
        dialog = host.slideshow_import_dialog
        dialog.window.withdraw()
        self.assertTrue(dialog.duration_entry.instate(["disabled"]))
        dialog.timing_button.invoke()
        self.assertTrue(dialog.duration_entry.instate(["!disabled"]))
        dialog.timing_button.invoke()
        original = host.vars["files"].get()
        with patch("officertools.slideshow_import_ui.messagebox.showerror") as error:
            dialog.import_button.invoke()
            error.assert_called_once()
        self.assertEqual(host.vars["files"].get(), original)
        for var in dialog.mapping.values():
            var.set(EFFECT_LABELS[1])
        with patch("officertools.slideshow_import_ui.filedialog.askdirectory", return_value=str(self.root)):
            dialog.import_button.invoke()
        deadline = time.monotonic() + 5
        while dialog.busy and time.monotonic() < deadline:
            root.update()
            time.sleep(.01)
        self.assertFalse(dialog.busy)
        self.assertEqual(len(host.vars["files"].get().split("|")), 2)
        self.assertEqual(host.vars["background-color"].get(), "#123456")
        self.assertEqual(host.vars["transition-timing"].get(), "step")
        self.assertTrue((self.root / "original-导入/project.json").is_file())
        self.assertEqual(dialog.window.winfo_exists(), 0)

    def test_cancel_during_asset_copy_leaves_no_project(self):
        from officertools.engine.common import Cancelled
        calls = []
        def check():
            calls.append(1)
            if len(calls) == 2:
                raise Cancelled("cancel during copy")
        with self.assertRaises(Cancelled):
            import_project(read_project(self.source), self.root / "cancelled", self.mapping, "2", ".5", check)
        self.assertFalse((self.root / "cancelled").exists())
        self.assertFalse(list(self.root.glob(".psk-import-*")))


if __name__ == "__main__":
    unittest.main()
