import hashlib
import random
import unittest

from PIL import Image, ImageDraw

from officertools.engine.pdf_extended import estimate_angle
from officertools.engine.scan_preprocess import filter_sample, prepare_sample, resize_sample


class ScanPreprocessTests(unittest.TestCase):
    # Goldens execute the acquired original SHA ae2d2107...75ed0d.
    # Resize 0x552c7c, RGB/filter 0x55225c; logical row getter matches 0x5a4a5c.
    # The oracle substitutes allocation and bitmap access, not numerical code.
    def test_resize_matches_original_pixels_for_both_axes(self):
        rng = random.Random(20261206)
        source = Image.new("RGB", (17, 23))
        source.putdata([tuple(rng.randrange(256) for _ in range(3)) for _ in range(17*23)])
        for size, digest in (
                ((1, 1), "7b09d807a16c8e864f85982b1b25e9f04d20618d6ef22161682e4e24ebb0c2b2"),
                ((7, 9), "0ed63c6db211f1a079d59eb1d1655deb72c4dfbf41839eb3f8a93795c6cba6ad"),
                ((17, 23), "6bc065cf69ebd6d456dee9eb55b608454788816f002dbe604ddaadd2611c626e"),
                ((31, 41), "94dbcee2bc28cbedbc432698f97f87108906c4b3f6cdf6a8875b36aef2dc1afd"),
                ((31, 9), "41ed1eac9c08c3c1231481f953e08432e5d2a7ef4bec97f23af7724fbc7d1108"),
                ((7, 41), "15f4fd5931deec7606899feaf609b058805fd3195471422f5c64af92bc306491")):
            with self.subTest(size=size):
                self.assertEqual(hashlib.sha256(resize_sample(source, size).tobytes()).hexdigest(), digest)

    def test_rgb_filter_matches_original_rounding_and_negative_edges(self):
        expected = (
            "bbe14adefc72d143d5385cfbc400a324672aa3a2dcfb5a6189529ba56bbfe383",
            "fb03733ce89a9a4790badca84be20ee4d816ec62140eec612b4dd099e14a40fe",
            "5081a7c5bdea7f29c3a199448451ab61d2b74fbf41d36a37e181f777c2b919cb",
            "2a03305a6a91d4fa96fe2d9853e6f6be3891a05d1962e8ab6096cd934eeb0930",
            "2a354f797aa65e33cecf782939238122c551a1080b625762ff50e2967681142d",
            "e2e833c48994c6a00a7273ad987de7d1190a6842c028f2a9ea2bd969d92d31ef",
            "102c50e2ee51d3fa5b1e525b35ea848fdd93a406024a43793166b95653040029")
        rng = random.Random(20261205)
        for number, digest in enumerate(expected):
            image = Image.new("RGB", (rng.randrange(25, 61), rng.randrange(30, 71)), "white")
            draw = ImageDraw.Draw(image)
            for _ in range(number % 7+1):
                left, top = rng.randrange(image.width-7), rng.randrange(image.height-7)
                value = rng.choice((0, 32, 128, 244))
                draw.rectangle((left, top, left+6, top+5), fill=(value, value, value))
            if number == 6:
                draw.rectangle((2, 5, 12, 25), fill=(244, 20, 80))
            with self.subTest(case=number):
                result = filter_sample(image)
                self.assertEqual(hashlib.sha256(result.tobytes()).hexdigest(), digest)
                self.assertTrue(all(result.getpixel((0, y)) == 255 for y in range(image.height)))
                self.assertTrue(all(result.getpixel((x, image.height-1)) == 255 for x in range(image.width)))

    def test_blank_input_and_cancellation_are_bounded(self):
        self.assertEqual(prepare_sample(Image.new("RGB", (1000, 1300), "white")).size, (1, 1))
        calls = 0

        def cancel():
            nonlocal calls
            calls += 1
            if calls == 5:
                raise InterruptedError("cancelled")

        with self.assertRaisesRegex(InterruptedError, "cancelled"):
            prepare_sample(Image.new("RGB", (1000, 1300), "black"), check=cancel)
        self.assertEqual(calls, 5)

    def test_estimator_matches_original_complete_preprocessing(self):
        image = Image.new("RGB", (420, 520), "white")
        draw = ImageDraw.Draw(image)
        for y in range(60, 470, 25):
            for x in range(40, 370, 24):
                draw.rectangle((x, y, x+15, y+4), fill="black")
        for angle, expected, digest in (
                (-5, 5.0, "5c6a2e5ce28ad3d094358ae07f493373eacec89fdbde5c81bcecfd58089011cc"),
                (5, -5.0, "4745de420c559412a4163c650ea328354065731b8f9acb1327873383a88bd5c6")):
            tilted = image.rotate(angle, fillcolor="white")
            with self.subTest(angle=angle):
                self.assertEqual(hashlib.sha256(prepare_sample(tilted).tobytes()).hexdigest(), digest)
                self.assertEqual(estimate_angle(tilted, 8, method="hough"), expected)


if __name__ == "__main__":
    unittest.main()
