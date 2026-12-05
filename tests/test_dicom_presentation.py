from pathlib import Path
import struct
import tempfile
import unittest

from PIL import Image
from pydicom.dataset import Dataset, FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRBigEndian, ExplicitVRLittleEndian

from officertools.engine.common import Job
from officertools.engine.dicom import convert


class DicomPresentationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def dataset(self, values, endian="<", **fields):
        meta = FileMetaDataset()
        meta.TransferSyntaxUID = ExplicitVRLittleEndian if endian == "<" else ExplicitVRBigEndian
        ds = FileDataset(str(self.root / "presentation.dcm"), {}, file_meta=meta, preamble=b"\0" * 128)
        ds.is_little_endian, ds.is_implicit_VR = endian == "<", False
        ds.Rows, ds.Columns = 1, len(values)
        ds.BitsAllocated, ds.BitsStored, ds.HighBit, ds.PixelRepresentation = 16, 16, 15, 0
        ds.SamplesPerPixel, ds.PhotometricInterpretation = 1, "MONOCHROME2"
        ds.PixelData = struct.pack(endian + str(len(values)) + "H", *values)
        for key, value in fields.items():
            setattr(ds, key, value)
        return ds

    def lut(self, ds, values, depth=8, name="PresentationLUTSequence", first=0):
        item = Dataset()
        item.LUTDescriptor = [len(values) if len(values) != 65536 else 0, first, depth]
        endian = "<" if ds.is_little_endian else ">"
        item.add_new(0x00283006, "OW", bytes(values) if depth == 8 else
                     struct.pack(endian + str(len(values)) + "H", *values))
        setattr(ds, name, [item])
        return item

    def render(self, ds, **options):
        path = self.root / "presentation.dcm"
        ds.save_as(path)
        result = convert(Job("dicom-preview", {"file": str(path), **options}, self.root / "output"))
        with Image.open(result.files[0]) as image:
            return list(image.getdata())

    def test_window_to_high_precision_presentation_has_no_eight_bit_intermediate(self):
        values = list(range(4096))
        expected = [255 if index % 2 else 0 for index in values]
        ds = self.dataset(values, WindowWidth=4096, WindowCenter=2048)
        self.lut(ds, expected)
        self.assertEqual(self.render(ds), expected)

    def test_voi_lut_uses_declared_full_range_not_observed_minmax(self):
        ds = self.dataset([0, 1])
        self.lut(ds, [21845, 43690], depth=16, name="VOILUTSequence")
        self.lut(ds, [0, 60, 180, 255])
        self.assertEqual(self.render(ds), [60, 180])

    def test_presentation_sequence_defines_polarity_without_extra_monochrome_inversion(self):
        ds = self.dataset([0, 1, 2, 3], PhotometricInterpretation="MONOCHROME1",
                          PresentationLUTShape="INVERSE", WindowWidth=4, WindowCenter=2)
        self.lut(ds, [240, 160, 80, 0])
        self.assertEqual(self.render(ds), [240, 160, 80, 0])
        del ds.PresentationLUTSequence
        self.assertEqual(self.render(ds), [255, 170, 85, 0])

    def test_presentation_endian_and_depth_rescale_to_display_bytes(self):
        for endian in ("<", ">"):
            for depth in (8, 12, 16):
                with self.subTest(endian=endian, depth=depth):
                    ds = self.dataset([0, 1, 2, 3], endian, WindowWidth=4, WindowCenter=2)
                    maximum = (1 << depth) - 1
                    self.lut(ds, [0, maximum // 3, maximum * 2 // 3, maximum], depth)
                    self.assertEqual(self.render(ds), [0, 85, 170, 255])

    def test_full_length_and_one_entry_presentation_tables(self):
        ds = self.dataset([0, 32768, 65535], WindowWidth=65536, WindowCenter=32768)
        self.lut(ds, list(range(65536)), depth=16)
        self.assertEqual(self.render(ds), [0, 128, 255])
        self.lut(ds, [70])
        self.assertEqual(self.render(ds), [70, 70, 70])

    def test_presentation_sequence_validates_descriptor_and_item_count(self):
        ds = self.dataset([0, 1])
        item = self.lut(ds, [0, 255], first=1)
        with self.assertRaisesRegex(ValueError, "首个输入"):
            self.render(ds)
        ds.PresentationLUTSequence = []
        with self.assertRaisesRegex(ValueError, "仅包含一个表"):
            self.render(ds)
        ds.PresentationLUTSequence = [item, item]
        with self.assertRaisesRegex(ValueError, "仅包含一个表"):
            self.render(ds)


if __name__ == "__main__":
    unittest.main()
