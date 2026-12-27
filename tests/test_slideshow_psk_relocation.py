"""Portable PSK archives with a nested project folder and repeated asset names."""
import io
import tempfile
import unittest
import wave
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from PIL import Image

from officertools.engine.slideshow_project import load_project
from officertools.engine.slideshow_psk import import_project, read_project


def make_project(path, prefix="", ambiguous="", conflict=""):
    tree = ET.Element("PhotoSlideshow")
    configs = ET.SubElement(tree, "Configs")
    ET.SubElement(configs, "BackgroundMode").text = "1"
    ET.SubElement(configs, "BackgroundImage").text = "乙/透明.png"
    images = ET.SubElement(tree, "Images")
    tracks = ET.SubElement(tree, "Musics")
    with zipfile.ZipFile(path, "x") as archive:
        for i, name in enumerate(("甲", "乙")):
            raw = io.BytesIO()
            Image.new("RGBA", (8, 9), (100+i, 50, 20, 64+i)).save(raw, "PNG")
            archive.writestr(prefix + name + "/透明.png", raw.getvalue())
            raw = io.BytesIO()
            with wave.open(raw, "wb") as sound:
                sound.setparams((1, 2, 8000, 0, "NONE", ""))
                sound.writeframes(bytes(1600*(1+i)))
            archive.writestr(prefix + name + "/同名.wav", raw.getvalue())
        for name in ("乙", "甲", "乙"):
            old = "D:\\旧工程\\" + name
            primary = "D:\\失效" if ambiguous == "image" else old
            ET.SubElement(images, "Image", NewImageName=primary + "\\透明.png",
                          NewImage=name + "/透明.png").text = name
            primary = "D:\\失效" if ambiguous == "music" else old
            track = ET.SubElement(tracks, "Music", NewMusicName=primary + "\\同名.wav")
            track.text = conflict or name + "/同名.wav"
        if conflict == "别的.wav":
            archive.writestr("别的.wav", raw.getvalue())
        archive.writestr(prefix + "photo_slideshow.xml", ET.tostring(tree, encoding="utf-8"))


class ProjectRelocationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.sample = self.root / "重新装包.psk"

    def verify_assets(self, **options):
        make_project(self.sample, **options)
        before = self.sample.read_bytes()
        source = read_project(self.sample)
        folder = self.root / "导入"
        import_project(source, folder, {"甲": "fade", "乙": "fade"}, "3", ".5")
        moved = folder.rename(self.root / "搬移后的目录")
        values = load_project(moved / "project.json")
        with zipfile.ZipFile(self.sample) as archive:
            prefix = options.get("prefix", "")
            for key, filename in (("files", "/透明.png"), ("music", "/同名.wav")):
                self.assertEqual([Path(p).read_bytes() for p in values[key].split("|")],
                                 [archive.read(prefix + name + filename) for name in "乙甲乙"])
            self.assertEqual(Path(values["background-image"]).read_bytes(),
                             archive.read(prefix + "乙/透明.png"))
        self.assertEqual(self.sample.read_bytes(), before)

    def test_folder_wrapped_around_xml_and_all_assets(self):
        self.verify_assets(prefix="相册/重新装包/")

    def test_explicit_image_path_can_disambiguate_stale_primary_name(self):
        self.verify_assets(ambiguous="image")

    def test_music_text_can_disambiguate_stale_primary_name(self):
        self.verify_assets(ambiguous="music")

    def test_neither_field_identifies_a_unique_track(self):
        make_project(self.sample, ambiguous="music", conflict="同名.wav")
        (self.root / "同名.wav").write_bytes(b"outside")
        with self.assertRaisesRegex(ValueError, "同名不唯一"):
            read_project(self.sample)

    def test_unrelated_music_cannot_replace_ambiguous_track(self):
        make_project(self.sample, ambiguous="music", conflict="别的.wav")
        with self.assertRaisesRegex(ValueError, "同名不唯一"):
            read_project(self.sample)

    def test_conflict_between_root_and_xml_relative_paths_is_not_guessed(self):
        make_project(self.sample, prefix="包内项目/")
        with zipfile.ZipFile(self.sample, "a") as archive:
            archive.writestr("乙/透明.png", archive.read("包内项目/甲/透明.png"))
        with self.assertRaisesRegex(ValueError, "同名不唯一"):
            read_project(self.sample)
