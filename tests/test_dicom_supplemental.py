"""PS3.3 C.8.16.2.1.1.1: split stored pixels before grayscale transforms."""
import struct
import unittest

from PIL import Image
from pydicom.dataset import Dataset
from pydicom.encaps import encapsulate
from pydicom.uid import RLELossless

import test_dicom_presentation as presentation
from officertools.engine.common import Job
from officertools.engine.dicom import convert


class DicomSupplementalTests(unittest.TestCase):
    def setUp(self):
        self.fixture = presentation.DicomPresentationTests()
        self.fixture.setUp()
        self.root = self.fixture.root

    def tearDown(self):
        self.fixture.tearDown()

    def specimen(self, values, first=4, endian="<", **fields):
        ds = self.fixture.dataset(values, endian, PixelPresentation="COLOR", **fields)
        for color, entries in (("Red", [65535, 0, 0]), ("Green", [0, 65535, 0]),
                               ("Blue", [0, 0, 65535])):
            setattr(ds, color+"PaletteColorLookupTableDescriptor", [3, first, 16])
            setattr(ds, color+"PaletteColorLookupTableData", struct.pack(endian+"3H", *entries))
        return ds

    def render(self, ds, **options):
        path = self.root/"supplemental.dcm"
        ds.save_as(path)
        result = convert(Job("dicom-preview", {"file": str(path), **options}, self.root/"output"))
        output = []
        for file in result.files:
            with Image.open(file) as image:
                output.append((image.mode, list(image.getdata())))
        return output, result

    def test_split_uses_stored_values_and_gray_window_does_not_recolor_palette(self):
        for endian in ("<", ">"):
            with self.subTest(endian=endian):
                ds = self.specimen([0, 1, 2, 3, 4, 5, 6, 1000], endian=endian,
                                   RescaleSlope=10, RescaleIntercept=-10,
                                   WindowWidth=31, WindowCenter=5.5)
                images, result = self.render(ds)
                self.assertEqual(images, [("RGB", [
                    (0, 0, 0), (85, 85, 85), (170, 170, 170), (255, 255, 255),
                    (255, 0, 0), (0, 255, 0), (0, 0, 255), (0, 0, 255)])])
                self.assertIn("补充调色板", result.message)
                alternate, _ = self.render(ds, **{"window-width": "11", "window-center": "-4.5"})
                self.assertEqual(alternate[0][1][4:], images[0][1][4:])
                self.assertEqual(alternate[0][1][:4], [(0, 0, 0)]+[(255, 255, 255)]*3)

    def test_range_excludes_color_indices_and_preserves_padding_and_gray_presentation(self):
        ds = self.specimen([0, 10, 20, 30, 100, 101, 999], first=100, PixelPaddingValue=0)
        self.fixture.lut(ds, [240, 160, 80, 0])
        images, _ = self.render(ds, **{"voi-mode": "range"})
        self.assertEqual(images[0][1], [
            (240, 240, 240), (240, 240, 240), (80, 80, 80), (0, 0, 0),
            (255, 0, 0), (0, 255, 0), (0, 0, 255)])

    def test_pure_color_and_pure_gray_frames_keep_their_own_pipeline(self):
        ds = self.specimen([4, 5, 6, 1000])
        self.assertEqual(self.render(ds)[0][0], ("RGB", [(255, 0, 0), (0, 255, 0),
                                                       (0, 0, 255), (0, 0, 255)]))
        ds = self.specimen([0, 1, 2, 3])
        self.assertEqual(self.render(ds)[0][0], ("RGB", [(0, 0, 0), (85, 85, 85),
                                                       (170, 170, 170), (255, 255, 255)]))

    def test_signed_first_mapped_value_is_compared_before_rescale(self):
        ds = self.specimen([0, 1, 2, 3, 4], first=-1)
        ds.PixelRepresentation = 1
        ds.PixelData = struct.pack("<5h", -3, -2, -1, 0, 10)
        ds.RescaleSlope, ds.RescaleIntercept = 2, -100
        images, _ = self.render(ds)
        self.assertEqual(images[0][1], [(0, 0, 0), (255, 255, 255),
                                       (255, 0, 0), (0, 255, 0), (0, 0, 255)])

    def test_signed_descriptor_count_is_unsigned_and_zero_means_full_length(self):
        for count in (32769, 65536):
            with self.subTest(count=count):
                ds = self.specimen([0, 1, 2], first=-1)
                ds.PixelRepresentation = 1
                ds.PixelData = struct.pack("<3h", -2, -1, 32767)
                for offset in range(3):
                    ds.add_new((0x0028, 0x1101+offset), "SS",
                               [count-65536 if count < 65536 else 0, -1, 16])
                    entries = [0]*count
                    entries[0 if offset == 0 else 32768] = 65535
                    ds.add_new((0x0028, 0x1201+offset), "OW", struct.pack("<"+str(count)+"H", *entries))
                self.assertEqual(self.render(ds)[0][0][1], [(0, 0, 0), (255, 0, 0), (0, 255, 255)])

    def test_mixed_mr_and_ct_frames_use_frame_type_not_global_color(self):
        for sequence in ("MRImageFrameTypeSequence", "CTImageFrameTypeSequence"):
            with self.subTest(sequence=sequence):
                ds = self.specimen([0, 4, 5, 6])
                ds.NumberOfFrames = 2
                ds.PixelData *= 2
                ds.PixelPresentation = "MIXED"
                groups = []
                for mode in ("COLOR", "MONOCHROME"):
                    item, group = Dataset(), Dataset()
                    item.PixelPresentation = mode
                    setattr(group, sequence, [item])
                    groups.append(group)
                ds.PerFrameFunctionalGroupsSequence = groups
                images, _ = self.render(ds)
                self.assertEqual(images[0][1], [(0, 0, 0), (255, 0, 0), (0, 255, 0), (0, 0, 255)])
                self.assertEqual(images[1], ("L", [0, 170, 212, 255]))
                del groups[1][sequence]
                with self.assertRaisesRegex(ValueError, "MIXED|逐帧"):
                    self.render(ds)

    def test_shared_frame_type_and_lossless_rle_use_same_color_indices(self):
        ds = self.specimen([0, 1, 4, 5])
        ds.PixelPresentation = "MIXED"
        item, group = Dataset(), Dataset()
        item.PixelPresentation = "COLOR"
        group.MRImageFrameTypeSequence = [item]
        ds.SharedFunctionalGroupsSequence = [group]
        expected = [("RGB", [(0, 0, 0), (255, 255, 255), (255, 0, 0), (0, 255, 0)])]
        self.assertEqual(self.render(ds)[0], expected)
        high, low = bytes([3, 0, 0, 0, 0]), bytes([3, 0, 1, 4, 5])
        header = struct.pack("<16I", 2, 64, 64+len(high), *([0]*13))
        ds.PixelData = encapsulate([header+high+low])
        ds["PixelData"].is_undefined_length = True
        ds.file_meta.TransferSyntaxUID = RLELossless
        self.assertEqual(self.render(ds)[0], expected)

    def test_invalid_supplemental_tables_and_enhanced_blending_are_explicit(self):
        for attribute, value, message in (
            ("GreenPaletteColorLookupTableDescriptor", [3, 5, 16], "一致"),
            ("BluePaletteColorLookupTableDescriptor", [3, 4, 8], "16 位"),
            ("RedPaletteColorLookupTableData", b"", "长度"),
            ("LossyImageCompression", "01", "有损"),
            ("PhotometricInterpretation", "PALETTE COLOR", "MONOCHROME2"),
        ):
            with self.subTest(attribute=attribute):
                ds = self.specimen([0, 4, 5, 6])
                setattr(ds, attribute, value)
                with self.assertRaisesRegex(ValueError, message):
                    self.render(ds)
        ds = self.specimen([0, 4, 5, 6])
        del ds.BluePaletteColorLookupTableData
        with self.assertRaisesRegex(ValueError, "Blue|蓝|数据"):
            self.render(ds)
        ds = self.specimen([0, 4, 5, 6])
        ds.PixelPresentation = "MIXED"
        with self.assertRaisesRegex(ValueError, "MIXED|逐帧"):
            self.render(ds)
        ds.PixelPresentation = "MONOCHROME"
        ds.DataFrameAssignmentSequence = [Dataset()]
        with self.assertRaisesRegex(ValueError, "增强.*调色板"):
            self.render(ds)
        ds = self.specimen([0, 4, 5, 6])
        group, item = Dataset(), Dataset()
        item.PixelPresentation = "MONOCHROME"
        group.CTImageFrameTypeSequence = [item]
        ds.SharedFunctionalGroupsSequence = [group]
        with self.assertRaisesRegex(ValueError, "不一致"):
            self.render(ds)
        del ds.SharedFunctionalGroupsSequence
        ds.PixelPresentation = "TRUE_COLOR"
        with self.assertRaisesRegex(ValueError, "TRUE_COLOR"):
            self.render(ds)


if __name__ == "__main__":
    unittest.main()
