"""Native packed-bit reference pixels and actual selected TIFF output."""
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


class ScanBilevelTests(unittest.TestCase):
    def setUp(self):
        root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
        self.reference = json.loads((root/"fixtures/scan_bilevel_native.json").read_text())
        width, height = self.reference["size"]
        data = random.Random(self.reference["seed"]).randbytes(((width+7)//8)*height)
        self.image = Image.frombytes("1", (width, height), data)
        self.assertEqual(hashlib.sha256(self.image.tobytes()).hexdigest(), self.reference["input_sha256"])
        self.assertEqual(self.reference["source_sha256"],
                         "ae2d210799c669b6ade7ec54150d1aa2261c9be882085b9cda293f163975ed0d")

    def test_all_scan_entries_preserve_original_one_bit_pixels(self):
        for case in self.reference["cases"]:
            for white, digest in enumerate(case["sha256"]):
                fill = (255, 255, 255) if white else (0, 0, 0)
                for selector in ("fast", Image.Resampling.NEAREST,
                                 Image.Resampling.BILINEAR, Image.Resampling.BICUBIC, None):
                    with self.subTest(angle=case["angle"], fill=fill, selector=selector):
                        result = (rotate_crop_scan(self.image, case["angle"], fill=fill) if selector is None else
                                  rotate_scan(self.image, case["angle"], selector, fill=fill))
                        self.assertEqual((result.mode, result.size), ("1", tuple(case["size"])))
                        self.assertEqual(hashlib.sha256(result.tobytes()).hexdigest(), digest)

    def test_actual_tiff_rotates_selected_black_white_frame_and_keeps_source(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root/"bilevel.tiff"
            self.image.save(source, save_all=True, append_images=[self.image])
            before = source.read_bytes()
            case = self.reference["cases"][0]
            for interpolation in ("fast", "bilinear", "bicubic"):
                with self.subTest(interpolation=interpolation):
                    with patch("officertools.engine.pdf.scan.estimate_angle", return_value=case["angle"]):
                        result = run(Job("pdf-deskew", {"file": str(source), "ranges": "1",
                                         "interpolation": interpolation}, root/interpolation))
                    self.assertEqual(source.read_bytes(), before)
                    with Image.open(result.files[0]) as output:
                        self.assertEqual((output.mode, output.size, output.n_frames),
                                         ("1", tuple(case["size"]), 2))
                        self.assertEqual(hashlib.sha256(output.tobytes()).hexdigest(), case["sha256"][1])
                        output.seek(1)
                        self.assertEqual((output.mode, output.size, output.tobytes()),
                                         ("1", self.image.size, self.image.tobytes()))

    def test_color_fill_uses_original_nonzero_channel_rule(self):
        case = self.reference["cases"][0]
        for fill, white in (((0, 255, 0), 0), ((35, 110, 200), 1), ((255, 255, 0), 0)):
            with self.subTest(fill=fill):
                result = rotate_scan(self.image, case["angle"], fill=fill)
                self.assertEqual(hashlib.sha256(result.tobytes()).hexdigest(), case["sha256"][white])

    def test_cancellation_stops_one_bit_rotation_with_bounded_strips(self):
        calls = 0

        def check():
            nonlocal calls
            calls += 1
            if calls == 3:
                raise InterruptedError("cancelled")

        with self.assertRaisesRegex(InterruptedError, "cancelled"):
            rotate_scan(Image.new("1", (600, 900), 1), 5.3, check=check)
        self.assertEqual(calls, 3)


if __name__ == "__main__":
    unittest.main()
