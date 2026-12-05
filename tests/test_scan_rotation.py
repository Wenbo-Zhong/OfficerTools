import hashlib
import random
import unittest

from PIL import Image

from officertools.engine.scan_rotation import rotate_scan


class ScanRotationTests(unittest.TestCase):
    def test_gray_all_selectors_match_original_separately_truncated_coordinates(self):
        rng = random.Random(20261212)
        source = Image.frombytes("L", (17, 23), rng.randbytes(17*23))
        goldens = (
            (5.3, (18, 24), "a53fcd875e6f66bee7788cc691957360b8d79994072de780261b608abc4afac5"),
            (-7.6, (20, 25), "8986f8a305081c6c89d4b80265708967adcd208f96455e27e8dbdd569685f182"),
            (.5, (16, 22), "4863cadcdc2bcaccc7cafae1819e5b2e2f1da8054f64355a3d60026ea4f8a5a4"),
            (-12.4, (21, 26), "a8fc1781467ccb76b90c6684b0d12171f65aba35863f5dabfa012d2f73755de3"),
            (45., (29, 29), "01980f65f0084125dac4a54eaf5e7ed166403bc422ffc0081d234803b35f2c89"),
            (-30., (27, 29), "83be08915f1d7425018ec3566816f23baa53196d76944314de9b438c2547d1ab"),
            (89.9, (22, 16), "f72b2484666a9c86fc6aeb194f2af3eb868f91c640a13d14940cb61fd15ce999"),
        )
        for resample in ("fast", Image.Resampling.NEAREST,
                         Image.Resampling.BILINEAR, Image.Resampling.BICUBIC):
            for angle, size, digest in goldens:
                with self.subTest(angle=angle, resample=resample):
                    result = rotate_scan(source, angle, resample)
                    self.assertEqual(result.mode, "L")
                    self.assertEqual(result.size, size)
                    self.assertEqual(hashlib.sha256(result.tobytes()).hexdigest(), digest)

    def test_pixels_match_acquired_original_rgb_rotation(self):
        # Original SHA ae2d2107...75ed0d, 0x55766c/0x556c54/0x556e28.
        # Its numeric instructions were executed; only bitmap APIs were replaced.
        rng = random.Random(20261207)
        source = Image.new("RGB", (17, 23))
        source.putdata([tuple(rng.randrange(256) for _ in range(3)) for _ in range(17*23)])
        angles = (5.3, -7.6, .5, -12.4, 45., -30., 89.9)
        sizes = ((18, 24), (20, 25), (16, 22), (21, 26), (29, 29), (27, 29), (22, 16))
        hashes = (
            (Image.Resampling.BILINEAR, (
                "388c622cd2e180c13d4830ea615b5028998816e55fc2c2bbe48c92511d55c03e",
                "ee3ecfb92d1622dd3a6fb524e7df5016d76e37c81a20778ea91cb3a475b754b5",
                "ace2b064e4cdbd50a2d2ef58d389fdfcd9cfc78c779556423e39d410c5a47492",
                "6650ef6af2c1ecb318686de3fa5ad90921006f3411d02745506d873220da0dc8",
                "a3ad3cbb1732aeada5947a1e22ff2f9cb0a89f43cb78ee4e985e50d4d08abe64",
                "bbf7e75c17939b645c4c3f9db07e95185e05a6f8670ff33666ed2b365bbdcfa2",
                "bb123b834f22a96e2f7eb50047590ce2415736d70df72a71754697307876e2b4")),
            (Image.Resampling.BICUBIC, (
                "4e81c2d06ed0b99a15f3a6ea238362a1d4e717e02d6f92691a761cf700d0391b",
                "06961cef20b9975339089beb575d68c416280497265aeeadfdf41df744d98129",
                "a8e118bce66895480fb844929ee651cc3341a1f524bcd0504211d84de37e2c24",
                "dce9084d1ca7627afd210511fb7eb815077595431f853c9906569ba23f4d54c4",
                "6bacc564da5a578f9a0559caccb9f421b6d8e167009130545d89209cacc09720",
                "8ce8302954831b1bfc9a2bb59c0cdf0a3d04ae3d675220f384130a9dcfca2ada",
                "f21ed0f1d14e45453ecdf64d1e88a8f3e671f3f6853699bc30be1abfa95e39c4")))
        for resample, expected in hashes:
            for angle, size, digest in zip(angles, sizes, expected):
                with self.subTest(resample=resample, angle=angle):
                    result = rotate_scan(source, angle, resample)
                    self.assertEqual(result.size, size)
                    self.assertEqual(hashlib.sha256(result.tobytes()).hexdigest(), digest)

    def test_normal_scan_canvas_matches_original_actual_pdf_output(self):
        image = Image.new("L", (1000, 1300), 255)
        for angle, size in ((-5.3, (1115, 1386)), (7.6, (1163, 1420)),
                            (-.5, (1010, 1308)), (-12.4, (1256, 1484))):
            with self.subTest(angle=angle):
                result = rotate_scan(image, angle, Image.Resampling.BILINEAR)
                self.assertEqual(result.mode, "L")
                self.assertEqual(result.size, size)

    def test_cancellation_stops_during_bounded_rotation(self):
        calls = 0
        def check():
            nonlocal calls
            calls += 1
            if calls == 3:
                raise InterruptedError("cancelled")
        with self.assertRaisesRegex(InterruptedError, "cancelled"):
            rotate_scan(Image.new("RGB", (600, 900), "white"), 5.3, check=check)
        self.assertEqual(calls, 3)

    def test_quarter_turn_preserves_all_pixels(self):
        image = Image.new("RGB", (5, 7))
        image.putdata([(index, index*2, index*3) for index in range(35)])
        result = rotate_scan(image, 90)
        self.assertEqual(result.size, (7, 5))
        self.assertEqual(result.tobytes(), image.transpose(Image.Transpose.ROTATE_90).tobytes())

    def test_explicit_gray_and_color_fill_match_original_instructions(self):
        rng = random.Random(20261209)
        source = Image.frombytes("RGB", (17, 23), rng.randbytes(17*23*3))
        for fill, expected in (
            ((245, 245, 245), "605e706e7da8d37c00e3d6ab06636e58c8e762a1b067c6dcf4eff602666ac9fe"),
            ((35, 110, 200), "517e3108566304405e4c5287476ebcf9ca66441b257ee75b152853cf3e1e1431"),
        ):
            with self.subTest(fill=fill):
                result = rotate_scan(source, 5.3, Image.Resampling.BILINEAR, fill=fill)
                self.assertEqual(hashlib.sha256(result.tobytes()).hexdigest(), expected)

    def test_fast_option_matches_original_shear_pixels_and_rejects_unverified_modes(self):
        rng = random.Random(20261210)
        source = Image.frombytes("RGB", (17, 23), rng.randbytes(17*23*3))
        for fill, digest in (
            ((255, 255, 255), "e4204700e9a5f71dca64c288213cca69abd4ae1bf639046d1a567ece08cff3eb"),
            ((35, 110, 200), "f73a462f47ce0037ead14ccdccd6569176e0b4ce5facf21ec50a5c1252efd141"),
        ):
            with self.subTest(fill=fill):
                result = rotate_scan(source, 5.3, "fast", fill=fill)
                self.assertEqual(result.size, (21, 26))
                self.assertEqual(hashlib.sha256(result.tobytes()).hexdigest(), digest)
        for mode in ("1", "P", "RGBA", "LA"):
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, "仅支持 RGB 或灰度"):
                rotate_scan(source.convert(mode), 5.3, "fast")


if __name__ == "__main__":
    unittest.main()
