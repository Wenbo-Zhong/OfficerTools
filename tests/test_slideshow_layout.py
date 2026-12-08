import io
import json
import shutil
import struct
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from officertools.engine.common import Job, find_tool, run_cmd
from officertools.engine.dispatch import run
from officertools.engine.slideshow_layout import settings, compose, rectangle
from officertools.engine.slideshow_project import save_project, load_project
from officertools.engine.slideshow_rules import PLAYER_FORMAT


class LayoutTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def layout(self, **opts):
        return settings(Job("slideshow", opts, self.root))

    def test_placement_rounding_aspect_original_size_and_frame_rim(self):
        self.assertEqual(rectangle((40, 20), (100, 80), self.layout()), (0, 15, 100, 50, 0))
        self.assertEqual(rectangle((40, 20), (100, 80), self.layout(**{"border-width": "5"})),
                         (0, 12, 90, 45, 5))
        self.assertEqual(rectangle((40, 20), (100, 80), self.layout(**{"image-aspect": "0", "border-width": "5"})),
                         (0, 0, 90, 70, 5))
        self.assertEqual(rectangle((41, 21), (30, 20), self.layout(**{"image-scale": "0"})),
                         (-6, -1, 41, 21, 0))
        photo = Image.new("RGBA", (40, 20), (255, 0, 0, 0))
        photo.paste((255, 0, 0, 255), (20, 0, 40, 20))
        layout = self.layout(**{"image-scale": "0", "border-width": "5",
                                "border-color": "#00ff00", "background-color": "#0000ff"})
        frame = compose(photo, (100, 80), layout)
        for point, color in (((25, 25), (0, 255, 0)), ((74, 54), (0, 255, 0)),
                             ((30, 30), (0, 0, 255)), ((69, 49), (255, 0, 0)),
                             ((24, 25), (0, 0, 255)), ((75, 54), (0, 0, 255))):
            self.assertEqual(frame.getpixel(point), color, point)
        layout["image-center"] = False
        frame = compose(photo, (100, 80), layout)
        self.assertEqual(frame.getpixel((0, 0)), (0, 255, 0))
        self.assertEqual(frame.getpixel((30, 10)), (255, 0, 0))

    def test_background_tile_alpha_and_all_modes_without_large_intermediates(self):
        transparent = Image.new("RGBA", (1, 1))
        tile = Image.new("RGBA", (2, 1), (255, 0, 0, 128))
        tile.putpixel((1, 0), (0, 255, 0, 255))
        frame = compose(transparent, (11, 9), self.layout(**{"background-color": "#0000ff"}), tile)
        for y in range(9):
            for x in range(11):
                self.assertEqual(frame.getpixel((x, y)), (128, 0, 127) if x % 2 == 0 else (0, 255, 0))
        for mode in ("center", "contain", "cover", "stretch"):
            frame = compose(transparent, (100, 80), self.layout(**{"background-mode": mode}),
                            Image.new("RGBA", (40, 20), "red"))
            self.assertEqual(frame.getpixel((50, 40)), (255, 0, 0))
            self.assertEqual(frame.getpixel((0, 0)), (255, 0, 0) if mode in ("cover", "stretch") else (0, 0, 0))
        # A 1×16000 texture would otherwise expand to 100×1,600,000.
        frame = compose(transparent, (100, 80), self.layout(**{"background-mode": "cover"}),
                        Image.new("RGBA", (1, 16000), "blue"))
        self.assertEqual(frame.getpixel((99, 79)), (0, 0, 255))

    def test_portable_background_and_legacy_defaults(self):
        source = self.root / "source"
        source.mkdir()
        for name in ("picture.png", "texture.png"):
            Image.new("RGB", (20, 10), "red").save(source / name)
        values = {"files": str(source / "picture.png"), "background-image": str(source / "texture.png"),
                  "border-width": "7", "background-mode": "cover", "image-center": "0"}
        save_project(source / "project.json", values)
        self.assertEqual(json.loads((source / "project.json").read_text())["background"], "texture.png")
        shutil.copytree(source, self.root / "moved")
        shutil.rmtree(source)
        path = self.root / "moved/project.json"
        loaded = load_project(path)
        self.assertEqual(loaded["background-image"], str(self.root / "moved/texture.png"))
        self.assertEqual((loaded["border-width"], loaded["image-center"]), ("7", "0"))
        data = json.loads(path.read_text())
        data["version"] = 2
        data["settings"] = {}
        path.write_text(json.dumps(data))
        old = load_project(path)
        self.assertEqual((old["background-image"], old["border-width"], old["image-center"]), ("", "0", "1"))
        path.write_text(json.dumps(dict(data, version=3)))
        (self.root / "moved/texture.png").unlink()
        with self.assertRaisesRegex(ValueError, "素材不存在"):
            load_project(path)

    def test_html_and_native_embed_background_layout_and_source_alpha(self):
        from officertools.engine.slideshow_native import player_template
        player_template()
        photo, bg = self.root / "picture.png", self.root / "texture.png"
        Image.new("RGBA", (40, 20), (255, 0, 0, 128)).save(photo)
        Image.new("RGB", (2, 2), "blue").save(bg)
        opts = {"files": str(photo), "background-image": str(bg), "background-color": "#123456",
                "border-color": "#fedcba", "border-width": "7", "background-mode": "cover", "image-center": "0"}
        html = run(Job("slideshow", dict(opts, format="html"), self.root / "html")).files[0]
        data = json.loads(html.read_text().split("const config=", 1)[1].split(", slides=config.slides;", 1)[0])
        self.assertEqual(data["layout"]["background-image"], "background.png")
        self.assertEqual(data["layout"]["border-width"], 7)
        self.assertTrue((html.parent / "background.png").is_file())
        for fmt in ("exe", "scr"):
            data = run(Job("slideshow", dict(opts, format=fmt), self.root / fmt)).files[0].read_bytes()
            self.assertEqual(data[-16:-8], PLAYER_FORMAT)
            start = len(data) - 16 - struct.unpack_from("<Q", data, len(data) - 8)[0]
            header = struct.unpack_from("<13I", data, start)
            self.assertEqual(header[7:12], (0xff123456, 0xfffedcba, 7, 6, 3))
            offset = start + 52 + header[2] + header[3]
            with Image.open(io.BytesIO(data[offset:offset + header[12]])) as image:
                self.assertEqual(image.convert("RGB").getpixel((0, 0)), (0, 0, 255))
            offset += header[12]
            size = struct.unpack_from("<I", data, offset + 28)[0]
            with Image.open(io.BytesIO(data[offset + 32:offset + 32 + size])) as image:
                self.assertEqual(image.getpixel((0, 0)), (255, 0, 0, 128))

    @unittest.skipUnless(find_tool(["ffmpeg"]), "FFmpeg unavailable")
    def test_actual_mp4_background_border_and_original_size(self):
        photo, bg = self.root / "picture.png", self.root / "texture.png"
        Image.new("RGBA", (40, 20), (255, 0, 0, 255)).save(photo)
        Image.new("RGB", (10, 10), "blue").save(bg)
        opts = {"files": str(photo), "background-image": str(bg), "border-color": "#00ff00",
                "border-width": "10", "image-scale": "0", "width": "160", "height": "100",
                "interval": ".4", "transition": "cut", "fps": "10", "format": "mp4"}
        video = run(Job("slideshow", opts, self.root / "video")).files[0]
        decoded = self.root / "decoded.png"
        run_cmd([find_tool(["ffmpeg"]), "-v", "error", "-i", str(video), "-frames:v", "1", str(decoded)])
        with Image.open(decoded) as image:
            for point, channel in (((20, 20), 2), ((55, 35), 1), ((80, 50), 0), ((105, 65), 1)):
                pixel = image.getpixel(point)
                self.assertGreater(pixel[channel], 240, (point, pixel))
                self.assertLess(sum(pixel) - pixel[channel], 20, (point, pixel))


if __name__ == "__main__":
    unittest.main()
