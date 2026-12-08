import io
import json
import shutil
import struct
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from officertools.engine.common import Job, find_tool, run_cmd
from officertools.engine.dispatch import run
from officertools.engine.slideshow_edits import apply, automatic_threshold, edits, prepared_image
from officertools.engine.slideshow_effects import slides
from officertools.engine.slideshow_project import load_project, save_project


class PictureEditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def test_ordered_geometry_rgba_and_source_remain_intact(self):
        image = Image.new("RGBA", (3, 2))
        image.putdata([(i * 30, 10, 0, i * 40) for i in range(6)])
        before = image.tobytes()
        result = apply(image, [{"kind": "flip-horizontal"}, {"kind": "rotate", "angle": 90, "smooth": True},
                               {"kind": "crop", "box": [0, 1, 2, 3]}])
        self.assertEqual(result.size, (2, 2))
        self.assertEqual(list(result.getdata()), [(30, 10, 0, 40), (120, 10, 0, 160),
                                                 (60, 10, 0, 80), (150, 10, 0, 200)])
        self.assertEqual(image.tobytes(), before)
        with self.assertRaisesRegex(ValueError, "超出"):
            apply(image, [{"kind": "crop", "box": [0, 0, 4, 2]}])
        solid = Image.new("RGBA", (40, 30), (255, 40, 0, 200))
        for smooth in (False, True):
            rotated = apply(solid, [{"kind": "rotate", "angle": 13, "smooth": smooth}])
            self.assertGreater(rotated.width, solid.width)
            self.assertEqual(rotated.getpixel((0, 0))[3], 0)
            self.assertGreater(rotated.getpixel((rotated.width // 2, rotated.height // 2))[0], 250)

    def test_tone_threshold_ordered_dither_and_transparency(self):
        image = Image.new("RGBA", (4, 4), (128, 128, 128, 77))
        for kind, factor in (("brightness", 0), ("contrast", 0), ("sharpness", 2)):
            result = apply(image, [{"kind": kind, "factor": factor}])
            self.assertEqual(result.getchannel("A").tobytes(), image.getchannel("A").tobytes())
            if kind == "brightness":
                self.assertEqual(result.getpixel((1, 1)), (0, 0, 0, 77))
        result = apply(image, [{"kind": "threshold", "level": 128, "mode": "ordered"}])
        self.assertEqual(sum(p[0] == 255 for p in result.getdata()), 8)
        for level, expected in ((128, 255), (129, 0)):
            result = apply(image, [{"kind": "threshold", "level": level, "mode": "threshold"}])
            self.assertEqual(result.getpixel((0, 0)), (expected, expected, expected, 77))
        gray = Image.new("L", (100, 1), 20)
        gray.paste(220, (50, 0, 100, 1))
        level = automatic_threshold(gray)
        self.assertTrue(20 < level <= 220)
        for kind in ("grayscale", "edges"):
            result = apply(image, [{"kind": kind}])
            self.assertEqual(result.getchannel("A").tobytes(), image.getchannel("A").tobytes())

    def test_validation_and_cancellation_reject_partial_operations(self):
        for operation in ({"kind": "rotate", "angle": float("nan"), "smooth": True},
                          {"kind": "brightness", "factor": True},
                          {"kind": "crop", "box": [0, 0, 0, 2]},
                          {"kind": "threshold", "level": 256, "mode": "threshold"},
                          {"kind": "grayscale", "extra": "unexpected"}):
            with self.assertRaises(ValueError):
                edits(json.dumps([{"file": "a.png", "operations": [operation]}]))
        image = Image.new("RGBA", (4, 4), "red")
        before = image.tobytes()
        def cancel():
            raise InterruptedError("cancel")
        with self.assertRaises(InterruptedError):
            apply(image, [{"kind": "flip-vertical"}], cancel)
        self.assertEqual(before, image.tobytes())

    def test_portable_project_reorder_and_old_project_reset(self):
        source = self.root / "source"
        source.mkdir()
        paths = [source / name for name in ("one.png", "two.png")]
        for path in paths:
            Image.new("RGB", (40, 30), "red").save(path)
        values = {"files": "|".join(map(str, paths)),
                  "image-edits": json.dumps([{"file": str(paths[0]), "operations": [{"kind": "flip-horizontal"}]}]),
                  "slide-settings": json.dumps([{"file": str(paths[0]), "interval": "2"}])}
        project = source / "show.json"
        save_project(project, values)
        self.assertEqual(json.loads(project.read_text())["edits"][0]["file"], "one.png")
        shutil.copytree(source, self.root / "moved")
        shutil.rmtree(source)
        project = self.root / "moved/show.json"
        restored = load_project(project)
        restored["files"] = "|".join(reversed(restored["files"].split("|")))
        items = slides(Job("slideshow", restored, self.root))
        self.assertEqual([len(item["edits"]) for item in items], [0, 1])
        self.assertEqual(items[1]["interval"], 2)
        data = json.loads(project.read_text())
        data["version"] = 3
        project.write_text(json.dumps(data))
        self.assertEqual(load_project(project)["image-edits"], "[]")
        data["version"] = 4
        data["edits"][0]["file"] = "outside.png"
        project.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "队列以外"):
            load_project(project)

    def test_every_export_uses_the_edited_picture_and_preserves_original(self):
        source = self.root / "picture.png"
        image = Image.new("RGBA", (160, 100), "blue")
        ImageDraw.Draw(image).rectangle((0, 0, 79, 99), fill="red")
        image.save(source)
        before = source.read_bytes()
        operations = [{"kind": "crop", "box": [0, 0, 80, 100]},
                      {"kind": "rotate", "angle": 90, "smooth": True}]
        opts = {"files": str(source), "image-edits": json.dumps([{"file": str(source), "operations": operations}]),
                "interval": ".4", "transition": "cut", "width": "100", "height": "80", "fps": "10"}
        expected = prepared_image(slides(Job("slideshow", opts, self.root))[0])
        self.assertEqual(expected.size, (100, 80))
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
                self.assertEqual(decoded.size, expected.size)
                if fmt == "mp4":
                    red, green, blue = decoded.convert("RGB").getpixel((50, 40))
                    self.assertGreater(red, 245)
                    self.assertLess(green + blue, 10)
                else:
                    self.assertEqual(decoded.convert("RGBA").tobytes(), expected.tobytes())
            self.assertEqual(source.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
