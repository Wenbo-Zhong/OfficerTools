"""PS3.3 C.7.6.23 / C.8.24.3.3, controlled Enhanced US specimens."""
import struct
import unittest

from PIL import Image, ImageCms
from pydicom.dataset import Dataset
from pydicom.encaps import encapsulate
from pydicom.uid import EnhancedUSVolumeStorage, RLELossless

import test_dicom_presentation as presentation
from officertools.engine.common import Job
from officertools.engine.dicom import convert


class DicomEnhancedTests(unittest.TestCase):
    def setUp(self):
        self.fixture = presentation.DicomPresentationTests()
        self.fixture.setUp()
        self.root = self.fixture.root

    def tearDown(self):
        self.fixture.tearDown()

    def specimen(self, frames, assignments, depth=8, endian="<"):
        """Frames: (time index, plane index, data type, stored pixel values)."""
        ds = self.fixture.dataset(frames[0][3], endian)
        ds.SOPClassUID = EnhancedUSVolumeStorage
        ds.BitsAllocated, ds.BitsStored, ds.HighBit = depth, depth, depth - 1
        ds.NumberOfFrames = len(frames)
        ds.RescaleSlope, ds.RescaleIntercept = 1, 0
        ds.PresentationLUTShape = "IDENTITY"
        ds.DimensionOrganizationType = "3D_TEMPORAL"
        ds.LossyImageCompression = "00"
        ds.ICCProfile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        ds.PixelData = struct.pack(endian + str(sum(len(row[3]) for row in frames)) +
                                  ("B" if depth == 8 else "H"),
                                  *(value for row in frames for value in row[3]))
        dimensions = []
        for pointer, group in ((0x0020930D, 0x00209310), (0x00209301, 0x0020930E),
                               (0x00189808, 0x00189807)):
            item = Dataset()
            item.DimensionIndexPointer = pointer
            item.FunctionalGroupPointer = group
            dimensions.append(item)
        ds.DimensionIndexSequence = dimensions
        kinds = list(dict.fromkeys(row[2] for row in frames))
        groups = []
        for temporal, plane, kind, _ in frames:
            group, content, data_type, position, time = (Dataset() for _ in range(5))
            content.DimensionIndexValues = [temporal, plane, kinds.index(kind) + 1]
            group.FrameContentSequence = [content]
            data_type.DataType = kind
            group.ImageDataTypeSequence = [data_type]
            position.ImagePositionVolume = [0, 0, plane]
            group.PlanePositionVolumeSequence = [position]
            time.TemporalPositionTimeOffset = temporal * 100
            group.TemporalPositionSequence = [time]
            groups.append(group)
        ds.PerFrameFunctionalGroupsSequence = groups
        shared, orientation = Dataset(), Dataset()
        orientation.ImageOrientationVolume = [1, 0, 0, 0, 1, 0]
        shared.PlaneOrientationVolumeSequence = [orientation]
        ds.SharedFunctionalGroupsSequence = [shared]
        ds.DataFrameAssignmentSequence = []
        for kind, path, bits in assignments:
            item = Dataset()
            item.DataType, item.DataPathAssignment = kind, path
            if bits is not None:
                item.BitsMappedToColorLookupTable = bits
            ds.DataFrameAssignmentSequence.append(item)
        ds.EnhancedPaletteColorLookupTableSequence = []
        self.weight(ds, 1, "CONSTANT", 1)
        self.weight(ds, 2, "CONSTANT", 0)
        return ds

    def weight(self, ds, number, function, constant=None):
        item = Dataset()
        setattr(item, "BlendingLUT{}TransferFunction".format(number), function)
        if constant is not None:
            item.BlendingWeightConstant = constant
        setattr(ds, "BlendingLUT{}Sequence".format(number), [item])
        return item

    def lut(self, ds, item, color, entries, depth=8):
        setattr(item, color + "PaletteColorLookupTableDescriptor",
                [len(entries) if len(entries) != 65536 else 0, 0, depth])
        setattr(item, color + "PaletteColorLookupTableData",
                struct.pack(("<" if ds.is_little_endian else ">") +
                            str(len(entries)) + "H", *entries))

    def palette(self, ds, path, channels=None, alpha=None, alpha_function="NONE"):
        item = Dataset()
        item.DataPathID = path
        item.RGBLUTTransferFunction = "TABLE" if channels is not None else "EQUAL_RGB"
        item.AlphaLUTTransferFunction = "TABLE" if alpha is not None else alpha_function
        if channels is not None:
            for color, values in zip(("Red", "Green", "Blue"), channels):
                self.lut(ds, item, color, values)
        if alpha is not None:
            self.lut(ds, item, "Alpha", alpha)
        ds.EnhancedPaletteColorLookupTableSequence.append(item)
        return item

    def render(self, ds, **options):
        source = self.root / "enhanced.dcm"
        ds.save_as(source)
        result = convert(Job("dicom-preview", {"file": str(source), **options}, self.root / "output"))
        images = []
        for path in result.files:
            with Image.open(path) as image:
                images.append((image.mode, list(image.getdata()), image.info.get("icc_profile")))
        return images, result

    def test_primary_pvalues_uses_full_declared_range_and_presentation_lut(self):
        ds = self.specimen([(1, 1, "TISSUE_INTENSITY", [64, 128, 192])],
                           [("TISSUE_INTENSITY", "PRIMARY_PVALUES", None)])
        del ds.EnhancedPaletteColorLookupTableSequence
        del ds.BlendingLUT1Sequence
        del ds.BlendingLUT2Sequence
        del ds.ICCProfile
        self.assertEqual(self.render(ds)[0][0][:2], ("L", [64, 128, 192]))
        self.fixture.lut(ds, [255, 170, 85, 0])
        self.assertEqual(self.render(ds)[0][0][:2], ("L", [170, 85, 85]))

    def test_two_paths_pair_by_dimensions_even_when_interleaved(self):
        for endian in ("<", ">"):
            with self.subTest(endian=endian):
                ds = self.specimen([
                    (2, 1, "FLOW_VELOCITY", [0, 1]),
                    (1, 1, "TISSUE_INTENSITY", [0, 200]),
                    (2, 1, "TISSUE_INTENSITY", [100, 0]),
                    (1, 1, "FLOW_VELOCITY", [1, 0]),
                ], [("TISSUE_INTENSITY", "PRIMARY_SINGLE", None),
                    ("FLOW_VELOCITY", "SECONDARY_SINGLE", None)], endian=endian)
                self.palette(ds, "PRIMARY")
                self.palette(ds, "SECONDARY", [[255, 0], [0, 255], [0, 0]])
                self.weight(ds, 1, "CONSTANT", .5)
                self.weight(ds, 2, "ONE_MINUS")
                images, result = self.render(ds)
                self.assertEqual([image[:2] for image in images], [
                    ("RGB", [(178, 50, 50), (0, 128, 0)]),
                    ("RGB", [(0, 128, 0), (228, 100, 100)]),
                ])
                self.assertTrue(all(image[2] for image in images))
                self.assertIn("4 个数据帧", result.message)
                self.assertIn("2 张", result.message)

    def test_high_low_most_significant_bits_and_alpha_threshold(self):
        ds = self.specimen([
            (1, 1, "FLOW_VARIANCE", [0, 64, 128, 192]),
            (1, 1, "TISSUE_INTENSITY", [70, 80, 90, 100]),
            (1, 1, "FLOW_VELOCITY", [0, 64, 128, 192]),
        ], [("TISSUE_INTENSITY", "PRIMARY_SINGLE", None),
            ("FLOW_VELOCITY", "SECONDARY_HIGH", 2), ("FLOW_VARIANCE", "SECONDARY_LOW", 2)])
        self.palette(ds, "PRIMARY")
        self.palette(ds, "SECONDARY",
                     [[index * 17 for index in range(16)], [0] * 16, [0] * 16],
                     [255 if index < 8 else 0 for index in range(16)])
        self.weight(ds, 1, "ALPHA_2")
        self.weight(ds, 2, "ONE_MINUS")
        self.assertEqual(self.render(ds)[0][0][:2],
                         ("RGB", [(70, 70, 70), (80, 80, 80), (170, 0, 0), (255, 0, 0)]))

    def test_annex_qq_example_seven_uses_five_plus_three_bits_and_both_alphas(self):
        ds = self.specimen([
            (1, 1, "TISSUE_INTENSITY", [0, 255, 128, 192]),
            (1, 1, "FLOW_VELOCITY", [0, 8, 128, 248]),
            (1, 1, "FLOW_VARIANCE", [0, 0, 224, 224]),
        ], [("TISSUE_INTENSITY", "PRIMARY_SINGLE", 8),
            ("FLOW_VELOCITY", "SECONDARY_HIGH", 5), ("FLOW_VARIANCE", "SECONDARY_LOW", 3)])
        levels = list(range(256))
        self.palette(ds, "PRIMARY", [levels, [0] * 256, levels], levels)
        alpha = [0] * 256
        alpha[8], alpha[135], alpha[255] = 255, 128, 255
        self.palette(ds, "SECONDARY", [[0] * 256, levels, levels], alpha)
        self.weight(ds, 1, "ALPHA_1")
        self.weight(ds, 2, "ALPHA_2")
        self.assertEqual(self.render(ds)[0][0][1],
                         [(0, 0, 0), (255, 8, 255), (64, 68, 132), (145, 255, 255)])

    def test_sixteen_bit_palette_is_blended_before_display_quantization(self):
        ds = self.specimen([(1, 1, "TISSUE_INTENSITY", [64])],
                           [("TISSUE_INTENSITY", "PRIMARY_SINGLE", None)])
        item = self.palette(ds, "PRIMARY", [[0], [0], [0]])
        for color in ("Red", "Green", "Blue"):
            self.lut(ds, item, color, [16165], depth=16)
        self.weight(ds, 1, "CONSTANT", .5)
        self.assertEqual(self.render(ds)[0][0][1], [(31, 31, 31)])

    def test_alpha_identity_and_table_blending_keep_precision_and_clamp(self):
        ds = self.specimen([
            (1, 1, "TISSUE_INTENSITY", [255, 128]),
            (1, 1, "FLOW_VELOCITY", [255, 255]),
        ], [("TISSUE_INTENSITY", "PRIMARY_SINGLE", 8),
            ("FLOW_VELOCITY", "SECONDARY_SINGLE", 8)])
        self.palette(ds, "PRIMARY", alpha_function="IDENTITY")
        self.palette(ds, "SECONDARY", alpha_function="IDENTITY")
        self.weight(ds, 1, "ALPHA_1")
        self.weight(ds, 2, "ALPHA_2")
        self.assertEqual(self.render(ds)[0][0][1], [(255, 255, 255)] * 2)
        item = self.weight(ds, 1, "TABLE")
        item.BlendingLookupTableDescriptor = [0, 0, 16]
        weights = [0] * 65536
        weights[65535], weights[(128 << 8) + 255] = 32768, 65535
        item.BlendingLookupTableData = struct.pack("<65536H", *weights)
        self.weight(ds, 2, "CONSTANT", 0)
        self.assertEqual(self.render(ds)[0][0][1], [(128, 128, 128)] * 2)

    def test_sixteen_bit_rgb_values_and_lossless_rle_match_native(self):
        ds = self.specimen([(1, 1, "TISSUE_INTENSITY", [0, 32768, 65535])],
                           [("TISSUE_INTENSITY", "PRIMARY_SINGLE", None)], depth=16)
        self.palette(ds, "PRIMARY")
        expected = ("RGB", [(0, 0, 0), (128, 128, 128), (255, 255, 255)])
        self.assertEqual(self.render(ds)[0][0][:2], expected)
        high, low = bytes([2, 0, 128, 255]), bytes([2, 0, 0, 255])
        header = struct.pack("<16I", 2, 64, 64 + len(high), *([0] * 13))
        ds.PixelData = encapsulate([header + high + low])
        ds["PixelData"].is_undefined_length = True
        ds.file_meta.TransferSyntaxUID = RLELossless
        self.assertEqual(self.render(ds)[0][0][:2], expected)

    def test_wide_and_tall_images_keep_pixels_across_processing_blocks(self):
        for width, height in ((65535, 2), (257, 257)):
            with self.subTest(size=(width, height)):
                pixels = [index % 256 for index in range(width * height)]
                ds = self.specimen([(1, 1, "TISSUE_INTENSITY", pixels)],
                                   [("TISSUE_INTENSITY", "PRIMARY_SINGLE", None)])
                ds.Rows, ds.Columns = height, width
                self.palette(ds, "PRIMARY")
                images, _ = self.render(ds)
                self.assertEqual(images[0][1], [(value, value, value) for value in pixels])

    def test_assignment_voi_and_secondary_only_use_declared_ranges(self):
        ds = self.specimen([(1, 1, "FLOW_VELOCITY", [64, 128, 192])],
                           [("FLOW_VELOCITY", "SECONDARY_SINGLE", None)])
        self.palette(ds, "SECONDARY")
        self.weight(ds, 1, "CONSTANT", 0)
        self.weight(ds, 2, "CONSTANT", 1)
        self.assertEqual(self.render(ds)[0][0][1], [(64, 64, 64), (128, 128, 128), (192, 192, 192)])
        item = ds.DataFrameAssignmentSequence[0]
        item.WindowWidth, item.WindowCenter, item.VOILUTFunction = 128, 128, "LINEAR_EXACT"
        self.assertEqual(self.render(ds)[0][0][1], [(0, 0, 0), (128, 128, 128), (255, 255, 255)])
        del item.WindowWidth
        del item.WindowCenter
        self.fixture.lut(item, [255, 128, 0], name="VOILUTSequence", first=64)
        self.assertEqual(self.render(ds)[0][0][1], [(255, 255, 255), (0, 0, 0), (0, 0, 0)])

    def test_jpeg_keeps_output_profile_and_scaling_applies_after_combination(self):
        ds = self.specimen([(1, 1, "TISSUE_INTENSITY", [0, 100, 200])],
                           [("TISSUE_INTENSITY", "PRIMARY_SINGLE", None)])
        self.palette(ds, "PRIMARY")
        images, result = self.render(ds, fmt="jpeg", scale="200", **{"scale-filter": "nearest"})
        self.assertEqual(len(images), 1)
        self.assertTrue(images[0][2])
        with Image.open(result.files[0]) as image:
            self.assertEqual(image.size, (6, 2))
            self.assertEqual(image.format, "JPEG")

    def test_dimension_missing_duplicate_and_conflicting_geometry_are_rejected(self):
        for error in ("missing", "duplicate", "position", "time", "orientation", "type_index"):
            with self.subTest(error=error):
                frames = [(1, 1, "TISSUE_INTENSITY", [10]), (1, 1, "FLOW_VELOCITY", [20])]
                if error == "duplicate":
                    frames.append(frames[1])
                ds = self.specimen(frames, [("TISSUE_INTENSITY", "PRIMARY_SINGLE", None),
                                           ("FLOW_VELOCITY", "SECONDARY_SINGLE", None)])
                self.palette(ds, "PRIMARY")
                self.palette(ds, "SECONDARY")
                if error == "missing":
                    ds.PerFrameFunctionalGroupsSequence[1].FrameContentSequence[0].DimensionIndexValues = [1, 2, 2]
                    ds.PerFrameFunctionalGroupsSequence[1].PlanePositionVolumeSequence[0].ImagePositionVolume = [0, 0, 2]
                elif error == "position":
                    ds.PerFrameFunctionalGroupsSequence[1].PlanePositionVolumeSequence[0].ImagePositionVolume = [0, 0, 2]
                elif error == "time":
                    ds.PerFrameFunctionalGroupsSequence[1].TemporalPositionSequence[0].TemporalPositionTimeOffset = 999
                elif error == "orientation":
                    del ds.SharedFunctionalGroupsSequence[0].PlaneOrientationVolumeSequence
                elif error == "type_index":
                    ds.PerFrameFunctionalGroupsSequence[1].FrameContentSequence[0].DimensionIndexValues = [1, 1, 1]
                with self.assertRaisesRegex(ValueError, "缺|重复|不一致|冲突|维度"):
                    self.render(ds)

    def test_invalid_pipeline_and_unsupported_profiles_do_not_fall_back_to_gray(self):
        for error, pattern in (
            ("icc", "ICC"), ("weight", "权重"), ("alpha", "Alpha"),
            ("bits", "位"), ("rescale", "模态"), ("lossy", "有损"),
            ("table_first", "首个"), ("original", "原版"),
            ("alpha_depth", "Alpha"), ("alpha_length", "长度"), ("rgb_depth", "位"),
        ):
            with self.subTest(error=error):
                ds = self.specimen([(1, 1, "TISSUE_INTENSITY", [10, 20])],
                                   [("TISSUE_INTENSITY", "PRIMARY_SINGLE", None)])
                palette = self.palette(ds, "PRIMARY")
                options = {}
                if error == "icc":
                    ds.ICCProfile = b"invalid"
                elif error == "weight":
                    self.weight(ds, 1, "CONSTANT", 1.5)
                elif error == "alpha":
                    self.weight(ds, 1, "ALPHA_1")
                elif error == "bits":
                    ds.DataFrameAssignmentSequence[0].BitsMappedToColorLookupTable = 9
                elif error == "rescale":
                    ds.RescaleSlope = 2
                elif error == "lossy":
                    ds.LossyImageCompression = "01"
                elif error == "table_first":
                    palette.RGBLUTTransferFunction = "TABLE"
                    for color in ("Red", "Green", "Blue"):
                        self.lut(ds, palette, color, [0, 255])
                    palette.RedPaletteColorLookupTableDescriptor = [2, 1, 8]
                elif error in ("alpha_depth", "alpha_length", "rgb_depth"):
                    palette.RGBLUTTransferFunction = "TABLE"
                    palette.AlphaLUTTransferFunction = "TABLE"
                    for color in ("Red", "Green", "Blue"):
                        self.lut(ds, palette, color, [0, 255], depth=12 if error == "rgb_depth" else 8)
                    self.lut(ds, palette, "Alpha", [0] if error == "alpha_length" else [0, 255],
                             depth=16 if error == "alpha_depth" else 8)
                else:
                    options["display-profile"] = "original-gray"
                with self.assertRaisesRegex(ValueError, pattern):
                    self.render(ds, **options)


if __name__ == "__main__":
    unittest.main()
