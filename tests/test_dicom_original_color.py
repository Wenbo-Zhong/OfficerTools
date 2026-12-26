"""Pixel comparisons with DCM2JPG 11/02, including D4's original BMPs."""
import hashlib
import io
from pathlib import Path
import struct
import tempfile
import unittest
import zipfile

from PIL import Image
import pydicom

from officertools.catalog import BY_ID
from officertools.engine.common import Job
from officertools.engine.dicom import convert


class OriginalColorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.archive = zipfile.ZipFile(Path(__file__).resolve().parents[1] / "docs/assets/dcm1221.zip")
        self.addCleanup(self.archive.close)

    def sample(self, name):
        return pydicom.dcmread(io.BytesIO(self.archive.read(name + ".dcm")))

    def render(self, ds, **options):
        source = self.root / "彩色.dcm"
        ds.save_as(source)
        before = source.read_bytes()
        result = convert(Job("dicom-preview", {
            "file": str(source), "display-profile": "original-color", **options}, self.root / "out"))
        self.assertEqual(before, source.read_bytes())
        frames = []
        for file in result.files:
            with Image.open(file) as im:
                self.assertEqual(im.size, (ds.Columns, ds.Rows))
                self.assertEqual(im.format, "PNG")
                frames.append(im.convert("RGB").tobytes())
        return frames

    def test_archived_original_bmps_and_standard_profile(self):
        profile = next(f for f in BY_ID["dicom-preview"].fields if f.key == "display-profile")
        self.assertEqual(profile.default, "standard")
        self.assertIn("original-color", profile.options)
        for name in ("rgb", "planar", "ybr", "palette"):
            with self.subTest(name=name), Image.open(io.BytesIO(self.archive.read(name + ".bmp"))) as im:
                ds = self.sample(name)
                self.assertEqual(self.render(ds), [im.convert("RGB").tobytes()])
                if name in ("ybr", "palette"):
                    self.assertNotEqual(self.render(ds, **{"display-profile": "standard"}),
                                        [im.convert("RGB").tobytes()])

    def test_green_rounding_before_luminance_for_all_chroma_pairs(self):
        # RGB bytes of two real exports, row=Cr, column=Cb. Odd Y exposes
        # the different half-tie result from rounding the final sum.
        ds = self.sample("ybr")
        ds.Rows = ds.Columns = 256
        for y, digest in (
            (127, "747b23a12524bbc2982c094faad7d1e74fb20f203c8f8349c114712836ff13b6"),
            (128, "af03cf28da268e17bcf952dd90f07a219eae42b7d5c19dff34b3c242c16cd7d1"),
        ):
            ds.PlanarConfiguration = 0
            ds.PixelData = bytes(v for cr in range(256) for cb in range(256) for v in (y, cb, cr))
            pixels, = self.render(ds)
            self.assertEqual(hashlib.sha256(pixels).hexdigest(), digest)
            ds.PlanarConfiguration = 1
            ds.PixelData = b"".join(ds.PixelData[i::3] for i in range(3))
            self.assertEqual(self.render(ds), [pixels])

    def test_palette_fixed_point_gain_and_high_byte(self):
        ds = self.sample("palette")
        ds.PixelData = bytes(i % 201 for i in range(256))
        for i in range(3):
            ds[0x281101 + i].value = [256, 0, 16]
            ds[0x281201 + i].value = struct.pack("<256H", *(i * 257 for i in range(256)))
        pixels, = self.render(ds)
        self.assertEqual(hashlib.sha256(pixels).hexdigest(),
                         "3a64000b7d3647b3022ff00b8cefd6becb8f7309cf2df064302fc0c955ec19d0")
        for i in range(3):
            ds[0x281201 + i].value = struct.pack("<256H", *(i << 8 for i in range(256)))
        self.assertEqual(self.render(ds), [pixels])

    def test_multiframe_palette_uses_first_index_range_and_preserves_order(self):
        ds = self.sample("palette")
        ds.NumberOfFrames = 2
        wide = ds.PixelData
        narrow = bytes(i % 4 for i in wide)
        for first, second, dark in ((wide, narrow, 19), (narrow, wide, 43)):
            ds.PixelData = first + second
            a, b = self.render(ds)
            self.assertEqual(a[:3], bytes([dark] * 3))
            self.assertEqual(a[12:15], bytes([dark, 255, dark] if first == wide else [dark] * 3))
            self.assertEqual(b[12:15], bytes([dark, 255, dark] if second == wide else [dark] * 3))

    def test_unverified_inputs_are_not_silently_rendered(self):
        for options in ({"fmt": "jpeg"}, {"scale": "120"}, {"show-overlays": "1"},
                        {"voi-mode": "lut"}, {"window-width": "80"}):
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, "原版彩色"):
                self.render(self.sample("rgb"), **options)
        for name in ("enhanced", "slope", "rle"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "原版彩色"):
                self.render(self.sample(name))
        ds = self.sample("palette")
        ds.BluePaletteColorLookupTableDescriptor = [8, 1, 16]
        with self.assertRaisesRegex(ValueError, "原版彩色"):
            self.render(ds)
