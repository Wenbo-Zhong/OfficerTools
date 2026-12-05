"""Regressions for the explicitly selected original 16-bit display profile."""
from pathlib import Path
import struct
import tempfile
import unittest

from PIL import Image
from pydicom.dataset import Dataset, FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian

from officertools.catalog import BY_ID
from officertools.engine.common import Job
from officertools.engine.dicom import convert


class DicomOriginalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def dataset(self, values, **fields):
        path = self.root / "original.dcm"
        meta = FileMetaDataset()
        meta.TransferSyntaxUID = ExplicitVRLittleEndian
        ds = FileDataset(str(path), {}, file_meta=meta, preamble=b"\0" * 128)
        ds.is_little_endian, ds.is_implicit_VR = True, False
        ds.Rows, ds.Columns = 1, len(values)
        ds.BitsAllocated, ds.BitsStored, ds.HighBit = 16, 16, 15
        ds.PixelRepresentation, ds.SamplesPerPixel = 1, 1
        ds.PhotometricInterpretation = "MONOCHROME2"
        ds.PixelData = struct.pack("<" + "h" * len(values), *values)
        for key, value in fields.items():
            setattr(ds, key, value)
        return ds

    def render(self, ds, **options):
        path = self.root / "original.dcm"
        ds.save_as(path)
        before = path.read_bytes()
        result = convert(Job("dicom-preview", {"file": str(path),
                             "display-profile": "original-gray", **options}, self.root / "output"))
        self.assertEqual(path.read_bytes(), before)
        with Image.open(result.files[0]) as image:
            self.assertEqual(image.format, "PNG")
            return image.copy(), result.message

    def test_file_window_uses_fixed_point_truncation_without_changing_standard(self):
        ds = self.dataset([0, 1, 2, 1024, 2048, 4094, 4095, 5000],
                          RescaleSlope=1, RescaleIntercept=-1024,
                          WindowWidth=4095, WindowCenter=1024)
        image, message = self.render(ds)
        self.assertEqual(list(image.getdata()), [0, 0, 0, 62, 125, 251, 251, 255])
        self.assertIn("原版", message)
        standard, _ = self.render(ds, **{"display-profile": "standard"})
        self.assertEqual(list(standard.getdata()), [0, 0, 0, 64, 128, 255, 255, 255])

    def test_auto_range_includes_padding_and_preserves_odd_integer_window(self):
        ds = self.dataset([-5, 0, 1, 4], PixelPaddingValue=-5)
        image, _ = self.render(ds, **{"voi-mode": "range"})
        self.assertEqual(list(image.getdata()), [0, 159, 191, 255])
        standard, _ = self.render(ds, **{"display-profile": "standard", "voi-mode": "range"})
        self.assertEqual(list(standard.getdata()), [0, 0, 64, 255])

    def test_window_selection_manual_rounding_and_zero_span_threshold(self):
        ds = self.dataset([0, 1, 2, 3, 4], WindowWidth=[4, 8], WindowCenter=[2, 4])
        image, _ = self.render(ds, **{"voi-preset": "2"})
        self.assertEqual(list(image.getdata()), [0, 31, 63, 95, 127])
        image, _ = self.render(ds, **{"window-width": "1.4", "window-center": "2.5"})
        self.assertEqual(list(image.getdata()), [0, 0, 255, 255, 255])
        ds = self.dataset([7, 7, 7])
        image, _ = self.render(ds)
        self.assertEqual(list(image.getdata()), [255, 255, 255])
        with self.assertRaisesRegex(ValueError, "预设"):
            self.render(ds, **{"voi-mode": "window", "voi-preset": "0"})

    def test_fixed_point_resize_retains_verified_original_bottom_edge(self):
        ds = self.dataset([0, 2, 4, 6], Rows=2, Columns=2, WindowWidth=8, WindowCenter=4)
        image, _ = self.render(ds, scale="200")
        self.assertEqual(image.size, (4, 4))
        self.assertEqual(list(image.getdata()), [
            0, 20, 41, 62, 42, 63, 84, 105,
            84, 105, 127, 148, 126, 148, 169, 190,
        ])
        image, _ = self.render(ds, scale="150")
        self.assertEqual(image.size, (3, 3))
        self.assertEqual(list(image.getdata()), [0, 31, 0, 63, 95, 0, 0, 0, 0])
        with self.assertRaisesRegex(ValueError, "至少.*2"):
            self.render(ds, scale="50")
        with self.assertRaisesRegex(ValueError, "整数百分"):
            self.render(ds, scale="125.5")

    def test_outside_verified_profile_is_rejected_instead_of_silently_converted(self):
        for fields in (
            {"RescaleSlope": 2}, {"RescaleIntercept": .5},
            {"PhotometricInterpretation": "MONOCHROME1"},
            {"PixelRepresentation": 0}, {"NumberOfFrames": 2},
            {"BitsStored": 12, "HighBit": 12}, {"VOILUTFunction": "SIGMOID"},
            {"PresentationLUTShape": "INVERSE"},
        ):
            with self.subTest(fields=fields):
                ds = self.dataset([0, 1, 2, 3], **fields)
                with self.assertRaisesRegex(ValueError, "原版灰度兼容"):
                    self.render(ds)
        ds = self.dataset([0, 1, 2, 3])
        for options in ({"voi-mode": "lut"}, {"show-overlays": "1"},
                        {"display-profile": "unknown"}):
            with self.subTest(options=options):
                with self.assertRaises(ValueError):
                    self.render(ds, **options)
        item = Dataset()
        item.LUTDescriptor, item.LUTData = [4, 0, 8], bytes([0, 85, 170, 255])
        for key in ("ModalityLUTSequence", "VOILUTSequence", "PresentationLUTSequence"):
            with self.subTest(sequence=key):
                ds = self.dataset([0, 1, 2, 3], **{key: [item]})
                with self.assertRaisesRegex(ValueError, "原版灰度兼容"):
                    self.render(ds)

    def test_unsigned_low_depth_and_signed_full_range(self):
        ds = self.dataset([0, 1024, 2048, 4095], BitsStored=12, HighBit=11,
                          PixelRepresentation=0, WindowWidth=4096, WindowCenter=2048)
        image, _ = self.render(ds)
        self.assertEqual(list(image.getdata()), [0, 63, 126, 251])
        ds = self.dataset([-32768, -1, 0, 32767], WindowWidth=65536, WindowCenter=0)
        image, _ = self.render(ds)
        self.assertEqual(list(image.getdata()), [0, 95, 96, 191])

    def test_catalog_exposes_profile_and_defaults_to_standard(self):
        fields = {field.key: field for field in BY_ID["dicom-preview"].fields}
        self.assertEqual(fields["display-profile"].default, "standard")
        self.assertIn("original-gray", fields["display-profile"].options)
        self.assertIn("标准", fields["scale-filter"].help)


if __name__ == "__main__":
    unittest.main()
