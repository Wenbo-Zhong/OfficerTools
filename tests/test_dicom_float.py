from pathlib import Path
import struct
import tempfile
import unittest

from PIL import Image
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import (ExplicitVRBigEndian, ExplicitVRLittleEndian,
                        ParametricMapStorage, RLELossless, generate_uid)

from officertools.engine.common import Job
from officertools.engine.dicom import convert


class FloatingDicomTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def dataset(self, values, bits=32, endian="<", **fields):
        meta = FileMetaDataset()
        meta.TransferSyntaxUID = ExplicitVRLittleEndian if endian == "<" else ExplicitVRBigEndian
        meta.MediaStorageSOPClassUID = ParametricMapStorage
        meta.MediaStorageSOPInstanceUID = generate_uid()
        ds = FileDataset(str(self.root / "float.dcm"), {}, file_meta=meta, preamble=b"\0" * 128)
        ds.is_little_endian, ds.is_implicit_VR = endian == "<", False
        ds.Rows, ds.Columns, ds.BitsAllocated = 1, len(values), bits
        ds.SamplesPerPixel, ds.PhotometricInterpretation = 1, "MONOCHROME2"
        key, code = ("FloatPixelData", "f") if bits == 32 else ("DoubleFloatPixelData", "d")
        setattr(ds, key, struct.pack(endian + str(len(values)) + code, *values))
        for key, value in fields.items():
            setattr(ds, key, value)
        return ds

    def render(self, ds, **options):
        path = self.root / "float.dcm"
        ds.save_as(path)
        result = convert(Job("dicom-preview", {"file": str(path), **options}, self.root / "output"))
        frames = []
        for file in result.files:
            with Image.open(file) as image:
                self.assertEqual(image.mode, "L")
                frames.append(list(image.getdata()))
        return frames, result

    def test_native_float_endian_and_multiframe_preserve_fractional_contrast(self):
        for bits in (32, 64):
            for endian in ("<", ">"):
                with self.subTest(bits=bits, endian=endian):
                    ds = self.dataset([.125, .25, .375, .5, -.5, -.375, -.25, -.125],
                                      bits, endian, Columns=4, NumberOfFrames=2)
                    self.assertEqual(self.render(ds)[0], [[0, 85, 170, 255]] * 2)

    def test_float_exact_window_and_sigmoid_do_not_require_integer_fields(self):
        for function, expected in (("LINEAR_EXACT", [0, 0, 128, 255, 255]),
                                   ("SIGMOID", [5, 30, 128, 225, 250])):
            ds = self.dataset([0, .25, .5, .75, 1], WindowCenter=.5, WindowWidth=.5,
                              VOILUTFunction=function)
            self.assertEqual(self.render(ds)[0], [expected])

    def test_nan_and_infinities_are_reported_and_masked_after_inverse(self):
        for bits in (32, 64):
            with self.subTest(bits=bits):
                ds = self.dataset([float("nan"), float("inf"), -float("inf"), 0, .25, .5], bits,
                                  PresentationLUTShape="INVERSE")
                frames, result = self.render(ds)
                self.assertEqual(frames, [[0, 0, 0, 255, 127, 0]])
                self.assertIn("3 个非有限像素", result.message)
                # A window must not allow NaN/inf to enter round()/int().
                self.assertEqual(self.render(ds, **{"window-width": "2", "window-center": ".5"})[0],
                                 [[0, 0, 0, 127, 64, 0]])

    def test_padding_range_excluded_from_float_range(self):
        for bits, prefix in ((32, "Float"), (64, "DoubleFloat")):
            with self.subTest(bits=bits):
                fields = {prefix + "PixelPaddingValue": 99,
                          prefix + "PixelPaddingRangeLimit": 100}
                ds = self.dataset([99, .125, .25, .375, 100], bits, **fields)
                self.assertEqual(self.render(ds)[0], [[255, 0, 128, 255, 255]])
                setattr(ds, prefix + "PixelPaddingValue", float("nan"))
                setattr(ds, prefix + "PixelPaddingRangeLimit", float("nan"))
                self.assertEqual(self.render(ds)[0][0][1], 0)
                del ds[prefix + "PixelPaddingRangeLimit"]
                with self.assertRaisesRegex(ValueError, "必须同时"):
                    self.render(ds)

    def test_double_range_handles_extremes_and_subnormal_values(self):
        for values, expected in (
            ([-1e308, -5e307, 0, 5e307, 1e308], [0, 64, 128, 191, 255]),
            ([5e-324, 1e-323, 1.5e-323], [0, 128, 255]),
            ([1e308, 1e308], [0, 0]),
        ):
            with self.subTest(values=values):
                self.assertEqual(self.render(self.dataset(values, 64))[0], [expected])
        ds = self.dataset([-1e308, -5e307, 0, 5e307, 1e308], 64,
                          WindowWidth=1e308, WindowCenter=5e307, VOILUTFunction="LINEAR_EXACT")
        self.assertEqual(self.render(ds)[0], [[0, 0, 0, 128, 255]])

    def test_all_nonfinite_and_overflowed_modality_are_reported(self):
        ds = self.dataset([float("nan"), float("inf")])
        frames, result = self.render(ds)
        self.assertEqual(frames, [[0, 0]])
        self.assertIn("2 个非有限像素", result.message)
        ds = self.dataset([0, 1e308], 64, RescaleSlope=2, RescaleIntercept=0)
        frames, result = self.render(ds)
        self.assertEqual(frames, [[0, 0]])
        self.assertIn("1 个非有限像素", result.message)

    def test_float_without_file_header_uses_detected_encoding(self):
        for endian in ("<", ">"):
            ds = self.dataset([.25, .5, .75], 64, endian)
            ds.preamble, ds.file_meta = None, FileMetaDataset()
            self.assertEqual(self.render(ds)[0], [[0, 128, 255]])

    def test_conflicting_or_invalid_float_pixel_parameters_are_rejected(self):
        for changes, message in (
            ({"BitsAllocated": 64}, "32 位"),
            ({"PhotometricInterpretation": "RGB"}, "MONOCHROME2"),
            ({"BitsStored": 32}, "不应包含"),
            ({"PixelData": b"\0" * 8}, "多种像素数据"),
            ({"FloatPixelData": b"\0" * 4}, "不完整"),
        ):
            with self.subTest(changes=changes):
                ds = self.dataset([0, 1])
                for key, value in changes.items():
                    setattr(ds, key, value)
                with self.assertRaisesRegex(ValueError, message):
                    self.render(ds)
        ds = self.dataset([0, 1])
        ds.file_meta.TransferSyntaxUID = RLELossless
        with self.assertRaisesRegex(ValueError, "浮点像素不支持"):
            self.render(ds)


if __name__ == "__main__":
    unittest.main()
