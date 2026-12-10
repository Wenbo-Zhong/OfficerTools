"""Original byte rotation references and real TIFF palette preservation."""
import hashlib
import json
import random
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from officertools.engine.common import Job
from officertools.engine.dispatch import run
from officertools.engine.scan_rotation import rotate_scan
from officertools.engine.scan_shear import rotate_crop_scan


def reference():
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return json.loads((root/"fixtures/scan_palette_native.json").read_text())


def palette_source(case):
    width, height = case["size"]
    image = Image.frombytes("P", (width, height),
                            random.Random(case["seed"]).randbytes(width*height))
    image.putpalette(random.Random(case["seed"]+1).randbytes(768))
    return image


class ScanPaletteTests(unittest.TestCase):
    def test_five_paths_keep_native_byte_pixels_and_full_palette(self):
        sample = reference()
        self.assertEqual(sample["source_sha256"],
                         "ae2d210799c669b6ade7ec54150d1aa2261c9be882085b9cda293f163975ed0d")
        self.assertEqual(sample["native_fill"], "0x5a89ac")
        self.assertEqual(len(sample["cases"]), 185)
        for case in sample["cases"]:
            source = palette_source(case)
            source_bytes, colors = source.tobytes(), source.getpalette()
            for mode in ("L", "P"):
                image = source if mode == "P" else Image.frombytes("L", source.size, source_bytes)
                for selector in ("fast", Image.Resampling.NEAREST, Image.Resampling.BILINEAR,
                                 Image.Resampling.BICUBIC, None):
                    with self.subTest(mode=mode, size=source.size, angle=case["angle"],
                                      fill=case["fill"], selector=selector):
                        options = dict(fill=tuple(case["fill"]))
                        result = (rotate_crop_scan(image, case["angle"], **options) if selector is None else
                                  rotate_scan(image, case["angle"], selector, **options))
                        self.assertEqual((result.mode, result.size), (mode, tuple(case["original_size"])))
                        self.assertEqual(hashlib.sha256(result.tobytes()).hexdigest(), case["original_sha256"])
                        if mode == "P":
                            self.assertEqual(result.getpalette(), colors)
            self.assertEqual((source.tobytes(), source.getpalette()), (source_bytes, colors))

    def test_selected_palette_tiff_keeps_native_pixels_and_unselected_frame(self):
        case = reference()["cases"][0]
        image = palette_source(case)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for compression in ("raw", "tiff_lzw"):
                source = root/(compression+".tiff")
                image.save(source, save_all=True, append_images=[image], compression=compression)
                before = source.read_bytes()
                for selector in ("fast", "nearest", "bilinear", "bicubic"):
                    with self.subTest(compression=compression, selector=selector):
                        job = Job("pdf-deskew", {"file": str(source), "ranges": "1",
                                  "interpolation": selector, "rotation-fill": "#236ec8"},
                                  root/compression/selector)
                        with patch("officertools.engine.pdf.scan.estimate_angle", return_value=case["angle"]):
                            result = run(job)
                        self.assertEqual(source.read_bytes(), before)
                        with Image.open(result.files[0]) as output:
                            self.assertEqual(output.n_frames, 2)
                            self.assertEqual((output.mode, output.size), ("P", tuple(case["original_size"])))
                            self.assertEqual(hashlib.sha256(output.tobytes()).hexdigest(),
                                             case["original_sha256"])
                            self.assertEqual(output.getpalette(), image.getpalette())
                            output.seek(1)
                            self.assertEqual((output.mode, output.size, output.tobytes(), output.getpalette()),
                                             ("P", image.size, image.tobytes(), image.getpalette()))

    def test_quarter_turn_and_transparency_metadata_keep_palette(self):
        image = palette_source(reference()["cases"][0])
        image.info["transparency"] = bytes(range(256))
        for angle, expected in ((0, image), (90, image.transpose(Image.Transpose.ROTATE_90)),
                                (-90, image.transpose(Image.Transpose.ROTATE_270))):
            with self.subTest(angle=angle):
                result = rotate_scan(image, angle, "fast", fill=(35, 110, 200))
                self.assertEqual((result.mode, result.size, result.tobytes(), result.getpalette()),
                                 (expected.mode, expected.size, expected.tobytes(), expected.getpalette()))
                self.assertEqual(result.info["transparency"], image.info["transparency"])
        result = rotate_scan(image, 5.3)
        self.assertEqual(result.info["transparency"], image.info["transparency"])
        self.assertEqual(result.getpalette(), image.getpalette())

    def test_palette_rotation_checks_cancellation_in_bounded_strips(self):
        source = Image.new("P", (600, 900))
        calls = 0

        def check():
            nonlocal calls
            calls += 1
            if calls == 3:
                raise InterruptedError("cancelled")

        with self.assertRaisesRegex(InterruptedError, "cancelled"):
            rotate_scan(source, 5.3, "fast", check=check)
        self.assertEqual(calls, 3)


if __name__ == "__main__":
    unittest.main()
