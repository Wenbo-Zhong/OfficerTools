import unittest

import fitz
from pypdf import PdfReader

from test_pdf_calculator import calculator
import test_pdf_functions as functions
import test_pdf_layers as layers
import test_pdf_shading_sampling as sampling
from officertools.engine.pdf_shading import _shading_color


class PdfShadingPrecisionTests(unittest.TestCase):
    def setUp(self):
        self.fixture = functions.PdfFunctionTests()
        self.fixture.setUp()
        self.root, self.pdf = self.fixture.root, self.fixture.pdf

    def tearDown(self):
        self.fixture.tearDown()

    def test_large_literals_cancellation_and_branch_keep_native_office_colors(self):
        expressions = [
            "6016204800.0 10000000000.0 div",
            "2147483648 10000000000.0 div",
            "16777216.0 1 add 16777216.0 sub",
            "16777216.0 1 add 16777216.0 eq { .8 } { .2 } ifelse",
            "10000000000.0 10000000000.0 sub .4 add",
            "0.00392156862745098 6016204800.0 mul sin 1 add 2 div",
            "0.00392156862745098 6016204800.0 mul cos 1 add 2 div",
        ]
        self.fixture.specimen([(2, calculator("{ pop "+code+" .2 .7 }", ranges=(0, 1)*3), [0, 1])
                               for code in expressions])
        # These are constant colors, so differences expose the calculator's
        # numeric path rather than image placement or edge resampling.
        with fitz.open(self.pdf) as source:
            pixels = [page.get_pixmap().pixel(120, 150) for page in source]
        self.assertEqual([p[0] for p in pixels[:6]], [255, 0, 0, 204, 102, 30])
        self.fixture.assert_roundtrip([[(30, 150), (120, 150), (270, 150)]]*len(expressions))

    def test_large_angle_lookup_keeps_local_appearance(self):
        for frequency in (255*65536, 255*1048576, 255*10000000):
            with self.subTest(frequency=frequency):
                fixture = sampling.PdfShadingSamplingTests()
                fixture.setUp()
                try:
                    fixture.specimen(fixture.sinusoid(frequency))
                    fixture.roundtrip(local=True)
                finally:
                    fixture.tearDown()

    def test_exact_source_lookup_handles_nondefault_domain_and_individual_functions(self):
        expressions = ["{ 16777216.0 mul dup 1 add exch sub }", "{ pop .2 }", "{ pop .7 }"]
        sources = [calculator(code, ranges=(0, 1), domain=(2, 6)) for code in expressions]
        self.fixture.specimen([(2, sources, [2, 6])])
        reader = PdfReader(self.pdf)
        shading = reader.pages[0]["/Resources"]["/Shading"]["/Sh"]
        with fitz.open(self.pdf) as source:
            native = fitz.mupdf.pdf_document_from_fz_document(source.this)
            resources = fitz.mupdf.pdf_dict_gets(fitz.mupdf.pdf_lookup_page_obj(native, 0), "Resources")
            reference = fitz.mupdf.pdf_dict_gets(fitz.mupdf.pdf_dict_gets(resources, "Shading"), "Sh")
            colors = _shading_color(shading, (native, reference))
            # Input is at least 2**25: +1 is rounded away in the source's
            # float calculations, whereas Python's standard value is 1.
            for index in (0, 1, 17, 127, 254, 255):
                self.assertLessEqual(max(abs(a-b) for a, b in zip(colors(index/255), (0, .2, .7))), 1e-6)
        self.fixture.assert_roundtrip([[(30, 150), (120, 150), (270, 150)]])

    def test_direct_inherited_and_form_resource_scopes_keep_correct_lookup(self):
        fixture = layers.PdfLayerTests()
        fixture.setUp()
        try:
            def shade(red):
                return functions.dictionary(
                    ShadingType=functions.NumberObject(2), ColorSpace=functions.NameObject("/DeviceRGB"),
                    Coords=functions.array([20, 250, 280, 250]),
                    Function=fixture.writer._add_object(calculator("{ pop "+red+" .2 .7 }", ranges=(0, 1)*3)),
                    Extend=functions.ArrayObject([functions.BooleanObject(True), functions.BooleanObject(True)]))

            # All three scopes use /Sh. The local Form overrides it, the other
            # Form inherits it, and the page itself inherits its Resources.
            root_shade = shade(".8")
            form = functions.DecodedStreamObject()
            form.set_data(b"q 150 160 130 170 re W n /Sh sh Q")
            form.update(functions.dictionary(
                Type=functions.NameObject("/XObject"), Subtype=functions.NameObject("/Form"),
                BBox=functions.array([0, 0, 300, 400]),
                Resources=functions.dictionary(Shading=functions.dictionary(
                    Sh=shade("16777216.0 1 add 16777216.0 sub")))))
            inherited = functions.DecodedStreamObject()
            inherited.set_data(b"q 20 80 120 40 re W n /Sh sh Q")
            inherited.update(functions.dictionary(Type=functions.NameObject("/XObject"),
                                                  Subtype=functions.NameObject("/Form"),
                                                  BBox=functions.array([0, 0, 300, 400])))
            fixture.page(
                b"q 20 160 120 170 re W n /Sh sh Q /Local Do /Inherited Do",
                {"Shading": functions.dictionary(Sh=root_shade),
                 "XObject": functions.dictionary(Local=fixture.writer._add_object(form),
                                                 Inherited=fixture.writer._add_object(inherited))})
            page = fixture.writer.pages[0]
            page["/Parent"][functions.NameObject("/Resources")] = page.pop("/Resources")
            fixture.save()
            with fitz.open(fixture.pdf) as source:
                pixmap = source[0].get_pixmap()
                self.assertEqual([pixmap.pixel(x, y)[0] for x, y in ((60, 150), (200, 150), (60, 300))],
                                 [204, 0, 204])
            self.fixture.pdf = fixture.pdf
            self.fixture.assert_roundtrip([[(60, 150), (200, 150), (60, 300)]])
        finally:
            fixture.tearDown()


if __name__ == "__main__":
    unittest.main()
