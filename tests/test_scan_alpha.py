"""Original alpha interpolation and real TIFF mode preservation."""
import hashlib
import io
import json
import random
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from officertools.engine.common import Job
from officertools.engine.dispatch import run
from officertools.engine.scan_rotation import rotate_scan
from officertools.engine.scan_preprocess import visible_image


class ScanAlphaTests(unittest.TestCase):
    def test_rgba_and_la_pixels_match_original_independent_kernels(self):
        import sys
        root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
        reference = json.loads((root / "fixtures/scan_alpha_native.json").read_text())
        self.assertEqual(reference["source_sha256"],
                         "ae2d210799c669b6ade7ec54150d1aa2261c9be882085b9cda293f163975ed0d")
        self.assertEqual(reference["total"], 21)
        for case in reference["cases"]:
            width, height = case["size"]
            mode = case["mode"]
            data = random.Random(case["seed"]).randbytes(width*height*(4 if mode == "RGBA" else 2))
            self.assertEqual(hashlib.sha256(data).hexdigest(), case["input_sha256"])
            source = Image.frombytes(mode, (width, height), data)
            selector = Image.Resampling.BILINEAR if case["selector"] == 1 else Image.Resampling.BICUBIC
            with self.subTest(mode=mode, angle=case["angle"], selector=selector):
                output = rotate_scan(source, case["angle"], selector)
                self.assertEqual(output.mode, mode)
                self.assertEqual(output.size, tuple(case["original_size"]))
                self.assertEqual(hashlib.sha256(output.tobytes()).hexdigest(), case["original_sha256"])

    def test_real_rgba_tiff_keeps_alpha_and_unselected_frame(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            image = Image.frombytes("RGBA", (17, 23), random.Random(20261210).randbytes(17*23*4))
            source = root / "alpha.tiff"
            image.save(source, save_all=True, append_images=[image])
            before = source.read_bytes()
            for interpolation, digest in (
                    ("bilinear", "6b6b0aa9d6525253419ed02c317d6da02c5df86478c34584ed0e1b0787383e09"),
                    ("bicubic", "dd3f827b746ed10f8b16c262873ceedc3c5c9e024b4c903633491a84f17de143")):
                with patch("officertools.engine.pdf.scan.estimate_angle", return_value=5.3):
                    result = run(Job("pdf-deskew", {"file": str(source), "ranges": "1",
                                     "interpolation": interpolation}, root / interpolation))
                self.assertEqual(source.read_bytes(), before)
                with Image.open(result.files[0]) as output:
                    self.assertEqual(output.mode, "RGBA")
                    self.assertEqual(output.size, (18, 24))
                    self.assertEqual(hashlib.sha256(output.tobytes()).hexdigest(), digest)
                    output.seek(1)
                    self.assertEqual(output.mode, image.mode)
                    self.assertEqual(output.tobytes(), image.tobytes())

    def test_transparent_fast_rotation_matches_original_and_real_tiff_pixels(self):
        import sys
        fixture_root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
        reference = json.loads((fixture_root/"fixtures/scan_alpha_fast_native.json").read_text())
        self.assertEqual(reference["source_sha256"],
                         "ae2d210799c669b6ade7ec54150d1aa2261c9be882085b9cda293f163975ed0d")
        self.assertEqual(len(reference["cases"]), reference["total"])
        self.assertEqual(reference["total"], 16)
        width, height = reference["size"]
        for case in reference["cases"]:
            mode = case["mode"]
            inputs = reference["inputs"][mode]
            data = random.Random(inputs["seed"]).randbytes(width*height*(4 if mode == "RGBA" else 2))
            self.assertEqual(hashlib.sha256(data).hexdigest(), inputs["input_sha256"])
            image = Image.frombytes(mode, (width, height), data)
            with self.subTest(mode=mode, angle=case["angle"]):
                output = rotate_scan(image, case["angle"], "fast")
                self.assertEqual((output.mode, output.size), (mode, tuple(case["original_size"])))
                self.assertEqual(hashlib.sha256(output.tobytes()).hexdigest(), case["original_sha256"])
            if case["angle"] != 5.3:
                continue
            with tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                source = root/"transparent.tiff"
                image.save(source, save_all=True, append_images=[image])
                before = source.read_bytes()
                with patch("officertools.engine.pdf.scan.estimate_angle", return_value=5.3):
                    result = run(Job("pdf-deskew", {"file": str(source), "ranges": "1",
                                     "interpolation": "fast"}, root/"out"))
                self.assertEqual(source.read_bytes(), before)
                with Image.open(result.files[0]) as output:
                    self.assertEqual((output.mode, output.size), (mode, tuple(case["original_size"])))
                    self.assertEqual(hashlib.sha256(output.tobytes()).hexdigest(), case["original_sha256"])
                    output.seek(1)
                    self.assertEqual((output.mode, output.size, output.tobytes()), (mode, image.size, data))

    def test_unselected_tiff_frames_keep_modes_pixels_and_palette(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            palette = Image.frombytes("P", (17, 23), random.Random(17).randbytes(17*23))
            palette.putpalette([component for index in range(256) for component in (index, 255-index, index//2)])
            frames = [Image.new("RGBA", (17, 23), (12, 23, 34, 56)),
                      palette, Image.new("1", (17, 23), 1), Image.new("LA", (17, 23), (67, 89))]
            for frame in frames:
                with self.subTest(mode=frame.mode):
                    source = root / (frame.mode+".tiff")
                    frame.save(source, save_all=True, append_images=[frame])
                    before = source.read_bytes()
                    with Image.open(source) as original:
                        expected = (original.mode, original.tobytes(), original.getpalette())
                    with patch("officertools.engine.pdf.scan.estimate_angle", return_value=0):
                        result = run(Job("pdf-deskew", {"file": str(source), "ranges": "2"}, root / frame.mode))
                    self.assertEqual(source.read_bytes(), before)
                    with Image.open(result.files[0]) as output:
                        self.assertEqual(output.n_frames, 2)
                        for index in range(2):
                            output.seek(index)
                            self.assertEqual((output.mode, output.tobytes(), output.getpalette()), expected)

    def test_estimation_uses_visible_content_and_preserves_transparent_pixels(self):
        image = Image.new("RGBA", (3, 3), (0, 0, 0, 0))
        image.putpixel((1, 1), (10, 20, 30, 255))
        before = image.tobytes()
        visible = visible_image(image)
        self.assertEqual(visible.getpixel((0, 0)), (255, 255, 255))
        self.assertEqual(visible.getpixel((1, 1)), (10, 20, 30))
        self.assertEqual(image.tobytes(), before)

    def test_unselected_high_depth_tiff_keeps_original_samples(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            image = Image.frombytes("I;16", (17, 23), random.Random(23).randbytes(17*23*2))
            source = root / "sixteen.tiff"
            image.save(source, save_all=True, append_images=[image])
            before = source.read_bytes()
            with patch("officertools.engine.pdf.scan.estimate_angle", return_value=0):
                result = run(Job("pdf-deskew", {"file": str(source), "ranges": "2"}, root / "out"))
            self.assertEqual(source.read_bytes(), before)
            with Image.open(result.files[0]) as output:
                self.assertEqual(output.mode, image.mode)
                self.assertEqual(output.tobytes(), image.tobytes())
                output.seek(1)
                self.assertEqual(output.mode, "RGB")
                self.assertEqual(output.tobytes(), image.convert("RGB").tobytes())

    def test_mixed_tiff_frames_keep_pixels_palettes_and_transparent_preview(self):
        from officertools.engine.pdf.scan import scan_preview

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            palette = Image.frombytes("P", (17, 23), random.Random(17).randbytes(17*23))
            palette.putpalette([component for index in range(256) for component in (index, 255-index, index//2)])
            frames = [Image.new("RGBA", (17, 23), (12, 23, 34, 56)), palette,
                      Image.new("1", (17, 23), 1), Image.new("LA", (17, 23), (67, 89)),
                      Image.new("RGB", (17, 23), (45, 67, 89)), Image.new("L", (17, 23), 78),
                      Image.frombytes("I;16", (17, 23), random.Random(23).randbytes(17*23*2))]
            for compression in ("raw", "tiff_lzw"):
                with self.subTest(compression=compression):
                    source = root/(compression+".tiff")
                    frames[0].save(source, save_all=True, append_images=frames[1:], compression=compression)
                    before = source.read_bytes()
                    job = Job("pdf-deskew", {"file": str(source), "ranges": "1"}, root/compression)
                    with patch("officertools.engine.pdf.scan.estimate_angle", return_value=0):
                        result = run(job)
                        preview_job = Job(job.tool, job.opts, root/"preview"/compression)
                        preview, _, _ = scan_preview(preview_job, 1)
                    self.assertEqual(source.read_bytes(), before)
                    self.assertEqual(preview.tobytes(), visible_image(frames[0]).tobytes())
                    data = result.files[0].read_bytes()
                    with Image.open(result.files[0]) as output:
                        self.assertEqual(output.n_frames, len(frames))
                        for index, original in enumerate(frames):
                            output.seek(index)
                            # Read each IFD as a fresh first frame. This avoids
                            # sharing the same Pillow palette state as the job.
                            offset = output.tag_v2.offset
                            self.assertEqual(data[:4], b"II*\0")
                            isolated = data[:4]+struct.pack("<I", offset)+data[8:]
                            with Image.open(io.BytesIO(isolated)) as frame:
                                self.assertEqual((frame.mode, frame.size, frame.tobytes(), frame.getpalette()),
                                                 (original.mode, original.size, original.tobytes(), original.getpalette()))


if __name__ == "__main__":
    unittest.main()
