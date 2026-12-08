"""Original curl reflect writes and independently clipped mirrored pixels."""
import hashlib
import json
import shutil
import unittest
from functools import lru_cache
from pathlib import Path

from officertools.engine.slideshow_effects import preview_frame
from officertools.engine.slideshow_curl import band
from officertools.engine.slideshow_stretch import commands
from tests import test_slideshow_stretch as stretch_checks


@lru_cache(None)
def curl_records():
    return json.loads((Path(__file__).parent /
                       "fixtures/slideshow_original_curl.json").read_text())["records"]


class SlideshowCurlTests(unittest.TestCase):
    def test_original_mirror_commands_and_reflect_band_parameters(self):
        fixture = json.loads((Path(__file__).parent /
                              "fixtures/slideshow_original_curl.json").read_text())
        self.assertEqual(len(fixture["sources"]), 3)
        self.assertEqual({source["records"] for source in fixture["sources"]}, {660})
        for row in curl_records():
            if not 0 < row["progress"] < 100:
                continue
            expected = []
            for call in row["calls"]:
                if call["api"] in ("ApplyHReflect", "ApplyVReflect"):
                    amount, pos, size = call["arguments"]
                    self.assertEqual(amount, 64)
                    self.assertEqual(band(row["effect"], *row["size"], row["progress"]/100),
                                     (int(call["api"] == "ApplyVReflect"), pos, size), row)
                    continue
                if call["api"] == "StretchBlt":
                    _, dx, dy, dw, dh, src, sx, sy, sw, sh, _ = call["arguments"]
                else:
                    self.assertEqual(call["api"], "BitBlt")
                    _, dx, dy, dw, dh, src, sx, sy, _ = call["arguments"]
                    sw, sh = dw, dh
                expected.append((int(src == 0x2002000), dx, dy, dw, dh, sx, sy, sw, sh))
            self.assertEqual(commands(row["effect"], *row["size"], row["progress"]/100), tuple(expected), row)

    def test_all_python_pixels_match_original_reflect_writes_and_c_sampling(self):
        images = {}
        try:
            for row in curl_records():
                size = tuple(row["size"])
                if size not in images:
                    images[size] = stretch_checks.patterns(*size)
                with preview_frame(*images[size], row["effect"], row["progress"]/100) as image:
                    self.assertEqual(hashlib.sha256(image.tobytes()).hexdigest(), row["sha256"], row)
        finally:
            for pair in images.values():
                for image in pair:
                    image.close()

    @unittest.skipUnless(shutil.which("node") and shutil.which("c++"), "Node/C++ unavailable")
    def test_generated_js_cpp_mirror_rectangles_reflect_deltas_and_rgb_pixels(self):
        stretch_checks.SlideshowStretchTests().check_generated_pixels(curl_records())

    @unittest.skipUnless(shutil.which("c++"), "C++ unavailable")
    def test_actual_native_helper_preserves_bgra_stride_padding_alpha_and_locks(self):
        stretch_checks.SlideshowStretchTests().check_native_helper(curl_records())
