import hashlib
import random
import unittest

from PIL import Image

from officertools.engine.scan_shear import rotate_crop_scan


class ScanShearTests(unittest.TestCase):
    def test_crop_rotation_matches_original_instruction_pixels(self):
        # Acquired SHA ae2d2107...75ed0d; original 0x5472a8 instructions,
        # including quarter-turn permutations, with only storage APIs replaced.
        rng = random.Random(20261210)
        source = Image.frombytes("RGB", (17, 23), rng.randbytes(17*23*3))
        angles = (5.3, -7.6, .5, -12.4, 45., -30., 89.9, -89.9, 90., -90.)
        sizes = ((21, 26), (23, 27), (19, 24), (24, 26), (31, 28),
                 (29, 28), (25, 18), (25, 18), (23, 17), (23, 17))
        goldens = (
            ((255, 255, 255), (
                "e4204700e9a5f71dca64c288213cca69abd4ae1bf639046d1a567ece08cff3eb",
                "824bb03fdc1b78f6aeb13e052fdc29b33bbfc755b753681d76b96f75f24008f8",
                "0340664b928e0c6653779f68403277345f94ab0cb35f2b13f5aca8c7f1e116a8",
                "bb7ad3bc9f405d5c7c64f3913b2c4a7169d406c8b76ef8b6481e00f960cc1ec5",
                "e751785c2b6e2f05c3b77a9c31da5cc8c7eb5a93a6aed0ac2e63c5ab51903b0c",
                "ea029a205ae215f17acfe2a0927c853a7481469de19637bae2a0e9c708c449d2",
                "a87b90175082e70db7e5dd75b4f7812864a2549489c001748ac019e8e0632c90",
                "c57b31d39cac39bd3db4552bd104bc8bc2147df1c00f3302cc1aa4c89abbf227",
                "11738a0e2d918e741fdeb03eb4aeab65493b831e0e3cd34d35b343c7195de089",
                "b2742980b568916e3a3d17f89e0d0fe50767e401cfe1dd918eae6304b3212cf9")),
            ((35, 110, 200), (
                "f73a462f47ce0037ead14ccdccd6569176e0b4ce5facf21ec50a5c1252efd141",
                "b1ee9ec4b2a0361c8c6112508d266969102f02f240eecb90eaa1d72b9c4c0a59",
                "1cd81764415c9a3b043debd2afeb00429a40a61fa7bd789ab67c88724b5a096a",
                "6975787bcb6be45bc84de003e38c9c5338f82aece82df02f4a96964c080b5021",
                "55df7e0dfdb1014144b955d1220ed9717b0fb2642ed4490a58a1f2473134a5e6",
                "06dd4b1a26fa281a7a16f90a5e815b70f627067b327c16fce7f5a69372fdc1fe",
                "2e0808f4ff2670f78d5b32dddd032d138c2c4c8a3370021d041a76411db8e070",
                "c74c334684edd8e4a0e212f1e658800bdbb5515fc0a8cc6d2d845b8285261a93",
                "11738a0e2d918e741fdeb03eb4aeab65493b831e0e3cd34d35b343c7195de089",
                "b2742980b568916e3a3d17f89e0d0fe50767e401cfe1dd918eae6304b3212cf9")),
        )
        for fill, hashes in goldens:
            for angle, size, digest in zip(angles, sizes, hashes):
                with self.subTest(fill=fill, angle=angle):
                    actual = rotate_crop_scan(source, angle, fill=fill)
                    self.assertEqual(actual.size, size)
                    self.assertEqual(hashlib.sha256(actual.tobytes()).hexdigest(), digest)

    def test_cancellation_interrupts_each_shear(self):
        image = Image.new("RGB", (60, 90), "white")
        for stop in (3, 95, 180):
            calls = 0
            def check():
                nonlocal calls
                calls += 1
                if calls == stop:
                    raise InterruptedError("cancelled")
            with self.subTest(stop=stop), self.assertRaisesRegex(InterruptedError, "cancelled"):
                rotate_crop_scan(image, 5.3, check=check)
            self.assertEqual(calls, stop)

    def test_gray_and_transparent_scans_keep_their_modes(self):
        rng = random.Random(20261211)
        gray = Image.frombytes("L", (17, 23), rng.randbytes(17*23))
        actual = rotate_crop_scan(gray, 5.3)
        self.assertEqual(actual.mode, "L")
        self.assertEqual(actual.size, (18, 24))
        self.assertEqual(hashlib.sha256(actual.tobytes()).hexdigest(),
                         "0c8ba597df532bcecefbc8c7911d933a9d1e026e56c8ecadca55bab153a1223c")
        rgba = gray.convert("RGBA")
        rgba.putalpha(128)
        result = rotate_crop_scan(rgba, 5.3)
        self.assertEqual(result.mode, "RGBA")
        # Original 0x547fec alpha and 0x5472a8 RGB fast instructions agree
        # with the shared four-channel shear, including its zero alpha border.
        self.assertEqual(result.getchannel("A").getpixel((0, 0)), 0)
        self.assertEqual(hashlib.sha256(result.tobytes()).hexdigest(),
                         "482eeb0bc634be122aabdb02f8bba0b21ed482a132f6344677817a8b40539e4c")


if __name__ == "__main__":
    unittest.main()
