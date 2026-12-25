from pathlib import Path
import struct
import io
import tempfile
import unittest

from PIL import Image, ImageCms
import pydicom
from pydicom.dataset import Dataset, FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRBigEndian, ExplicitVRLittleEndian, SecondaryCaptureImageStorage, generate_uid

from officertools.engine.common import Job
from officertools.engine.dispatch import run


SAMPLES = Path(pydicom.__file__).parent / "data/test_files"


class DicomRenderingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def dataset(self, values, bits=16, stored=None, signed=False, endian="<", **fields):
        path = self.root / "fixture.dcm"
        meta = FileMetaDataset()
        meta.TransferSyntaxUID = ExplicitVRLittleEndian if endian == "<" else ExplicitVRBigEndian
        meta.MediaStorageSOPClassUID = SecondaryCaptureImageStorage
        meta.MediaStorageSOPInstanceUID = generate_uid()
        ds = FileDataset(str(path), {}, file_meta=meta, preamble=b"\0" * 128)
        ds.is_little_endian = endian == "<"
        ds.is_implicit_VR = False
        ds.Rows, ds.Columns = 1, len(values)
        ds.BitsAllocated, ds.BitsStored = bits, stored or bits
        ds.HighBit, ds.PixelRepresentation = ds.BitsStored - 1, int(signed)
        ds.SamplesPerPixel, ds.PhotometricInterpretation = 1, "MONOCHROME2"
        for name, value in fields.items():
            setattr(ds, name, value)
        if bits == 1:
            raw = bytearray((len(values) + 7) // 8)
            for index, value in enumerate(values):
                raw[index // 8] |= value << (index % 8)
            ds.PixelData = bytes(raw)
        else:
            code = {8: "B", 16: "H", 32: "I"}[bits]
            mask = (1 << bits) - 1
            ds.PixelData = struct.pack(endian + code * len(values), *(v & mask for v in values))
            if bits == 32 and endian == ">":
                # PS3.5 8.2: OW stores low word first; endian applies to each
                # 16-bit word, not to the whole 32-bit pixel cell.
                raw = ds.PixelData
                ds.PixelData = b"".join(raw[i + 2:i + 4] + raw[i:i + 2] for i in range(0, len(raw), 4))
        return ds

    def images(self, source, **options):
        if isinstance(source, Dataset):
            path = self.root / "fixture.dcm"
            source.save_as(path)
        else:
            path = source
        result = run(Job("dicom-preview", {"file": str(path), **options}, self.root / "output"))
        images = []
        for path in result.files:
            with Image.open(path) as image:
                images.append(image.copy())
        return images

    def test_native_ybr422_reference_is_decoded_as_color(self):
        image = self.images(SAMPLES / "SC_ybr_full_422_uncompressed.dcm")[0]
        self.assertEqual(image.mode, "RGB")
        self.assertEqual(image.size, (100, 100))
        for position, expected in (((0, 0), (254, 0, 0)), ((0, 45), (0, 0, 254)),
                                   ((0, 95), (255, 255, 255))):
            self.assertTrue(all(abs(a - b) <= 2 for a, b in zip(image.getpixel(position), expected)))

    def test_standard_rgb_respects_icc_without_treating_invalid_profile_as_srgb(self):
        pixels = (24, 128, 217, 206, 41, 82)
        profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        ds = self.dataset(pixels, bits=8, Columns=2, SamplesPerPixel=3, PlanarConfiguration=0,
                          PhotometricInterpretation="RGB", ICCProfile=profile)
        result = self.images(ds)[0]
        self.assertEqual(result.tobytes(), bytes(pixels))
        self.assertTrue(result.info.get("icc_profile"))
        ds.ICCProfile = b"invalid RGB profile"
        with self.assertRaisesRegex(ValueError, "ICC"):
            self.images(ds)

    def test_ybr_matrix_uses_stored_precision_and_nearest_rounding(self):
        ds = self.dataset([100, 128, 128, 76, 85, 255, 29, 255, 107], bits=8,
                          Columns=3, SamplesPerPixel=3, PlanarConfiguration=0,
                          PhotometricInterpretation="YBR_FULL")
        self.assertEqual(list(self.images(ds)[0].getdata()), [(100, 100, 100), (254, 0, 0), (0, 0, 254)])
        ds = self.dataset([32768, 32768, 32768, 65535, 32768, 32768], bits=16,
                          Columns=2, SamplesPerPixel=3, PlanarConfiguration=0,
                          PhotometricInterpretation="YBR_FULL")
        self.assertEqual(list(self.images(ds)[0].getdata()), [(128, 128, 128), (255, 255, 255)])

    def test_big_endian_byte_pixels_match_little_endian_reference(self):
        little = self.images(SAMPLES / "SC_rgb_small_odd.dcm")[0]
        big = self.images(SAMPLES / "SC_rgb_small_odd_big_endian.dcm")[0]
        self.assertEqual(big.tobytes(), little.tobytes())

    def test_big_endian_32bit_ow_uses_low_word_first_without_swapping_samples(self):
        ds = self.dataset([0, 65535, 4294901760], bits=32, endian=">")
        # Independently authored OW words: 0000/0000, FFFF/0000, 0000/FFFF.
        self.assertEqual(ds.PixelData, bytes.fromhex("00000000ffff00000000ffff"))
        self.assertEqual(list(self.images(ds)[0].getdata()), [0, 0, 255])
        self.assertEqual(list(self.images(ds, **{"big-endian-32": "integer"})[0].getdata()), [0, 255, 0])
        ds.SamplesPerPixel, ds.PhotometricInterpretation, ds.PlanarConfiguration = 3, "RGB", 0
        ds.Columns = 1
        self.assertEqual(self.images(ds)[0].getpixel((0, 0)), (0, 0, 255))

    def test_high_depth_rgb_rle_preserves_colors_in_every_frame(self):
        reference = self.images(SAMPLES / "SC_rgb_rle_2frame.dcm")
        for bits in (16, 32):
            with self.subTest(bits=bits):
                frames = self.images(SAMPLES / f"SC_rgb_rle_{bits}bit_2frame.dcm")
                self.assertEqual(len(frames), 2)
                for expected, actual in zip(reference, frames):
                    self.assertEqual(actual.tobytes(), expected.tobytes())

    def test_one_bit_frames_are_not_padded_to_byte_boundaries(self):
        values = [0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 1, 1, 0, 0, 0, 1, 1, 0]
        ds = self.dataset(values, bits=1, Rows=3, Columns=3, NumberOfFrames=2)
        images = self.images(ds)
        self.assertEqual(len(images), 2)
        for index, image in enumerate(images):
            self.assertEqual(list(image.getdata()), [v * 255 for v in values[index * 9:(index + 1) * 9]])
        self.assertEqual(list(self.images(self.dataset([1, 1], bits=1))[0].getdata()), [255, 255])

    def test_32_bit_dose_endian_and_rle_match_in_every_frame(self):
        expected = self.images(SAMPLES / "rtdose.dcm")
        self.assertEqual(len(expected), 15)
        for name in ("rtdose_expb.dcm", "rtdose_rle.dcm"):
            with self.subTest(name=name):
                # The public pydicom fixture uses whole uint32 big endian,
                # unlike the OW word sequence specified by PS3.5 8.2.
                options = {"big-endian-32": "integer"} if name == "rtdose_expb.dcm" else {}
                actual = self.images(SAMPLES / name, **options)
                self.assertEqual(len(actual), len(expected))
                self.assertEqual([frame.tobytes() for frame in actual],
                                 [frame.tobytes() for frame in expected])

    def test_stored_signed_pixels_use_high_bit_and_ignore_unused_bits(self):
        values = [((value & 4095) << 4) | 7 for value in (-2048, -1, 0, 2047)]
        for endian in ("<", ">"):
            with self.subTest(endian=endian):
                ds = self.dataset(values, stored=12, signed=True, endian=endian,
                                  HighBit=15, WindowWidth=4096, WindowCenter=0)
                self.assertEqual(list(self.images(ds)[0].getdata()), [0, 127, 128, 255])

    def test_window_width_one_is_a_threshold(self):
        ds = self.dataset([0, 1, 2, 3], WindowWidth=1, WindowCenter=2)
        self.assertEqual(list(self.images(ds)[0].getdata()), [0, 0, 255, 255])

    def test_linear_exact_and_sigmoid_voi_functions(self):
        for function, expected in (
            ("LINEAR_EXACT", [0, 0, 128, 255, 255]),
            ("SIGMOID", [5, 30, 128, 225, 250]),
        ):
            with self.subTest(function=function):
                ds = self.dataset([0, 50, 100, 150, 200], WindowWidth=100,
                                  WindowCenter=100, VOILUTFunction=function)
                self.assertEqual(list(self.images(ds)[0].getdata()), expected)

    def test_palette_color_uses_lookup_tables_and_clamps_indices(self):
        for endian in ("<", ">"):
            with self.subTest(endian=endian):
                ds = self.dataset([-1, 0, 1, 2, 3, 4], signed=True, endian=endian,
                                  PhotometricInterpretation="PALETTE COLOR")
                for channel, values in (
                    ("Red", [65535, 0, 0, 65535]), ("Green", [0, 65535, 0, 65535]),
                    ("Blue", [0, 0, 65535, 65535]),
                ):
                    setattr(ds, channel + "PaletteColorLookupTableDescriptor", [4, 0, 16])
                    setattr(ds, channel + "PaletteColorLookupTableData",
                            struct.pack(endian + "4H", *values))
                image = self.images(ds)[0]
                self.assertEqual(image.mode, "RGB")
                self.assertEqual(list(image.getdata()), [
                    (255, 0, 0), (255, 0, 0), (0, 255, 0), (0, 0, 255),
                    (255, 255, 255), (255, 255, 255),
                ])

    def test_palette_rejects_conflicting_channel_index_origins(self):
        ds = self.dataset([0, 1, 2], PhotometricInterpretation="PALETTE COLOR")
        for name, first in (("Red", 0), ("Green", 0), ("Blue", 1)):
            setattr(ds, name + "PaletteColorLookupTableDescriptor", [3, first, 16])
            setattr(ds, name + "PaletteColorLookupTableData", struct.pack("<3H", 0, 100, 65535))
        with self.assertRaisesRegex(ValueError, "首个映射值"):
            self.images(ds)

    def test_modality_lut_precedes_voi_lut(self):
        ds = self.dataset([0, 1, 2, 3])
        modality = Dataset()
        modality.LUTDescriptor = [4, 0, 16]
        modality.LUTData = struct.pack("<4H", 1, 3, 2, 0)
        ds.ModalityLUTSequence = [modality]
        voi = Dataset()
        voi.LUTDescriptor = [4, 0, 8]
        voi.LUTData = bytes([0, 30, 100, 255])
        ds.VOILUTSequence = [voi]
        self.assertEqual(list(self.images(ds)[0].getdata()), [30, 255, 100, 0])

    def test_segmented_palette_reads_unsigned_entry_count_with_signed_start(self):
        count = 32768
        ds = self.dataset([-2, -1, 0, 255, 32766, 32767], signed=True,
                          PhotometricInterpretation="PALETTE COLOR")
        for name in ("Red", "Green", "Blue"):
            identifier = name + "PaletteColorLookupTableDescriptor"
            ds.add_new(pydicom.datadict.tag_for_keyword(identifier), "SS", [-32768, -1, 16])
            setattr(ds, "Segmented" + name + "PaletteColorLookupTableData",
                    struct.pack("<5H", 0, 1, 0, 1, count-1) + struct.pack("<H", 65535))
        image = self.images(ds)[0]
        self.assertEqual(list(image.getdata()), [(x, x, x) for x in (0, 0, 0, 2, 255, 255)])

    def test_zero_file_window_width_is_reported(self):
        ds = self.dataset([0, 1, 2, 3], WindowWidth=0, WindowCenter=2)
        with self.assertRaisesRegex(ValueError, "窗宽"):
            self.images(ds)

    def test_jpeg_subsampling_overrides_legacy_rgb_label(self):
        image = self.images(SAMPLES / "SC_rgb_jpeg_lossy_gdcm.dcm")[0]
        self.assertEqual(image.getpixel((0, 0)), (254, 0, 0))

    def test_window_and_lut_presets_can_be_selected_from_options(self):
        ds = self.dataset([0, 1, 2, 3], WindowWidth=[1, 4], WindowCenter=[2, 1.5])
        first, second = Dataset(), Dataset()
        first.LUTDescriptor = second.LUTDescriptor = [4, 0, 8]
        first.LUTData, second.LUTData = bytes([0, 30, 100, 255]), bytes([255, 100, 30, 0])
        ds.VOILUTSequence = [first, second]
        self.assertEqual(list(self.images(ds)[0].getdata()), [0, 30, 100, 255])
        self.assertEqual(list(self.images(ds, **{"voi-preset": "2"})[0].getdata()), [255, 100, 30, 0])
        self.assertEqual(list(self.images(ds, **{"voi-mode": "window"})[0].getdata()), [0, 0, 255, 255])
        self.assertEqual(list(self.images(ds, **{"voi-mode": "range"})[0].getdata()), [0, 85, 170, 255])
        self.assertEqual(list(self.images(ds, **{"window-width": "1", "window-center": "2"})[0].getdata()),
                         [0, 0, 255, 255])
        with self.assertRaisesRegex(ValueError, "预设"):
            self.images(ds, **{"voi-preset": "3"})

    def test_enhanced_frames_use_per_frame_modality_and_voi(self):
        ds = self.dataset([0, 1, 2, 3, 0, 1, 2, 3], Columns=4, NumberOfFrames=2,
                          RescaleSlope=999, RescaleIntercept=999)
        groups = []
        for slope in (1, -1):
            group, modality, voi = Dataset(), Dataset(), Dataset()
            modality.RescaleSlope, modality.RescaleIntercept = slope, 0 if slope == 1 else 3
            voi.WindowWidth, voi.WindowCenter = 4, 2
            group.PixelValueTransformationSequence, group.FrameVOILUTSequence = [modality], [voi]
            groups.append(group)
        ds.PerFrameFunctionalGroupsSequence = groups
        self.assertEqual([list(frame.getdata()) for frame in self.images(ds)],
                         [[0, 85, 170, 255], [255, 170, 85, 0]])

    def test_auto_range_excludes_padding_and_inverse_is_applied_once(self):
        ds = self.dataset([0, 100, 150, 200], PixelPaddingValue=0)
        self.assertEqual(list(self.images(ds)[0].getdata()), [0, 0, 128, 255])
        ds.PhotometricInterpretation, ds.PresentationLUTShape = "MONOCHROME1", "INVERSE"
        self.assertEqual(list(self.images(ds)[0].getdata()), [255, 255, 127, 0])

    def test_segmented_palette_uses_byte_offsets_and_zero_linear_start(self):
        from officertools.engine.dicom_palette import expand_segments
        # Red: [0, 85, 170, 255], then repeat the first two segments.
        for endian in ("<", ">"):
            for depth in (8, 16):
                with self.subTest(endian=endian, depth=depth):
                    maximum = (1 << depth) - 1
                    code = "B" if depth == 8 else "H"
                    direct = struct.pack(endian + "6" + code, 0, 1, 0, 1, 3, maximum)
                    indirect = struct.pack(endian + "2" + code, 2, 2) + struct.pack(endian + "HH", 0, 0)
                    raw = direct + indirect
                    self.assertEqual(expand_segments(raw, depth, endian == "<", 8),
                                     [0, maximum // 3, 2 * maximum // 3, maximum] * 2)
                    prefix = struct.pack(endian + "3" + code, 0, 1, 7)
                    offset = struct.pack(endian + "HH", len(prefix), 0)
                    self.assertEqual(expand_segments(prefix + direct + indirect[:-4] + offset,
                                                     depth, endian == "<", 9),
                                     [7] + [0, maximum // 3, 2 * maximum // 3, maximum] * 2)
                    ds = self.dataset(list(range(8)), endian=endian, PhotometricInterpretation="PALETTE COLOR")
                    for channel in ("Red", "Green", "Blue"):
                        setattr(ds, channel + "PaletteColorLookupTableDescriptor", [8, 0, depth])
                        setattr(ds, "Segmented" + channel + "PaletteColorLookupTableData", raw)
                    self.assertEqual(list(self.images(ds)[0].getdata()),
                                     [(v, v, v) for v in [0, 85, 170, 255] * 2])
        with self.assertRaisesRegex(ValueError, "间接段"):
            expand_segments(struct.pack("<11H", 0, 1, 0, 2, 1, 14, 0, 2, 1, 0, 0), 16, True, 2)

    def test_raw_dataset_without_file_header_uses_detected_encoding(self):
        for endian in ("<", ">"):
            with self.subTest(endian=endian):
                ds = self.dataset([0, 1, 2, 3], endian=endian, WindowWidth=4, WindowCenter=2)
                ds.preamble, ds.file_meta = None, FileMetaDataset()
                self.assertEqual(list(self.images(ds)[0].getdata()), [0, 85, 170, 255])

    def test_jpeg2000_reversible_color_transform_retains_rgb(self):
        from pydicom.encaps import encapsulate
        from pydicom.uid import JPEG2000Lossless
        image = Image.new("RGB", (4, 2))
        pixels = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (40, 80, 160)] * 2
        image.putdata(pixels)
        encoded = io.BytesIO()
        image.save(encoded, "JPEG2000", no_jp2=True, mct=1)
        ds = self.dataset([0] * 24, bits=8, Rows=2, Columns=4, SamplesPerPixel=3,
                          PlanarConfiguration=0, PhotometricInterpretation="YBR_RCT")
        ds.file_meta.TransferSyntaxUID = JPEG2000Lossless
        ds.PixelData = encapsulate([encoded.getvalue()])
        ds["PixelData"].is_undefined_length = True
        self.assertEqual(list(self.images(ds)[0].getdata()), pixels)


if __name__ == "__main__":
    unittest.main()
