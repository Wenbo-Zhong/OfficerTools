from pathlib import Path
import struct
import tempfile
import unittest

from PIL import Image
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRBigEndian, ExplicitVRLittleEndian

from officertools.engine.common import Job
from officertools.engine.dicom import convert
from officertools.engine.dicom_overlay import origin_override, planes


class DicomOverlayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def dataset(self, frames=1, endian="<"):
        meta = FileMetaDataset()
        meta.TransferSyntaxUID = ExplicitVRLittleEndian if endian == "<" else ExplicitVRBigEndian
        ds = FileDataset(str(self.root / "overlay.dcm"), {}, file_meta=meta, preamble=b"\0" * 128)
        ds.is_little_endian, ds.is_implicit_VR = endian == "<", False
        ds.Rows, ds.Columns, ds.BitsAllocated, ds.BitsStored = 3, 3, 16, 16
        ds.HighBit, ds.PixelRepresentation = 15, 0
        ds.NumberOfFrames = frames
        ds.SamplesPerPixel, ds.PhotometricInterpretation = 1, "MONOCHROME2"
        ds.PixelData = struct.pack(endian + str(9 * frames) + "H", *([0] * 9 * frames))
        return ds

    def overlay(self, ds, bits, group=0x6000, origin=(1, 1), shape=(3, 3), count=None, start=1, vr="OW"):
        for tag, dtype, value in (
            (0x0010, "US", shape[0]), (0x0011, "US", shape[1]),
            (0x0040, "CS", "G"), (0x0050, "SS", list(origin)),
            (0x0100, "US", 1), (0x0102, "US", 0),
        ):
            ds.add_new((group, tag), dtype, value)
        if count is not None:
            ds.add_new((group, 0x0015), "IS", count)
            ds.add_new((group, 0x0051), "US", start)
        raw = bytearray(2 * ((len(bits) + 15) // 16))
        for index, bit in enumerate(bits):
            raw[index // 8] |= int(bit) << (index % 8)
        if not ds.is_little_endian and vr == "OW":
            raw[::2], raw[1::2] = raw[1::2], raw[::2]
        ds.add_new((group, 0x3000), vr, bytes(raw))

    def render(self, ds, enabled=True, color="#FFFF00", **options):
        path = self.root / "overlay.dcm"
        ds.save_as(path)
        result = convert(Job("dicom-preview", {"file": str(path), "show-overlays": str(int(enabled)),
                                              "overlay-color": color, **options}, self.root / "out"))
        images = []
        for file in result.files:
            with Image.open(file) as image:
                images.append(image.copy())
        return images, result

    def test_separate_overlay_is_opt_in_and_static_applies_to_all_frames(self):
        ds = self.dataset(frames=2)
        bits = [1, 0, 0, 0, 1, 0, 0, 0, 1]
        self.overlay(ds, bits)
        for image in self.render(ds, enabled=False)[0]:
            self.assertEqual(image.mode, "L")
            self.assertEqual(set(image.getdata()), {0})
        frames, result = self.render(ds)
        for image in frames:
            self.assertEqual(list(image.getdata()), [(255, 255, 0) if bit else (0, 0, 0) for bit in bits])
        self.assertIn("1 个独立覆盖层", result.message)

    def test_multiframe_overlay_uses_contiguous_bits_and_start_frame(self):
        ds = self.dataset(frames=4)
        bits = [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0]
        self.overlay(ds, bits, count=2, start=2)
        images, _ = self.render(ds)
        self.assertEqual(images[0].mode, "L")
        self.assertEqual(images[3].mode, "L")
        for index in (1, 2):
            expected = bits[(index - 1) * 9:index * 9]
            self.assertEqual(list(images[index].getdata()),
                             [(255, 255, 0) if bit else (0, 0, 0) for bit in expected])

    def test_signed_row_column_origin_clips_without_wrapping(self):
        ds = self.dataset()
        self.overlay(ds, [1] * 9, origin=(0, 0))
        image = self.render(ds, color="#FF0000")[0][0]
        self.assertEqual(list(image.getdata()), [
            (255, 0, 0), (255, 0, 0), (0, 0, 0),
            (255, 0, 0), (255, 0, 0), (0, 0, 0),
            (0, 0, 0), (0, 0, 0), (0, 0, 0),
        ])
        ds[(0x6000, 0x0050)].value = [-10, 20]
        self.assertEqual(self.render(ds)[0][0].mode, "L")

    def test_big_endian_words_and_byte_overlays_match(self):
        bits = [1, 0, 1, 0, 1, 0, 1, 0, 1]
        for endian in ("<", ">"):
            for vr in ("OW", "OB"):
                with self.subTest(endian=endian, vr=vr):
                    ds = self.dataset(endian=endian)
                    self.overlay(ds, bits, vr=vr)
                    self.assertEqual(list(self.render(ds)[0][0].getdata()),
                                     [(255, 255, 0) if bit else (0, 0, 0) for bit in bits])

    def test_multiple_overlay_groups_and_single_frame_selection(self):
        ds = self.dataset(frames=2)
        self.overlay(ds, [1], shape=(1, 1), count=1, start=2)
        self.overlay(ds, [1], group=0x601E, shape=(1, 1), origin=(3, 2))
        images, result = self.render(ds)
        self.assertEqual(images[0].getpixel((0, 0)), (0, 0, 0))
        self.assertEqual(images[1].getpixel((0, 0)), (255, 255, 0))
        self.assertEqual(images[0].getpixel((1, 2)), (255, 255, 0))
        self.assertIn("2 个独立覆盖层", result.message)

    def test_invalid_overlays_fail_only_when_enabled(self):
        for tag, value, message in (
            (0x0100, 16, "1 位"),
            (0x3000, b"", "数据不完整"),
            (0x0010, 0, "尺寸"),
            (0x0040, "BAD", "类型"),
        ):
            with self.subTest(tag=tag):
                ds = self.dataset()
                self.overlay(ds, [1] * 9)
                ds[(0x6000, tag)].value = value
                self.assertEqual(self.render(ds, enabled=False)[0][0].mode, "L")
                with self.assertRaisesRegex(ValueError, message):
                    self.render(ds)
        ds = self.dataset()
        self.overlay(ds, [1] * 9, count=1, start=2)
        with self.assertRaisesRegex(ValueError, "帧范围"):
            self.render(ds)
        ds = self.dataset()
        self.overlay(ds, [1] * 9)
        del ds[(0x6000, 0x3000)]
        with self.assertRaisesRegex(ValueError, "嵌入像素位"):
            self.render(ds)
        with self.assertRaisesRegex(ValueError, "颜色"):
            self.render(self.dataset(), color="not-a-color")

    def embedded(self, frames=1, bits=16, position=15, high=None, endian="<", vr="OW", signed=False):
        ds = self.dataset(frames=frames, endian=endian)
        ds.BitsAllocated, ds.BitsStored = bits, bits - 1
        ds.HighBit = bits - 2 if high is None else high
        ds.PixelRepresentation = int(signed)
        marks = [int(index % 4 == 0) for index in range(9 * frames)]
        shift = ds.HighBit + 1 - ds.BitsStored
        mask = (1 << ds.BitsStored) - 1
        values = [((index & mask) << shift) | (mark << position) for index, mark in enumerate(marks)]
        raw = struct.pack(endian + {8: "B", 16: "H", 32: "I"}[bits] * len(values), *values)
        if bits == 32 and endian == ">":
            raw = b"".join(raw[i + 2:i + 4] + raw[i:i + 2] for i in range(0, len(raw), 4))
        if bits == 8 and endian == ">" and vr == "OW":
            if len(raw) % 2:
                raw += b"\0"
            raw = b"".join(raw[index:index + 2][::-1] for index in range(0, len(raw), 2))
        ds.PixelData = raw
        ds["PixelData"].VR = vr
        self.overlay(ds, marks, count=frames if frames > 1 else None)
        del ds[(0x6000, 0x3000)]
        ds[(0x6000, 0x0100)].value = bits
        ds[(0x6000, 0x0102)].value = position
        return ds, marks

    def test_embedded_high_and_low_bits_endian_frames_and_signed_pixels(self):
        from officertools.engine.dicom_pixels import native_frames, stored_values

        for bits in (8, 16, 32):
            for endian in ("<", ">"):
                for low in (False, True):
                    for vr in (("OB", "OW") if bits == 8 else ("OW",)):
                        with self.subTest(bits=bits, endian=endian, low=low, vr=vr):
                            ds, marks = self.embedded(frames=2, bits=bits, endian=endian, vr=vr,
                                                      position=0 if low else bits - 1,
                                                      high=bits - 1 if low else bits - 2, signed=True)
                            original = ds.PixelData
                            decoded = [stored_values(ds, frame[0]) for frame in native_frames(ds)]
                            self.assertEqual(decoded, [list(range(9)), list(range(9, 18))])
                            self.assertEqual(planes(ds)[0]["data"], original if bits != 8 or endian != ">" or vr != "OW"
                                             else b"".join(original[i:i + 2][::-1] for i in range(0, len(original), 2)))
                            self.assertEqual(ds.PixelData, original)
                            unmarked, _ = self.render(ds, enabled=False)
                            rendered, result = self.render(ds)
                            for index, image in enumerate(rendered):
                                expected = []
                                for pixel, mark in zip(unmarked[index].getdata(), marks[index * 9:(index + 1) * 9]):
                                    expected.append((255, 255, 0) if mark else (pixel, pixel, pixel))
                                self.assertEqual(list(image.getdata()), expected)
                            self.assertIn("1 个嵌入覆盖层", result.message)

    def test_embedded_origin_and_separate_plane_can_coexist(self):
        ds, marks = self.embedded()
        ds[(0x6000, 0x0050)].value = [0, 0]
        self.overlay(ds, [1], group=0x6002, shape=(1, 1), origin=(3, 3))
        image, result = self.render(ds)
        self.assertEqual(image[0].getpixel((0, 0)), (255, 255, 0))  # source pixel (1,1), index 4
        self.assertEqual(image[0].getpixel((2, 2)), (255, 255, 0))
        self.assertIn("1 个独立覆盖层、1 个嵌入覆盖层", result.message)
        overridden, result = self.render(ds, **{"overlay-origin": "1,1"})
        self.assertEqual(overridden[0].getpixel((0, 0)), (255, 255, 0))
        self.assertIn("手动指定原点", result.message)

    def test_embedded_invalid_pixel_bits_dimensions_and_frames_are_explicit(self):
        for tag, value, message in (
            (0x0100, 8, "位深"),
            (0x0102, 14, "有效像素位"),
            (0x0102, 16, "位位置"),
            (0x0010, 2, "不同尺寸"),
            (0x0015, "1", "覆盖帧数"),
        ):
            with self.subTest(tag=tag):
                ds, _ = self.embedded(frames=2)
                ds[(0x6000, tag)].value = value
                self.assertEqual(self.render(ds, enabled=False)[0][0].mode, "L")
                with self.assertRaisesRegex(ValueError, message):
                    self.render(ds)
        ds, _ = self.embedded(frames=2)
        del ds[(0x6000, 0x0015)]
        del ds[(0x6000, 0x0051)]
        with self.assertRaisesRegex(ValueError, "覆盖帧数"):
            self.render(ds)
        ds, _ = self.embedded()
        ds.PixelData = b"\0"
        with self.assertRaisesRegex(ValueError, "数据不完整"):
            self.render(ds)

    def test_embedded_compressed_and_floating_data_are_rejected_before_decoding(self):
        from pydicom.uid import JPEG2000Lossless

        ds, _ = self.embedded()
        ds.file_meta.TransferSyntaxUID = JPEG2000Lossless
        with self.assertRaisesRegex(ValueError, "原生未压缩"):
            planes(ds)
        ds, _ = self.embedded()
        del ds.PixelData
        ds.FloatPixelData = struct.pack("<9f", *range(9))
        with self.assertRaisesRegex(ValueError, "浮点"):
            planes(ds)

    def test_32bit_big_endian_container_compatibility_applies_to_pixels_and_overlay(self):
        ds, marks = self.embedded(frames=2, bits=32, position=31, endian=">")
        standard, _ = self.render(ds)
        raw = ds.PixelData
        ds.PixelData = b"".join(raw[i + 2:i + 4] + raw[i:i + 2] for i in range(0, len(raw), 4))
        legacy, result = self.render(ds, **{"big-endian-32": "integer"})
        self.assertEqual([frame.tobytes() for frame in legacy], [frame.tobytes() for frame in standard])
        self.assertIn("整型兼容排列", result.message)

    def test_manual_origin_is_explicit_bounded_and_only_used_when_enabled(self):
        self.assertIsNone(origin_override(" "))
        self.assertEqual(origin_override("-1，+3"), (-1, 3))
        self.assertEqual(origin_override("1\\1"), (1, 1))
        for value in ("1", "1,2,3", "1.0,1", "32768,1", "1,-32769"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "原点"):
                origin_override(value)
        ds, _ = self.embedded()
        ds[(0x6000, 0x0050)].value = [23601, 8241]
        images, result = self.render(ds)
        self.assertEqual(images[0].mode, "L")
        self.assertIn("没有可显示的交集", result.message)
        self.assertEqual(self.render(ds, enabled=False, **{"overlay-origin": "BAD"})[0][0].mode, "L")

    def test_acr_compatibility_is_explicit_reports_assumptions_and_preserves_source(self):
        ds, _ = self.embedded()
        ds.RecognitionCode = "ACR-NEMA 1.0"
        ds.ImageDimensions, ds.CompressionCode = 2, "NONE"
        del ds.SamplesPerPixel
        del ds.PhotometricInterpretation
        for key in ("RescaleSlope", "RescaleIntercept", "WindowWidth", "WindowCenter"):
            setattr(ds, key, None)
        with self.assertRaisesRegex(ValueError, "缺少像素参数"):
            self.render(ds)
        ds.save_as(self.root / "overlay.dcm")
        before = (self.root / "overlay.dcm").read_bytes()
        images, result = self.render(ds, **{"acr-nema": "1"})
        self.assertEqual((self.root / "overlay.dcm").read_bytes(), before)
        self.assertEqual(images[0].getpixel((0, 0)), (255, 255, 0))
        self.assertIn("文件缺少 SamplesPerPixel", result.message)
        self.assertIn("文件缺少 PhotometricInterpretation", result.message)
        self.assertIn("空值的显示参数", result.message)
        normal = self.dataset()
        with self.assertRaisesRegex(ValueError, "明确标识"):
            self.render(normal, **{"acr-nema": "1"})
        ds.CompressionCode = "PACK"
        with self.assertRaisesRegex(ValueError, "旧式压缩"):
            self.render(ds, **{"acr-nema": "1"})

    def test_acr_compatibility_does_not_repair_invalid_or_half_present_parameters(self):
        ds = self.dataset()
        ds.RecognitionCode = "ACR-NEMA 2.0"
        ds.PhotometricInterpretation = "RGB"
        with self.assertRaisesRegex(ValueError, "MONOCHROME"):
            self.render(ds, **{"acr-nema": "1"})
        ds.PhotometricInterpretation = "MONOCHROME2"
        ds.RescaleSlope = None
        ds.RescaleIntercept = "12"
        with self.assertRaisesRegex(ValueError, "RescaleSlope"):
            self.render(ds, **{"acr-nema": "1"})


if __name__ == "__main__":
    unittest.main()
