from pathlib import Path
import tempfile
import unittest

from PIL import Image
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian

from officertools.engine.common import Job
from officertools.engine.dicom import convert


class DicomScalingTests(unittest.TestCase):
    def test_selected_scale_applies_to_every_frame_and_preserves_nearest_pixels(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            meta = FileMetaDataset()
            meta.TransferSyntaxUID = ExplicitVRLittleEndian
            path = root / "scaling.dcm"
            ds = FileDataset(str(path), {}, file_meta=meta, preamble=b"\0" * 128)
            ds.is_little_endian, ds.is_implicit_VR = True, False
            ds.Rows, ds.Columns, ds.NumberOfFrames = 2, 2, 2
            ds.BitsAllocated, ds.BitsStored, ds.HighBit = 8, 8, 7
            ds.PixelRepresentation, ds.SamplesPerPixel = 0, 1
            ds.PhotometricInterpretation = "MONOCHROME2"
            ds.WindowWidth, ds.WindowCenter = 256, 128
            ds.PixelData = bytes([0, 85, 170, 255, 255, 170, 85, 0])
            ds.save_as(path)
            options = {"file": str(path), "scale": "200", "scale-filter": "nearest"}
            result = convert(Job("dicom-preview", options, root / "output"))
            self.assertEqual(len(result.files), 2)
            for n, file in enumerate(result.files):
                with Image.open(file) as image:
                    self.assertEqual(image.size, (4, 4))
                    self.assertEqual(list(image.getdata()),
                                     [ds.PixelData[n * 4 + (y // 2) * 2 + x // 2]
                                      for y in range(4) for x in range(4)])
            self.assertIn("缩放 200%", result.message)
            self.assertIn("4×4", result.message)
            options["scale"] = "25"
            result = convert(Job("dicom-preview", options, root / "small"))
            with Image.open(result.files[0]) as image:
                self.assertEqual(image.size, (1, 1))
            for value in ("0", "-20", "inf", "nan", "1e308"):
                with self.subTest(scale=value):
                    options["scale"] = value
                    with self.assertRaisesRegex(ValueError, "缩放"):
                        convert(Job("dicom-preview", options, root / "invalid"))


if __name__ == "__main__":
    unittest.main()
