"""Synthetic high-depth JPEG 2000, checked before and after 8-bit display."""
from pathlib import Path
import random
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.encaps import encapsulate
from pydicom.uid import JPEG2000, JPEG2000Lossless, SecondaryCaptureImageStorage, generate_uid

from officertools.engine.common import Job, find_tool
from officertools.engine.dicom import convert
from officertools.engine.dicom_decode import decode_image, decoded_frames


def dataset(root, bits, syntax=JPEG2000Lossless):
    meta = FileMetaDataset()
    meta.TransferSyntaxUID = syntax
    meta.MediaStorageSOPClassUID = SecondaryCaptureImageStorage
    meta.MediaStorageSOPInstanceUID = generate_uid()
    ds = FileDataset(str(root/"rgb.dcm"), {}, file_meta=meta, preamble=bytes(128))
    ds.is_little_endian, ds.is_implicit_VR = True, False
    ds.Rows, ds.Columns = 48, 64
    ds.BitsAllocated, ds.BitsStored, ds.HighBit = 16, bits, bits-1
    ds.SamplesPerPixel, ds.PixelRepresentation = 3, 0
    ds.PlanarConfiguration, ds.PhotometricInterpretation = 0, "RGB"
    return ds


def sample(bits, seed):
    rnd = random.Random(seed)
    bound = (1 << bits) - 1
    values = [0, 1, 2, bound, bound-1, bound-2, 123, 3, 230]
    values.extend(rnd.randrange(bound+1) for _ in range(64*48*3-len(values)))
    return values


def encode(bits, values):
    # FFmpeg's native encoder takes high-depth GBR planes for sub-16-bit input.
    fmt = "rgb48le" if bits == 16 else f"gbrp{bits}le"
    raw = values if bits == 16 else values[1::3]+values[2::3]+values[0::3]
    result = subprocess.run([find_tool(["ffmpeg"]), "-v", "error", "-f", "rawvideo",
                             "-pixel_format", fmt, "-video_size", "64x48", "-i", "pipe:0",
                             "-c:v", "jpeg2000", "-pred", "dwt53", "-format", "j2k",
                             "-f", "image2pipe", "pipe:1"],
                            input=struct.pack(f"<{len(raw)}H", *raw), stdout=subprocess.PIPE,
                            check=True, timeout=20)
    return result.stdout


class HighDepthRgbTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    @unittest.skipUnless(find_tool(["ffmpeg"]), "Requires the FFmpeg runtime")
    def test_lossless_j2k_matches_source_samples_and_ordered_multifragment_pngs(self):
        for bits in (9, 10, 12, 14, 16):
            with self.subTest(bits=bits):
                ds = dataset(self.root, bits, JPEG2000 if bits == 14 else JPEG2000Lossless)
                frames = [sample(bits, seed) for seed in (83, 11)]
                ds.NumberOfFrames = len(frames)
                ds.PixelData = encapsulate([encode(bits, f) for f in frames], fragments_per_frame=2)
                ds["PixelData"].is_undefined_length = True
                path = self.root/f"高位彩色{bits}.dcm"
                ds.save_as(path)
                before = path.read_bytes()
                job = Job("dicom-preview", {"file": str(path)}, self.root/str(bits))
                packets = list(decoded_frames(ds, job))
                self.assertEqual(len(packets), 2)
                for values, (data, planar, color) in zip(frames, packets):
                    self.assertEqual((planar, color), (0, "RGB"))
                    self.assertEqual(data, struct.pack(f"<{len(values)}H", *values))
                outputs = convert(job).files
                self.assertEqual([f.name for f in outputs], [f"{path.stem}_{i:03d}.png" for i in (1, 2)])
                for values, dest in zip(frames, outputs):
                    with Image.open(dest) as image:
                        self.assertEqual((image.size, image.mode), ((64, 48), "RGB"))
                        self.assertEqual(image.tobytes(), bytes(round(v*255/((1 << bits)-1)) for v in values))
                with self.assertRaisesRegex(ValueError, "原版彩色"):
                    convert(Job("dicom-preview", {"file": str(path), "display-profile": "original-color"},
                                self.root/f"original-{bits}"))
                self.assertEqual(before, path.read_bytes())

    @unittest.skipUnless(find_tool(["ffmpeg"]), "Requires the FFmpeg runtime")
    def test_independent_openjpeg_rct_13_bit_fixture(self):
        # Six synthetic RGB triples, encoded from planar little-endian .rawl
        # by OpenJPEG 2.5.4 with -F 3,2,3,13,u@1x1:1x1:1x1 -mct 1 -n 1.
        values = [0, 1, 2, 8191, 8190, 8189, 123, 3, 230, 4027, 6920, 4088, 0, 8191, 0, 1234, 5678, 2345]
        encoded = bytes.fromhex(
            "ff4fff51002f00000000000300000002000000000000000000000003000000020000000000000000"
            "00030c01010c01010c0101ff52000c00000001010004040001ff5c00044068ff6400250001437265"
            "61746564206279204f70656e4a5045472076657273696f6e20322e352e34ff90000a00000000003500"
            "01ff93cff01405d5558b088c5cc4a594dff80048108c2baad6bc42e39cdff800481056768d58424a203cffd9")
        ds = dataset(self.root, 13)
        ds.Rows, ds.Columns, ds.PhotometricInterpretation = 2, 3, "YBR_RCT"
        ds.PixelData = encapsulate([encoded])
        ds["PixelData"].is_undefined_length = True
        path = self.root/"rct.dcm"
        ds.save_as(path)
        job = Job("dicom-preview", {"file": str(path)}, self.root/"output")
        self.assertEqual(list(decoded_frames(ds, job)), [(struct.pack("<18H", *values), 0, "RGB")])
        with Image.open(convert(job).files[0]) as image:
            self.assertEqual(image.tobytes(), bytes(round(v*255/8191) for v in values))

    def test_inconsistent_components_dimensions_or_incomplete_frame_stop_before_decoder(self):
        ds = dataset(self.root, 12)
        job = Job("dicom-preview", {}, self.root)
        # SOC, SIZ, COD and EOC. No compressed pixels needed for validation.
        header = (b"\xff\x4f\xff\x51"+struct.pack(">HH8IH", 47, 0, 64, 48, 0, 0, 64, 48, 0, 0, 3)
                  + bytes((11, 1, 1))*3 + bytes.fromhex("ff52000c00000001000304040001ffd9"))
        with patch("officertools.engine.dicom_decode.run_cmd") as decode:
            for position, value in ((11, 48), (15, 64), (41, 1), (42, 139), (45, 9), (50, 2),
                                    (52, 0x90), (54, 3), (59, 1), (64, 0)):
                with self.subTest(position=position), self.assertRaises(ValueError):
                    decode_image(header[:position]+bytes([value])+header[position+1:], ds, job)
            with self.assertRaisesRegex(ValueError, "结束标记"):
                decode_image(header[:-2], ds, job)
            with patch("officertools.engine.dicom_decode.find_tool", return_value=None):
                with self.assertRaisesRegex(RuntimeError, "FFmpeg"):
                    decode_image(header, ds, job)
            ds.PhotometricInterpretation = "YBR_RCT"
            with self.assertRaisesRegex(ValueError, "可逆变换"):
                decode_image(header, ds, job)
            ds.PlanarConfiguration = 1
            with self.assertRaisesRegex(ValueError, "PlanarConfiguration"):
                decode_image(header, ds, job)
            decode.assert_not_called()
