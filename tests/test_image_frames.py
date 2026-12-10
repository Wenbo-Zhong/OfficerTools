import itertools
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageOps

from officertools.engine import ocr
from officertools.engine.common import Job
from officertools.engine.image_frames import displayed_frame
from officertools.engine.photo_match import signature


class ImageFrameTests(unittest.TestCase):
    def picture(self):
        image = Image.new("RGB", (80, 60), "white")
        draw = ImageDraw.Draw(image)
        draw.rectangle((3, 7, 27, 47), fill="navy")
        draw.ellipse((39, 13, 72, 52), fill="orange")
        return image

    def test_mixed_tiff_frames_have_the_same_signature_as_independent_files(self):
        picture = self.picture()
        modes = ("RGB", "RGBA", "L", "LA", "1", "P", "I;16")
        frames = {mode: picture.convert(mode) for mode in modes}
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for compression in ("raw", "tiff_lzw"):
                expected = {}
                for mode, frame in frames.items():
                    path = root/"independent.tif"
                    frame.save(path, compression=compression)
                    expected[mode] = signature(path).frames[0]
                for first, second in itertools.product(modes, repeat=2):
                    with self.subTest(compression=compression, first=first, second=second):
                        path = root/"mixed.tiff"
                        frames[first].save(path, save_all=True, append_images=[frames[second]],
                                           compression=compression)
                        self.assertEqual(signature(path).frames, (expected[first], expected[second]))

    def test_exif_display_orientation_is_applied_once_to_independent_frames(self):
        picture = self.picture()
        transforms = {1: None, 2: Image.Transpose.FLIP_LEFT_RIGHT, 3: Image.Transpose.ROTATE_180,
                      4: Image.Transpose.FLIP_TOP_BOTTOM, 5: Image.Transpose.TRANSPOSE,
                      6: Image.Transpose.ROTATE_270, 7: Image.Transpose.TRANSVERSE,
                      8: Image.Transpose.ROTATE_90}
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)/"oriented.png"
            for orientation, transform in transforms.items():
                with self.subTest(orientation=orientation):
                    exif = Image.Exif()
                    exif[274] = orientation
                    picture.save(path, exif=exif)
                    expected = picture if transform is None else picture.transpose(transform)
                    with Image.open(path) as source:
                        for _ in range(2):
                            frame = displayed_frame(source, 0)
                            self.assertEqual((frame.size, frame.tobytes()), (expected.size, expected.tobytes()))
                            if transform is None:
                                self.assertEqual(frame.getexif()[274], 1)
                            else:
                                self.assertNotIn(274, frame.getexif())
                        self.assertEqual(source.getexif()[274], orientation)

    def test_ocr_prepares_all_mixed_tiff_pages_on_white_without_changing_input(self):
        picture = self.picture()
        frames = [picture.convert(mode) for mode in ("RGB", "P", "RGBA", "1", "P", "I;16")]
        frames[2].putalpha(128)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source_path = root/"mixed.tiff"
            frames[0].save(source_path, save_all=True, append_images=frames[1:], compression="tiff_lzw")
            original = source_path.read_bytes()
            expected = []
            for frame in frames:
                independent = root/"independent.tiff"
                frame.save(independent, compression="tiff_lzw")
                with Image.open(independent) as source:
                    rgba = ImageOps.exif_transpose(source).convert("RGBA")
                    white = Image.new("RGBA", rgba.size, "white")
                    white.alpha_composite(rgba)
                    expected.append(white.convert("RGB").tobytes())

            def recognize(job, inputs, workspace, selected):
                self.assertEqual(selected, "tesseract")
                self.assertEqual(len(inputs), len(expected))
                for index, (path, title) in enumerate(inputs):
                    with Image.open(path) as image:
                        self.assertEqual(image.tobytes(), expected[index])
                    self.assertIn("第 {} 页".format(index+1), title)
                return "checked"

            job = Job("ocr-image", {"files": str(source_path)}, root/"out")
            with patch.object(ocr, "select_engine", return_value="tesseract"), \
                    patch.object(ocr, "recognize", side_effect=recognize):
                self.assertEqual(ocr.image(job), "checked")
            self.assertEqual(source_path.read_bytes(), original)
            self.assertFalse(list(job.outdir.iterdir()))
