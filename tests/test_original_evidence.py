"""Shared product paths against P09 scores and D8–D10 original BMP evidence."""
import io
from pathlib import Path
import re
import tempfile
import unittest
import zipfile

import pydicom
from PIL import Image, ImageEnhance, ImageOps

from officertools.engine.common import Job
from officertools.engine.dicom import convert
from officertools.engine.duplicate_cleanup import identity, quarantine_photo, restore
from officertools.engine.files import similar_photo_groups
from officertools.engine.photo_match import Comparison
from officertools.engine.photo_original import rgb_signature, similarity

ROOT = Path(__file__).resolve().parents[1]


class OriginalPhotoTests(unittest.TestCase):
    def test_all_ten_x86_scores(self):
        a = Image.new("L", (128, 128))
        a.putdata([2 * x for y in range(128) for x in range(128)])
        a = a.convert("RGB")
        encoded = io.BytesIO()
        a.save(encoded, "JPEG", quality=30)
        pairs = {
            "JPEG30": (a, Image.open(io.BytesIO(encoded.getvalue()))),
            "color": (a, Image.merge("RGB", tuple(a.getchannel(c).point(
                lambda value, delta=d: max(0, min(255, value + delta)))
                for c, d in zip("RGB", (20, -5, 0))))),
            "bright": (a, ImageEnhance.Brightness(a).enhance(1.4)),
            "crop": (a, a.crop((16, 0, 128, 128)).resize(a.size)),
            "mirror": (a, ImageOps.mirror(a)),
        }
        for left, right in ((100, 110), (110, 120), (100, 120), (0, 255), (255, 255)):
            pairs[f"{left}-{right}"] = (Image.new("RGB", (1, 1), (left,) * 3),
                                        Image.new("RGB", (1, 1), (right,) * 3))
        scores = re.findall(r"^(\S+) native=([\d.]+)", (
            ROOT / "docs/evidence-1221/photo.txt").read_text(), re.M)
        self.assertEqual(len(scores), 10)
        for name, expected in scores:
            with self.subTest(name=name):
                result = similarity(*(rgb_signature(image) for image in pairs[name])) / 100
                self.assertAlmostEqual(result, float(expected), delta=1e-11)

    def test_threshold_equality_and_unequal_grids(self):
        black = Image.new("RGB", (20, 1))
        one_white = black.copy()
        one_white.putpixel((0, 0), (255, 255, 255))
        a, b = rgb_signature(black), rgb_signature(one_white)
        self.assertEqual(similarity(a, b), 95)
        self.assertTrue(Comparison("original-pixels", 95).matches(a, b))
        self.assertFalse(Comparison("original-pixels", 96).matches(a, b))
        self.assertIsNone(similarity(a, rgb_signature(Image.new("RGB", (1, 20)))))

    def test_representative_grouping_and_cleanup_recheck_use_same_policy(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "photos"
            source.mkdir()
            for name, gray in (("a", 110), ("b", 100), ("c", 120)):
                Image.new("RGB", (8, 8), (gray,) * 3).save(source / (name + ".png"))
            job = Job("dup-photos", {"dir": str(source), "comparison": "original-pixels",
                                    "similarity": "95", "threshold": "ignored"}, root / "out")
            policy = Comparison.from_job(job)
            groups = list(similar_photo_groups(job))
            self.assertEqual([[p.name for p in g] for g in groups], [["a.png", "b.png", "c.png"]])
            a, b, c = groups[0]
            with self.assertRaisesRegex(ValueError, "相似"):
                quarantine_photo(b, c, identity(b), identity(c), root / "backup", comparison=policy)
            before = b.read_bytes()
            manifest = quarantine_photo(b, a, identity(b), identity(a), root / "backup", comparison=policy)
            self.assertFalse(b.exists())
            restore(manifest)
            self.assertEqual(b.read_bytes(), before)
            # Put gray 100 first: 100/110 group, 120 stays separate.
            a.rename(source / "z.png")
            self.assertEqual([[p.name for p in g] for g in similar_photo_groups(job)],
                             [["b.png", "z.png"]])

    def test_unsupported_decoding_is_reported_without_fallback(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            Image.new("RGB", (201, 1)).save(root / "large.png", icc_profile=b"invalid")
            Image.new("RGBA", (8, 8), (0, 0, 0, 0)).save(root / "alpha.png")
            Image.new("RGB", (8, 8), "red").save(root / "key-alpha.png", transparency=(255, 0, 0))
            exif = Image.Exif()
            exif[274] = 6
            Image.new("RGB", (8, 8)).save(root / "orientation.jpg", exif=exif)
            first = Image.new("RGB", (8, 8))
            first.save(root / "frames.gif", save_all=True, append_images=[Image.new("RGB", (8, 8), "white")])
            warnings = []
            job = Job("dup-photos", {"dir": str(root), "comparison": "original-pixels"}, root / "out")
            self.assertEqual(list(similar_photo_groups(job, warnings)), [])
            self.assertEqual(len(warnings), 5)
            self.assertTrue(any("key-alpha.png" in warning and "透明度" in warning for warning in warnings))
            for reason in ("ICC", "透明度", "EXIF", "多帧"):
                self.assertTrue(any(reason in warning for warning in warnings))
            for value in ("0", "101", "95.5", "nan", "inf", "bad"):
                job.opts["similarity"] = value
                with self.assertRaisesRegex(ValueError, "1～100"):
                    Comparison.from_job(job)


class OriginalDicomEvidenceTests(unittest.TestCase):
    def test_original_rgb_interleaved_and_planar_match_standard_export(self):
        with tempfile.TemporaryDirectory() as folder, zipfile.ZipFile(ROOT / "docs/assets/dcm1221.zip") as z:
            root = Path(folder)
            for name in ("rgb", "planar"):
                path = root / (name + ".dcm")
                original = z.read(path.name)
                path.write_bytes(original)
                result = convert(Job("dicom-preview", {"file": str(path)}, root / name))
                with Image.open(result.files[0]) as actual, Image.open(io.BytesIO(z.read(name + ".bmp"))) as gold:
                    self.assertEqual(actual.size, gold.size)
                    self.assertEqual(actual.convert("RGB").tobytes(), gold.convert("RGB").tobytes())
                self.assertEqual(path.read_bytes(), original)

    def test_both_original_archives_all_grayscale_outputs(self):
        # Read evidence bytes directly; never execute the incoming scripts.
        tested, outputs = 0, 0
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for archive in ("dcm1221", "dcm1222"):
                with zipfile.ZipFile(ROOT / "docs/assets" / (archive + ".zip")) as z:
                    for name in z.namelist():
                        if not name.endswith(".dcm") or name == "slope.dcm" and archive == "dcm1222":
                            continue
                        ds = pydicom.dcmread(io.BytesIO(z.read(name)))
                        if ds.SamplesPerPixel != 1 or ds.PhotometricInterpretation not in ("MONOCHROME1", "MONOCHROME2"):
                            continue
                        stem = Path(name).stem
                        count = int(ds.get("NumberOfFrames", 1))
                        gold = ([stem + ".bmp"] if count == 1 else [
                            stem + str(i).zfill(len(str(count))) + ".bmp" for i in range(1, count + 1)])
                        if any(n not in z.namelist() for n in gold):
                            # The first archive includes a compressed failure probe.
                            self.assertEqual(name, "rle.dcm")
                            continue
                        with self.subTest(archive=archive, name=name):
                            source = root / (archive + name)
                            source.write_bytes(z.read(name))
                            before = source.read_bytes()
                            result = convert(Job("dicom-preview", {"file": str(source),
                                "display-profile": "original-gray"}, root / archive / stem))
                            self.assertEqual(len(result.files), count)
                            for actual, expected in zip(result.files, gold):
                                with Image.open(actual) as a, Image.open(io.BytesIO(z.read(expected))) as b:
                                    self.assertEqual(a.size, b.size)
                                    self.assertEqual(a.convert("RGB").tobytes(), b.convert("RGB").tobytes())
                                    outputs += 1
                            self.assertEqual(source.read_bytes(), before)
                            tested += 1
        self.assertEqual(tested, 97)
        self.assertEqual(outputs, 112)

    def test_unsigned_limits_and_standard_inversion_remain_distinct(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with zipfile.ZipFile(ROOT / "docs/assets/dcm1222.zip") as z:
                source = root / "inverse.dcm"
                source.write_bytes(z.read("inverse.dcm"))
            job = Job("dicom-preview", {"file": str(source), "display-profile": "original-gray"}, root / "out")
            original = convert(job)
            standard = convert(Job(job.tool, {**job.opts, "display-profile": "standard"},
                                   root / "standard"))
            with Image.open(standard.files[0]) as a:
                standard_pixels = a.tobytes()
            with Image.open(original.files[0]) as a:
                self.assertNotEqual(a.tobytes(), standard_pixels)
            self.assertIn("不应用", original.message)
            for options, reason in (({"scale": "200"}, "缩放"),
                                    ({"window-width": "8"}, "手填"),
                                    ({"show-overlays": "1"}, "覆盖层")):
                with self.subTest(options=options), self.assertRaisesRegex(ValueError, reason):
                    convert(Job(job.tool, {**job.opts, **options}, root / "invalid"))
            ds = pydicom.dcmread(source)
            for slope in (0, -1):
                ds.RescaleSlope = slope
                ds.save_as(source)
                with self.assertRaisesRegex(ValueError, "正斜率"):
                    convert(job)
            ds.RescaleSlope, ds.WindowWidth = 1, 1
            ds.save_as(source)
            with self.assertRaisesRegex(ValueError, "半窗宽为零"):
                convert(job)
            ds.WindowWidth = 0
            ds.save_as(source)
            with self.assertRaisesRegex(ValueError, "半窗宽为零"):
                convert(job)
            del ds.WindowWidth, ds.WindowCenter
            ds.NumberOfFrames = 3
            ds.PixelData *= 3
            ds.save_as(source)
            with self.assertRaisesRegex(ValueError, "多帧自动范围"):
                convert(job)


if __name__ == "__main__":
    unittest.main()
