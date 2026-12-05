"""Actual original JPEG goldens for public GE/Toshiba DICOM reference inputs."""
import hashlib
from pathlib import Path
import tempfile
import unittest

import pydicom
from PIL import Image
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian

from officertools.catalog import BY_ID
from officertools.engine.common import Job
from officertools.engine.dicom import convert


class DicomJpegTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_original_jpeg_matches_actual_vendor_exports_byte_for_byte(self):
        samples = Path(pydicom.__file__).parent / "data/test_files"
        references = (
            ("CT_small", (128, 128), "836ae489172a20e5e886699644fa4416983ab6d949dbbf4cf0fc816b233f0918"),
            ("MR_small", (64, 64), "4b34978af86dd1789ad73de9bc8115889616f94e808fc78c7dabe7754705882c"),
        )
        for name, size, expected_hash in references:
            with self.subTest(name=name):
                source = samples / (name + ".dcm")
                before = source.read_bytes()
                result = convert(Job("dicom-preview", {
                    "file": str(source), "display-profile": "original-gray", "fmt": "jpeg"},
                    self.root / name))
                self.assertEqual(len(result.files), 1)
                with Image.open(result.files[0]) as image:
                    self.assertEqual(image.format, "JPEG")
                    self.assertEqual(image.size, size)
                self.assertEqual(hashlib.sha256(result.files[0].read_bytes()).hexdigest(), expected_hash)
                self.assertEqual(source.read_bytes(), before)
                self.assertIn("JPEG", result.message)

    def test_graphical_format_defaults_to_png_and_exposes_jpeg(self):
        fields = {field.key: field for field in BY_ID["dicom-preview"].fields}
        self.assertEqual(fields["fmt"].default, "png")
        self.assertEqual(fields["fmt"].options, ("png", "jpeg"))
        self.assertIn("80", fields["fmt"].help)
        self.assertEqual(fields["jpeg-quality"].default, "80")

    def test_original_quality_and_scale_match_actual_vendor_files(self):
        samples = Path(pydicom.__file__).parent / "data/test_files"
        for name, quality, scale, size, expected_hash in (
            ("CT_small", 50, 150, (192, 192), "eeb26dc9f8f7d8c116ca566d4e360701e575cf3810963532a7414c0108f0242c"),
            ("MR_small", 85, 200, (128, 128), "8a6eeeed7f6370b0d74ad5f8f8049236b82fb9d9cde418f8efccd03be1a5e744"),
        ):
            with self.subTest(name=name, quality=quality, scale=scale):
                source = samples / (name + ".dcm")
                before = source.read_bytes()
                result = convert(Job("dicom-preview", {
                    "file": str(source), "display-profile": "original-gray", "fmt": "jpeg",
                    "jpeg-quality": str(quality), "scale": str(scale)}, self.root / name))
                self.assertEqual(hashlib.sha256(result.files[0].read_bytes()).hexdigest(), expected_hash)
                with Image.open(result.files[0]) as image:
                    self.assertEqual(image.size, size)
                self.assertIn("质量 {}".format(quality), result.message)
                self.assertEqual(source.read_bytes(), before)

    def test_jpeg_quality_validation_does_not_affect_png(self):
        source = Path(pydicom.__file__).parent / "data/test_files/MR_small.dcm"
        for value in ("4", "96", "nan", "inf", "5.5", "bad"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "5～95"):
                convert(Job("dicom-preview", {
                    "file": str(source), "fmt": "jpeg", "jpeg-quality": value}, self.root / value))
        first = convert(Job("dicom-preview", {"file": str(source)}, self.root / "default"))
        second = convert(Job("dicom-preview", {
            "file": str(source), "jpeg-quality": "bad"}, self.root / "png"))
        self.assertEqual(first.files[0].read_bytes(), second.files[0].read_bytes())

    def test_quality_95_retains_original_negative_half_coefficient(self):
        # Independent libjpeg coefficient extraction from original Demo q95:
        # block (row=57, column=35), frequency (2,2) is -1, not 0.
        # This isolated 8x8 input retains the same complete block's gray pixels.
        from officertools.engine.dicom_original_jpeg import coefficients
        image = Image.frombytes("L", (8, 8), bytes.fromhex(
            "62626060605e5c5a5e5c5a58585856545c5a56525252524e5652504c4c4a4a44"
            "4a46443c3b3b392b3b31291d1b19170b1b0b0507070707070707070707070707"))
        table = [2, 1, 1, 2, 2, 4, 5, 6, 1, 1, 1, 2, 3, 6, 6, 6,
                 1, 1, 2, 2, 4, 6, 7, 6, 1, 2, 2, 3, 5, 9, 8, 6,
                 2, 2, 4, 6, 7, 11, 10, 8, 2, 4, 6, 6, 8, 10, 11, 9,
                 5, 6, 8, 9, 10, 12, 12, 10, 7, 9, 10, 10, 11, 10, 10, 10]
        self.assertEqual(int(coefficients(image, table)[0, 0, 18]), -1)

    def test_jpeg_dimension_limit_does_not_restrict_default_png(self):
        path = self.root / "wide.dcm"
        meta = FileMetaDataset()
        meta.TransferSyntaxUID = ExplicitVRLittleEndian
        ds = FileDataset(str(path), {}, file_meta=meta, preamble=b"\0" * 128)
        ds.is_little_endian, ds.is_implicit_VR = True, False
        ds.Rows, ds.Columns = 1, 65501
        ds.SamplesPerPixel, ds.PhotometricInterpretation = 1, "MONOCHROME2"
        ds.BitsAllocated, ds.BitsStored, ds.HighBit, ds.PixelRepresentation = 16, 16, 15, 1
        ds.PixelData = b"\0\0" * ds.Columns
        ds.save_as(path)
        before = path.read_bytes()
        with self.assertRaisesRegex(ValueError, "65,500"):
            convert(Job("dicom-preview", {"file": str(path), "fmt": "jpeg"}, self.root / "jpeg"))
        result = convert(Job("dicom-preview", {"file": str(path)}, self.root / "png"))
        with Image.open(result.files[0]) as image:
            self.assertEqual(image.format, "PNG")
            self.assertEqual(image.size, (65501, 1))
        self.assertEqual(path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
