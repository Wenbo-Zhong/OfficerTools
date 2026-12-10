"""Native PDF blending for Hue, Saturation, Color and Luminosity."""
import io
import hashlib
import random
import unittest

from pypdf.generic import FloatObject, NameObject
import fitz
from PIL import Image

import test_pdf_backdrop as fixtures
from test_pdf_layers import dictionary
from officertools.engine.pdf_layers import page_objects

MODES = ("Hue", "Saturation", "Color", "Luminosity")


class PdfNonseparableTests(unittest.TestCase):
    def setUp(self):
        self.check = fixtures.PdfBackdropTests()
        self.check.setUp()
        self.source = self.check.source

    def tearDown(self):
        self.check.tearDown()

    def paths_page(self, mode, alpha, background=True, color=(.9, .3, .4)):
        state = self.source.writer._add_object(dictionary(
            ca=FloatObject(alpha), CA=FloatObject(.7), BM=NameObject("/"+mode)))
        self.source.page(
            b"q .2 .5 .8 rg 20 180 140 120 re f /A gs "+
            (" ".join(map(str, color))+" rg 80 220 120 100 re f ").encode()+
            b".4 .8 .2 RG 8 w 30 200 160 80 re B Q", {"ExtGState": dictionary(A=state)})
        if not background:
            stream = self.source.writer.pages[-1]["/Contents"].get_object()
            stream.set_data(stream.get_data().replace(b"q 0 1 0 rg 0 0 300 400 re f Q\n", b""))

    def verify(self, preserved_pages=()):
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for page in document:
                with self.subTest(page=page.number):
                    _, paths, images, report = page_objects(page)
                    if page.number in preserved_pages:
                        self.assertFalse(paths)
                        self.assertEqual(len(images), 1)
                        self.assertEqual(report["scope"], "page")
                        self.assertIn("0.5 磅", report["reason"])
                        # Preserve these exact thin-region failures; the
                        # picture must contain the original native RGBA pixels.
                        pix = page.get_pixmap(dpi=150, alpha=True)
                        # Pixmap.samples is premultiplied RGBA. PNG correctly
                        # stores straight alpha; compare decoded native PNGs.
                        reference = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGBA")
                        expected = reference.crop(reference.getchannel("A").getbbox())
                        with Image.open(io.BytesIO(images[0]["image"])) as actual:
                            self.assertEqual(actual.size, expected.size)
                            self.assertEqual(hashlib.sha256(actual.tobytes()).hexdigest(),
                                             hashlib.sha256(expected.tobytes()).hexdigest())
                        continue
                    self.assertEqual(len(images), 0, report)
                    self.assertTrue(paths)
                    self.check.compare(page, paths)

    def test_native_path_blends_keep_rgba_and_real_office_vectors(self):
        for mode in MODES:
            for background in (True, False):
                for alpha in (1, .3):
                    self.paths_page(mode, alpha, background)
        self.verify()
        self.source.roundtrip(self.check.no_pictures, [(5, 65, 270, 285)]*16)

    def test_isolated_and_nonisolated_form_blends_keep_external_alpha_and_backdrop(self):
        for isolated in (True, False):
            for mode in MODES:
                for background in (True, False):
                    for alpha in (1, .3):
                        self.check.fixture.group_page(isolated=isolated, blend="/"+mode,
                                                      external=alpha, internal=.4)
                        if not background:
                            stream = self.source.writer.pages[-1]["/Contents"].get_object()
                            stream.set_data(stream.get_data().replace(
                                b"q 0 1 0 rg 0 0 300 400 re f Q\n", b""))
        self.verify()
        self.source.roundtrip(self.check.no_pictures, [(15, 75, 210, 230)]*32)

    def test_grayscale_zero_chroma_and_endpoint_colors_do_not_divide_or_clip_incorrectly(self):
        for mode in MODES:
            for color in ((0, 0, 0), (1, 1, 1), (.5, .5, .5), (1, 0, 0), (0, 1, 1)):
                for background in (True, False):
                    self.paths_page(mode, .6, background, color)
        self.verify()

    def random_pages(self, grid=1):
        randomizer = random.Random(202612100515)
        for index in range(16):
            states, commands = {}, ["q"]
            for number in range(3+index % 5):
                name = "A"+str(number)
                states[name] = self.source.writer._add_object(dictionary(
                    ca=FloatObject(randomizer.choice((.1, .3, .5, .7, .9, 1))),
                    BM=NameObject("/"+MODES[(index+number) % 4])))
                color = [randomizer.randint(0, 10)/10 for _ in range(3)]
                x, y = (randomizer.randint(20//grid, 160//grid)*grid,
                        randomizer.randint(150//grid, 250//grid)*grid)
                w, h = (randomizer.randint(30//grid, 120//grid)*grid,
                        randomizer.randint(30//grid, 90//grid)*grid)
                commands.append(f"/{name} gs {' '.join(map(str, color))} rg {x} {y} {w} {h} re f")
            self.source.page((" ".join(commands)+" Q").encode(), {"ExtGState": dictionary(**states)})
            if index % 2:
                stream = self.source.writer.pages[-1]["/Contents"].get_object()
                stream.set_data(stream.get_data().replace(b"q 0 1 0 rg 0 0 300 400 re f Q\n", b""))
    def test_random_blends_preserve_exact_native_appearance_for_unverifiable_thin_regions(self):
        self.random_pages()
        self.verify(preserved_pages=(8, 12, 13, 14))

    def test_repeated_random_alpha_blends_keep_native_uniform_regions(self):
        self.random_pages(grid=5)
        self.verify()


if __name__ == "__main__":
    unittest.main()
