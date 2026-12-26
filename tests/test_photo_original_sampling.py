"""Check the optional OfficeBox policy against the 24-bit x86 probes."""
import hashlib
from pathlib import Path
import tempfile
import unittest

from PIL import Image

from officertools.engine.common import Job
from officertools.engine.files import similar_photo_groups
from officertools.engine.photo_match import Comparison
from officertools.engine.photo_original import _round_percentage, _sample, rgb_signature, similarity


GOLD = (Path(__file__).resolve().parents[1] / "docs/assets/photo-native/gold.txt"
        ).read_text(encoding="utf8").splitlines()[1:]


class OriginalPhotoSamplingTests(unittest.TestCase):
    def test_x86_thumbnail_bytes(self):
        samples = [line.split() for line in GOLD if not line.startswith("score ")]
        self.assertEqual(len(samples), 7)
        for width, height, digest in samples:
            w, h = int(width), int(height)
            with self.subTest(size=(w, h)):
                stream = bytes(range(251)) * ((w * h * 3 + 250) // 251)
                source = Image.frombytes("RGB", (w, h), stream[:w * h * 3], "raw", "BGR")
                sampled = _sample(source, lambda: None)
                self.assertEqual(sampled.size, (200, 200))
                self.assertEqual(hashlib.sha256(sampled.tobytes("raw", "BGR")).hexdigest(), digest)

    def test_x86_rounding_near_thresholds(self):
        samples = [line.split() for line in GOLD if line.startswith("score ")]
        self.assertEqual(len(samples), 9)
        for _, ratio, expected in samples:
            with self.subTest(ratio=ratio):
                self.assertEqual(_round_percentage(float(ratio)), float(expected))

    def test_threshold_applies_after_rounding(self):
        policy = Comparison("original-pixels", 95)
        black = rgb_signature(Image.new("L", (100, 1)))
        for error, score in [(1286, 95.0), (1289, 94.9)]:
            pixels = [12] * 100
            pixels[0] += error - 1200
            strip = rgb_signature(Image.frombytes("L", (100, 1), bytes(pixels)))
            self.assertLess(similarity(black, strip), 95)
            self.assertEqual(policy.score(black, strip), score)
            self.assertEqual(policy.matches(black, strip), score == 95)

    def test_normalization_before_grouping(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            Image.new("RGB", (201, 1), "white").save(root / "a.png")
            Image.new("L", (1, 380), 255).save(root / "b.png")
            Image.new("L", (200, 200), 255).save(root / "c.png")
            Image.new("L", (200, 1), 255).save(root / "d.png")
            job = Job("dup-photos", {"dir": str(root), "comparison": "original-pixels"}, root / "out")
            warnings = []
            groups = list(similar_photo_groups(job, warnings))
            self.assertEqual(warnings, [])
            self.assertEqual([[p.name for p in g] for g in groups], [["a.png", "b.png", "c.png"]])
