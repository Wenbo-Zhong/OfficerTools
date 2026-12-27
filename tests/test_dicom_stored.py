"""Stored samples survive native packing, RLE and verified RGB JPEG 2000."""
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zlib

from PIL import Image
from pydicom.encaps import encapsulate
from pydicom.uid import ExplicitVRBigEndian, ExplicitVRLittleEndian, JPEG2000, RLELossless

from officertools.engine.common import Cancelled, Job, find_tool
from officertools.engine.dicom import convert
from test_dicom_j2k_color import dataset, encode, sample


def read_samples(path):
    """Read actual network-order channels. Pillow's RGB view drops the low byte."""
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("Not PNG")
    width, height, bits, color, compression, method, interlace = struct.unpack(">IIBBBBB", data[16:29])
    if (bits, compression, method, interlace) != (16, 0, 0, 0) or color not in (0, 2):
        raise ValueError("Incorrect PNG encoding")
    offset, payload = 8, bytearray()
    while offset < len(data):
        length, name = struct.unpack_from(">I4s", data, offset)
        if name == b"IDAT":
            payload.extend(data[offset+8:offset+8+length])
        offset += length+12
    channels = 3 if color else 1
    rows = zlib.decompress(payload)
    stride = width*channels*2+1
    if len(rows) != stride*height or any(rows[::stride]):
        raise ValueError("Expected complete unfiltered PNG rows")
    raw = b"".join(rows[i+1:i+stride] for i in range(0, len(rows), stride))
    return (width, height, channels), [v for v, in struct.iter_unpack(">H", raw)]


class StoredPixelTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "原值.dcm"
        self.out = self.root / "out"

    def gray(self):
        ds = dataset(self.root, 12, ExplicitVRLittleEndian)
        ds.Rows, ds.Columns, ds.SamplesPerPixel = 2, 3, 1
        del ds.PlanarConfiguration
        ds.PhotometricInterpretation = "MONOCHROME1"
        ds.HighBit = 14
        ds.RescaleIntercept, ds.RescaleSlope = -1024, 2
        ds.WindowWidth, ds.WindowCenter, ds.PixelPaddingValue = 128, 64, 4095
        ds.PixelData = struct.pack("<6H", *(0x8005 | v << 3 for v in (0, 1, 2, 256, 257, 4095)))
        return ds

    def job(self, **options):
        return Job("dicom-preview", {"file": str(self.source), "stored-png16": "1", **options}, self.out)

    @unittest.skipUnless(find_tool(["ffmpeg"]), "FFmpeg required")
    def test_unsigned_native_gray_bypasses_inversion_lut_and_padding(self):
        self.gray().save_as(self.source)
        previous = self.source.read_bytes()
        result = convert(self.job())
        self.assertIn("不反转", result.message)
        path, = result.files
        self.assertEqual(path.name, "原值_stored16_001.png")
        self.assertEqual(read_samples(path), ((3, 2, 1), [0, 1, 2, 256, 257, 4095]))
        snapshot = path.read_bytes()
        again, = convert(self.job()).files
        self.assertNotEqual(again, path)
        self.assertEqual(snapshot, path.read_bytes())
        display, = convert(self.job(**{"stored-png16": "0"})).files
        self.assertEqual(display.read_bytes()[24], 8)
        self.assertEqual(self.source.read_bytes(), previous)

    @unittest.skipUnless(find_tool(["ffmpeg"]), "FFmpeg required")
    def test_big_endian_planar_rgb_multiframe_crosses_chunk_boundary(self):
        ds = dataset(self.root, 16, ExplicitVRBigEndian)
        ds.is_little_endian = False
        ds.PlanarConfiguration = 1
        ds.Rows, ds.Columns = 129, 257
        frames = [[(v*513 + seed) & 65535 for v in range(129*257*3)] for seed in (51, 22)]
        ds.NumberOfFrames = 2
        ds.PixelData = b"".join(struct.pack(f">{len(f)}H", *(f[::3]+f[1::3]+f[2::3])) for f in frames)
        ds.save_as(self.source)
        files = convert(self.job()).files
        self.assertEqual(len(files), 2)
        for index, path in enumerate(files):
            self.assertEqual(read_samples(path), ((257, 129, 3), frames[index]))

    @unittest.skipUnless(find_tool(["ffmpeg"]), "FFmpeg required")
    def test_rle_rgb_reorders_planes_without_rescaling_or_dropping_bits(self):
        ds = dataset(self.root, 16, RLELossless)
        ds.Rows, ds.Columns = 1, 3
        values = [0, 1, 257, 255, 256, 65535, 127, 128, 60001]
        segments = [bytes([2] + [(v >> shift) & 255 for v in values[c::3]])
                    for c in range(3) for shift in (8, 0)]
        header = struct.pack("<16I", 6, 64, 68, 72, 76, 80, 84, *([0]*9))
        ds.PixelData = encapsulate([header+b"".join(segments)])
        ds["PixelData"].is_undefined_length = True
        ds.save_as(self.source)
        path, = convert(self.job()).files
        self.assertEqual(read_samples(path), ((3, 1, 3), values))

    @unittest.skipUnless(find_tool(["ffmpeg"]), "FFmpeg required")
    def test_reversible_jpeg2000_two_frames_and_prior_frame_not_published_on_failure(self):
        ds = dataset(self.root, 12)
        ds.NumberOfFrames = 2
        expected = [sample(12, i) for i in (33, 7)]
        frames = [encode(12, f) for f in expected]
        ds.PixelData = encapsulate([frames[0], b"not JPEG2000"])
        ds["PixelData"].is_undefined_length = True
        ds.save_as(self.source)
        with self.assertRaisesRegex(ValueError, "码流"):
            convert(self.job())
        self.assertEqual(list(self.out.iterdir()), [])
        ds.PixelData = encapsulate(frames, fragments_per_frame=2)
        ds.save_as(self.source)
        files = convert(self.job()).files
        self.assertEqual(len(files), 2)
        for path, frame in zip(files, expected):
            self.assertEqual(read_samples(path), ((64, 48, 3), frame))

    def test_conflicting_options_and_profiles_rejected_before_encoding(self):
        self.gray().save_as(self.source)
        conflicts = {"fmt": "jpeg", "jpeg-quality": "72", "scale": "99", "scale-filter": "nearest",
                     "voi-mode": "range", "voi-preset": "2", "window-width": "50", "window-center": "1",
                     "show-overlays": "1", "overlay-origin": "1,1", "overlay-color": "#FF0000",
                     "big-endian-32": "integer", "acr-nema": "1"}
        for key, value in [*conflicts.items(), ("display-profile", "original-gray"),
                           ("display-profile", "original-color")]:
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                convert(self.job(**{key: value}))
        self.assertEqual(list(self.out.iterdir()), [])

    def test_display_only_inputs_and_short_frames_rejected(self):
        for field, value in (("BitsStored", 8), ("PixelRepresentation", 1), ("PhotometricInterpretation",
                              "PALETTE COLOR"), ("PixelData", b"\x00\x00"), ("NumberOfFrames", 2)):
            ds = self.gray()
            setattr(ds, field, value)
            ds.save_as(self.source)
            with self.subTest(field=field), self.assertRaises(ValueError):
                convert(self.job())
        ds = dataset(self.root, 12, JPEG2000)
        ds.PixelData = encapsulate([b"compressed"])
        ds["PixelData"].is_undefined_length = True
        ds.save_as(self.source)
        with self.assertRaisesRegex(ValueError, "可逆"):
            convert(self.job())
        self.assertEqual(list(self.out.iterdir()), [])

    def test_missing_encoder_wrong_depth_and_cancellation_leave_no_png(self):
        self.gray().save_as(self.source)
        with patch("officertools.engine.dicom_stored.find_tool", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "FFmpeg"):
                convert(self.job())

        def invalid(args, **kwargs):
            Image.new("L", (3, 2)).save(args[-1])

        with patch("officertools.engine.dicom_stored.find_tool", return_value="encoder"), \
                patch("officertools.engine.dicom_stored.run_cmd", side_effect=invalid):
            with self.assertRaisesRegex(ValueError, "位深"):
                convert(self.job())
            job = self.job()
            job.cancel.set()
            with self.assertRaises(Cancelled):
                convert(job)
        self.assertEqual(list(self.out.iterdir()), [])
