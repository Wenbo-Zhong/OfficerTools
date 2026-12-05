from pathlib import Path
import struct
import tempfile
import unittest

from PIL import Image
import pydicom

from officertools.engine.common import Job, find_tool
from officertools.engine.dispatch import run
from officertools.engine.dicom_decode import decoded_frames, decode_rle


SAMPLES = Path(pydicom.__file__).parent/"data/test_files"


class CompressedDicomTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    @unittest.skipUnless((SAMPLES/"MR_small.dcm").is_file(), "pydicom reference samples unavailable")
    def test_lossless_decoders_equal_original_pixel_data(self):
        original = pydicom.dcmread(SAMPLES/"MR_small.dcm")
        for name in ("MR_small_RLE.dcm", "MR_small_jp2klossless.dcm", "MR_small_jpeg_ls_lossless.dcm"):
            if "jpeg_ls" in name and not find_tool(["ffmpeg"]):
                continue
            with self.subTest(name=name):
                ds = pydicom.dcmread(SAMPLES/name)
                job = Job("dicom-preview", {"file": str(SAMPLES/name)}, self.root/name)
                decoded, _, _ = next(decoded_frames(ds, job))
                self.assertEqual(decoded, original.PixelData)
                output = run(job)
                self.assertEqual(len(output.files), 1)
                with Image.open(output.files[0]) as image:
                    self.assertEqual(image.size, (64, 64))
                    self.assertGreater(len(set(image.getdata())), 100)

    @unittest.skipUnless((SAMPLES/"SC_rgb_rle_2frame.dcm").is_file(), "pydicom reference samples unavailable")
    def test_rle_rgb_multiframe_and_jpeg_color(self):
        for name, count in (("SC_rgb_rle_2frame.dcm", 2), ("SC_rgb_jpeg.dcm", 1)):
            result = run(Job("dicom-preview", {"file": str(SAMPLES/name)}, self.root/name))
            self.assertEqual(len(result.files), count)
            with Image.open(result.files[0]) as image:
                self.assertEqual(image.mode, "RGB")
                if "rle" in name:
                    self.assertEqual(image.getpixel((0, 0)), (255, 0, 0))
                else:
                    # This older RGB JPEG has no YCbCr transform; an ordinary
                    # JPEG RGB conversion incorrectly makes its grey field pink.
                    self.assertEqual(image.getpixel((0, 0)), (244, 244, 244))

    @unittest.skipUnless(find_tool(["ffmpeg"]) and (SAMPLES/"JPEG-lossy.dcm").is_file(), "12-bit JPEG reference unavailable")
    def test_extended_jpeg_retains_12_bit_intensity(self):
        ds = pydicom.dcmread(SAMPLES/"JPEG-lossy.dcm")
        raw, _, _ = next(decoded_frames(ds, Job("dicom-preview", {}, self.root)))
        values = [value for value, in struct.iter_unpack("<H", raw)]
        self.assertEqual(values[:10], [1]*10)
        self.assertLessEqual(max(values), 4095)
        self.assertGreater(max(values), 255)

    def test_corrupt_rle_has_clear_error(self):
        with self.assertRaisesRegex(ValueError, "帧头"):
            decode_rle(b"", 2, 2, 1, 8)
        header = struct.pack("<16I", 1, 64, *([0]*14))
        with self.assertRaisesRegex(ValueError, "不完整"):
            decode_rle(header+b"\x7f\x00", 2, 2, 1, 8)


if __name__ == "__main__":
    unittest.main()
