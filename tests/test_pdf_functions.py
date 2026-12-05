import tempfile
import unittest
import zipfile
from pathlib import Path

import fitz
from pypdf import PdfWriter
from pypdf.generic import (ArrayObject, BooleanObject, DecodedStreamObject,
                           DictionaryObject, FloatObject, NameObject, NumberObject)

from officertools.engine.common import Job
from officertools.engine.dispatch import run
from officertools.engine.pdf_shading import _color


def array(values):
    return ArrayObject([FloatObject(value) for value in values])


def dictionary(**values):
    return DictionaryObject({NameObject("/"+key): value for key, value in values.items()})


def sampled(bits, samples, **fields):
    """Encode test specimens as the standard's MSB-first continuous bitstream."""
    code = "".join(format(value, "0{}b".format(bits)) for row in samples for value in row)
    code += "0"*((-len(code)) % 8)
    stream = DecodedStreamObject()
    stream.set_data(bytes(int(code[i:i+8], 2) for i in range(0, len(code), 8)))
    stream.update(dictionary(FunctionType=NumberObject(0), Domain=array([0, 1]),
                             Size=ArrayObject([NumberObject(len(samples))]),
                             BitsPerSample=NumberObject(bits),
                             Range=array([0, 1]*len(samples[0]))))
    stream.update(dictionary(**fields))
    return stream


class PdfFunctionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.pdf = self.root/"functions.pdf"

    def tearDown(self):
        self.temp.cleanup()

    def test_sampled_all_bit_depths_domain_encode_and_decode(self):
        for bits in (1, 2, 4, 8, 12, 16, 24, 32):
            with self.subTest(bits=bits):
                maximum = (1 << bits)-1
                function = sampled(bits, [(0,), (maximum,)],
                                   Domain=array([2, 6]), Encode=array([1, 0]),
                                   Decode=array([.1, .9]))
                for value, expected in ((-100, .9), (2, .9), (3, .7), (4, .5), (6, .1), (100, .1)):
                    self.assertAlmostEqual(_color(function, value)[0], expected, places=10)

    def test_twelve_bit_multichannel_samples_cross_byte_boundaries(self):
        function = sampled(12, [(0, 4095, 1365), (4095, 0, 2730)])
        for value, expected in ((0, (0, 1, 1/3)), (.25, (.25, .75, 5/12)),
                                (1, (1, 0, 2/3))):
            for actual, target in zip(_color(function, value), expected):
                self.assertAlmostEqual(actual, target)

    def test_range_clips_after_interpolation_and_decode(self):
        function = sampled(8, [(0,), (255,)], Decode=array([-1, 2]), Range=array([.2, .8]))
        for value, expected in ((0, .2), (.25, .2), (.5, .5), (.75, .8), (1, .8)):
            self.assertAlmostEqual(_color(function, value)[0], expected)

    def test_single_sample_and_encode_outside_table(self):
        function = sampled(4, [(5,)], Encode=array([-4, 10]))
        self.assertAlmostEqual(_color(function, .6)[0], 1/3)
        function = sampled(8, [(0,), (85,), (255,)], Encode=array([-2, 4]))
        for value, expected in ((0, 0), (.5, 1/3), (1, 1)):
            self.assertAlmostEqual(_color(function, value)[0], expected)

    def test_exponential_and_stitching_output_ranges(self):
        child = dictionary(FunctionType=NumberObject(2), Domain=array([0, 1]),
                           C0=array([-1]), C1=array([2]), N=NumberObject(1), Range=array([.1, .9]))
        parent = dictionary(FunctionType=NumberObject(3), Domain=array([0, 1]),
                            Functions=ArrayObject([child]), Bounds=array([]),
                            Encode=array([1, 0]), Range=array([.3, .7]))
        for value, expected in ((0, .1), (.5, .5), (1, .9)):
            self.assertAlmostEqual(_color(child, value)[0], expected)
        for value, expected in ((0, .7), (.5, .5), (1, .3)):
            self.assertAlmostEqual(_color(parent, value)[0], expected)

    def test_invalid_or_unimplemented_sample_functions_are_rejected(self):
        variants = [
            {"Order": NumberObject(3)},
            {"BitsPerSample": NumberObject(3)},
            {"Size": array([2, 2]), "Domain": array([0, 1, 0, 1])},
            {"Size": array([0])},
            {"Decode": array([0, 1, 0, 1])},
            {"Range": array([1, 0])},
            {"Domain": array([1, 0])},
        ]
        for fields in variants:
            with self.subTest(fields=fields):
                with self.assertRaises(ValueError):
                    _color(sampled(8, [(0,), (255,)], **fields), .5)
        function = sampled(12, [(0, 4095), (4095, 0)])
        function.set_data(function.get_data()[:-1])
        with self.assertRaises(ValueError):
            _color(function, .5)
        function = sampled(8, [(0,), (255,)])
        del function["/Range"]
        with self.assertRaises(ValueError):
            _color(function, .5)

    def specimen(self, functions):
        writer = PdfWriter()
        for kind, function, domain in functions:
            page = writer.add_blank_page(300, 400)
            if isinstance(function, list):
                function = ArrayObject([writer._add_object(item) for item in function])
            else:
                function = writer._add_object(function)
            shade = writer._add_object(dictionary(
                ShadingType=NumberObject(kind), ColorSpace=NameObject("/DeviceRGB"),
                Coords=array([20, 250, 280, 250] if kind == 2 else [150, 250, 0, 150, 250, 110]),
                Domain=array(domain), Function=function,
                Extend=ArrayObject([BooleanObject(True), BooleanObject(True)])))
            font = writer._add_object(dictionary(Type=NameObject("/Font"), Subtype=NameObject("/Type1"),
                                                BaseFont=NameObject("/Helvetica")))
            page[NameObject("/Resources")] = dictionary(Shading=dictionary(Sh=shade), Font=dictionary(F=font))
            content = DecodedStreamObject()
            content.set_data(b"q 20 160 260 170 re W n /Sh sh Q\n"
                             b"BT /F 14 Tf 20 375 Td (Editable title) Tj ET\n"
                             b"0 0 1 rg 20 30 70 50 re f")
            page[NameObject("/Contents")] = writer._add_object(content)
        with self.pdf.open("wb") as stream:
            writer.write(stream)

    def assert_roundtrip(self, pages):
        for tool, opts in (("pdf-to-word", {"word-mode": "positioned"}), ("pdf-to-ppt", {"ppt-mode": "editable"})):
            result = run(Job(tool, {"file": str(self.pdf), **opts}, self.root/tool))
            self.assertNotIn("整页外观", result.message)
            with zipfile.ZipFile(result.files[0]) as archive:
                self.assertFalse(any(name.startswith(("word/media/", "ppt/media/")) for name in archive.namelist()))
                xml = b"\n".join(archive.read(name) for name in archive.namelist()
                                  if name == "word/document.xml" or name.startswith("ppt/slides/slide") and name.endswith(".xml"))
                self.assertIn(b"Editable title", xml)
                self.assertIn(b"a:gradFill", xml)
            converted = run(Job("office-convert", {"files": str(result.files[0]), "fmt": "pdf"},
                                self.root/(tool+"-roundtrip"))).files[0]
            with fitz.open(self.pdf) as original, fitz.open(converted) as output:
                self.assertEqual(len(output), len(pages))
                for index, points in enumerate(pages):
                    before, after = original[index].get_pixmap(), output[index].get_pixmap()
                    for x, y in points:
                        self.assertTrue(all(abs(a-b) <= 5 for a, b in zip(before.pixel(x, y), after.pixel(x, y))),
                                        (tool, index, x, y, before.pixel(x, y), after.pixel(x, y)))

    def test_sampled_axial_and_radial_native_office_roundtrip(self):
        functions = [
            (2, sampled(12, [(0, 4095, 1365), (2048, 1365, 4095), (4095, 0, 2730)],
                        Domain=array([2, 6]), Encode=array([2, 0])), [2, 6]),
            (3, [sampled(4, [(0,), (15,)]), sampled(4, [(15,), (0,)]),
                 sampled(4, [(5,), (10,)])], [0, 1]),
        ]
        self.specimen(functions)
        points = [(30, 150), (80, 150), (120, 150), (160, 150), (210, 150), (270, 150),
                  (10, 150), (50, 350)]
        self.assert_roundtrip([points, points])

    def test_range_limited_exponential_and_stitching_office_roundtrip(self):
        child = dictionary(FunctionType=NumberObject(2), Domain=array([0, 1]), C0=array([-1, 2, .5]),
                           C1=array([2, -1, .5]), N=NumberObject(1), Range=array([.2, .8]*3))
        parent = dictionary(FunctionType=NumberObject(3), Domain=array([0, 1]),
                            Functions=ArrayObject([child]), Bounds=array([]),
                            Encode=array([1, 0]), Range=array([0, 1]*3))
        self.specimen([(2, child, [0, 1]), (2, parent, [0, 1])])
        points = [(30, 150), (80, 150), (120, 150), (160, 150), (210, 150), (270, 150)]
        self.assert_roundtrip([points, points])

    def test_tight_stitching_range_keeps_source_renderer_appearance(self):
        from officertools.engine.pdf_functions import compile_function
        child = dictionary(FunctionType=NumberObject(2), Domain=array([0, 1]),
                           C0=array([0, 1, .5]), C1=array([1, 0, .5]), N=NumberObject(1))
        parent = dictionary(FunctionType=NumberObject(3), Domain=array([0, 1]),
                            Functions=ArrayObject([child]), Bounds=array([]),
                            Encode=array([0, 1]), Range=array([.3, .7]*3))
        evaluator = compile_function(parent)
        self.assertEqual(evaluator(0), (.3, .7, .5))
        with self.assertRaisesRegex(ValueError, "source renderer"):
            evaluator.color(0, office=True)
        self.specimen([(2, parent, [0, 1])])
        for tool, opts in (("pdf-to-word", {"word-mode": "positioned"}), ("pdf-to-ppt", {"ppt-mode": "editable"})):
            result = run(Job(tool, {"file": str(self.pdf), **opts}, self.root/tool))
            self.assertNotIn("整页外观", result.message)
            with zipfile.ZipFile(result.files[0]) as archive:
                self.assertTrue(any(name.startswith(("word/media/", "ppt/media/")) for name in archive.namelist()))


if __name__ == "__main__":
    unittest.main()
