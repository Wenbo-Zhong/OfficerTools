import io
import json
import shutil
import struct
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

from officertools.engine.common import Job, find_tool, run_cmd
from officertools.engine.dispatch import run
from officertools.engine.slideshow_compression import settings, resize
from officertools.engine.slideshow_edits import prepared_image
from officertools.engine.slideshow_effects import slides
from officertools.engine.slideshow_layout import compose, settings as layout_settings
from officertools.engine.slideshow_project import save_project, load_project


class ImageCompressionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def test_bounds_keep_aspect_small_images_and_alpha(self):
        image = Image.new("RGBA", (2400, 1800), (240, 40, 20, 128))
        original = image.tobytes()
        for preset, size in (("screen", (1024, 768)), ("dvd", (960, 720))):
            bounds = settings(Job("slideshow", {"image-compress": "1", "image-preset": preset}, self.root))
            result = resize(image, bounds)
            self.assertEqual(result.size, size)
            self.assertEqual(result.getpixel((30, 30))[3], 128)
            self.assertLess(abs(result.getpixel((30, 30))[0] - 240), 3)
        small = Image.new("RGBA", (40, 50), (100, 90, 70, 64))
        self.assertEqual(resize(small, (1024, 768)).tobytes(), small.tobytes())
        self.assertEqual(resize(image, (1, 1)).size, (1, 1))
        self.assertEqual(resize(Image.new("RGBA", (1000, 1)), (10, 10)).size, (10, 1))
        self.assertEqual(image.tobytes(), original)
        self.assertEqual(resize(image, None).tobytes(), original)

    def test_invalid_active_bounds_rejected_and_disabled_ignored(self):
        for values in ({"image-preset": "invalid"},
                       {"image-preset": "custom", "image-max-width": "nan"},
                       {"image-preset": "custom", "image-max-width": "inf"},
                       {"image-preset": "custom", "image-max-width": "0"},
                       {"image-preset": "custom", "image-max-height": "16385"},
                       {"image-preset": "custom", "image-max-height": "2.5"}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                settings(Job("slideshow", dict(values, **{"image-compress": "1"}), self.root))
            self.assertIsNone(settings(Job("slideshow", dict(values, **{"image-compress": "0"}), self.root)))

    def test_project_portability_and_old_project_defaults(self):
        source = self.root / "source"
        source.mkdir()
        Image.new("RGB", (80, 40), "red").save(source / "photo.png")
        project = source / "show.json"
        values = {"files": str(source / "photo.png"), "image-compress": "1", "image-preset": "custom",
                  "image-max-width": "40", "image-max-height": "40"}
        save_project(project, values)
        shutil.copytree(source, self.root / "moved")
        shutil.rmtree(source)
        project = self.root / "moved/show.json"
        loaded = load_project(project)
        self.assertEqual(prepared_image(slides(Job("slideshow", loaded, self.root))[0]).size, (40, 20))
        data = json.loads(project.read_text())
        data["version"] = 4
        data["settings"] = {}
        project.write_text(json.dumps(data))
        loaded = load_project(project)
        self.assertEqual(loaded["image-compress"], "0")
        self.assertEqual(prepared_image(slides(Job("slideshow", loaded, self.root))[0]).size, (80, 40))

    def test_all_exports_resize_after_editing_without_changing_video_canvas(self):
        source = self.root / "photo.png"
        image = Image.new("RGBA", (160, 100), (255, 0, 0, 128))
        image.paste((0, 0, 255, 255), (80, 0, 160, 100))
        image.save(source)
        before = source.read_bytes()
        opts = {"files": str(source), "interval": ".4", "transition": "cut", "fps": "10",
                "width": "100", "height": "80", "image-scale": "0", "background-color": "#008000",
                "image-compress": "1", "image-preset": "custom",
                "image-max-width": "50", "image-max-height": "50",
                "image-edits": json.dumps([{"file": str(source), "operations": [
                    {"kind": "crop", "box": [0, 0, 80, 100]},
                    {"kind": "rotate", "angle": 90, "smooth": True}]}])}
        expected = prepared_image(slides(Job("slideshow", opts, self.root))[0])
        self.assertEqual(expected.size, (50, 40))
        self.assertEqual(expected.getpixel((25, 20)), (255, 0, 0, 128))
        for fmt in ("html", "exe", "scr", "mp4"):
            result = run(Job("slideshow", dict(opts, format=fmt), self.root / fmt))
            if fmt == "html":
                decoded = Image.open(result.files[0].parent / "000000.png")
            elif fmt in ("exe", "scr"):
                data = result.files[0].read_bytes()
                start = len(data) - 16 - struct.unpack_from("<Q", data, len(data) - 8)[0]
                header = struct.unpack_from("<13I", data, start)
                offset = start + 52 + header[2] + header[3] + header[12]
                size = struct.unpack_from("<I", data, offset + 28)[0]
                decoded = Image.open(io.BytesIO(data[offset + 32:offset + 32 + size]))
            else:
                frame = self.root / "decoded.png"
                run_cmd([find_tool(["ffmpeg"]), "-v", "error", "-i", str(result.files[0]),
                         "-frames:v", "1", str(frame)])
                decoded = Image.open(frame)
            with decoded:
                if fmt == "mp4":
                    self.assertEqual(decoded.size, (100, 80))
                    reference = compose(expected, (100, 80), layout_settings(Job("slideshow", opts, self.root)))
                    diff = ImageStat.Stat(ImageChops.difference(decoded.convert("RGB"), reference))
                    self.assertLess(max(diff.mean), 3)
                else:
                    self.assertEqual(decoded.size, (50, 40))
                    self.assertEqual(decoded.convert("RGBA").tobytes(), expected.tobytes())
            self.assertEqual(source.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
