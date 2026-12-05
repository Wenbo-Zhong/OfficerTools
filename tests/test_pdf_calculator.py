import unittest
import zipfile

import fitz
from pypdf.generic import DecodedStreamObject, NumberObject

import test_pdf_functions as fixtures
from officertools.engine.common import Job
from officertools.engine.dispatch import run
from officertools.engine.pdf_functions import compile_function


def calculator(code, ranges=(-100, 100), domain=(0, 1)):
    stream = DecodedStreamObject()
    stream.set_data(code if isinstance(code, bytes) else code.encode("ascii"))
    stream.update(fixtures.dictionary(FunctionType=NumberObject(4),
                                     Domain=fixtures.array(domain),
                                     Range=fixtures.array(ranges)))
    return stream


class PdfCalculatorTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.PdfFunctionTests()
        self.fixture.setUp()
        self.root, self.pdf = self.fixture.root, self.fixture.pdf

    def tearDown(self):
        self.fixture.tearDown()

    def evaluate(self, expression, value=.4, ranges=(-1e12, 1e12)):
        return compile_function(calculator("{ pop "+expression+" }", ranges))(value)

    def test_arithmetic_and_transcendental_operators(self):
        examples = [
            ("-4 abs", 4), ("2 3 add", 5), ("2 3 sub", -1),
            ("2 3 mul", 6), ("7 2 div", 3.5), ("-7 2 idiv", -3),
            ("-7 2 mod", -1), ("7 -2 mod", 1), ("-3 neg", 3),
            ("2.3 ceiling", 3), ("-2.3 floor", -3),
            ("-6.5 round", -6), ("6.5 round", 7), ("-2.9 truncate", -2),
            ("9 sqrt", 3), ("90 sin", 1), ("180 cos", -1),
            ("-1 0 atan", 270), ("0 -1 atan", 180), ("2 3 exp", 8),
            ("1 ln", 0), ("100 log", 2), ("-2.9 cvi", -2), ("9 cvr", 9),
        ]
        for expression, expected in examples:
            with self.subTest(expression=expression):
                self.assertAlmostEqual(self.evaluate(expression)[0], expected, places=9)

    def test_numeric_types_and_integer_overflow_promotion(self):
        examples = [
            ("2 3 add 1 and", 1), ("-3 abs 1 and", 1),
            ("2.3 floor cvi 1 and", 0), ("2147483647 1 add 2 div", 1073741824),
            ("-2147483648 neg 2 div", 1073741824),
            ("-2147483648 abs 2 div", 1073741824),
        ]
        for expression, expected in examples:
            with self.subTest(expression=expression):
                self.assertEqual(self.evaluate(expression), (expected,))
        for expression in ("2.0 1 and", "2 cvr 1 and", "2.3 round 1 and",
                           "2147483647 1 add 1 and", "2147483647 2 mul 1 and"):
            with self.subTest(expression=expression), self.assertRaises(ValueError):
                self.evaluate(expression)

    def test_relational_boolean_and_bitwise_operators(self):
        expressions = [
            ("1 1.0 eq", True), ("true 1 eq", False), ("true false ne", True),
            ("2 1 gt", True), ("2 2 ge", True), ("1 2 lt", True), ("2 2 le", True),
            ("true false and", False), ("true false or", True),
            ("true true xor", False), ("false not", True),
        ]
        for expression, expected in expressions:
            with self.subTest(expression=expression):
                self.assertEqual(self.evaluate(expression+" { 1 } { 0 } ifelse"), (int(expected),))
        for expression, expected in (("6 3 and", 2), ("6 3 or", 7), ("6 3 xor", 5),
                                     ("0 not", -1), ("7 3 bitshift", 56),
                                     ("142 -3 bitshift", 17), ("-1 -1 bitshift", 2147483647),
                                     ("1 31 bitshift", -2147483648),
                                     ("1 32 bitshift", 0), ("-1 -32 bitshift", 0)):
            with self.subTest(expression=expression):
                self.assertEqual(self.evaluate(expression), (expected,))

    def test_conditional_syntax_domain_range_and_comments(self):
        function = compile_function(calculator(
            b"% PDF calculator\n{ dup .5 lt { dup mul } { 1 exch sub } ifelse } % end",
            ranges=(.1, .8), domain=(0, 1)))
        for value, expected in ((-10, .1), (.4, .16), (.7, .3), (100, .1)):
            self.assertAlmostEqual(function(value)[0], expected)
        nested = "{ dup .5 lt { dup .2 lt { 0 } { 1 } ifelse } { 2 } ifelse exch pop }"
        function = compile_function(calculator(nested))
        self.assertEqual([function(v)[0] for v in (.1, .3, .8)], [0, 1, 2])
        self.assertEqual(self.evaluate("3 true { 4 add } if"), (7,))
        self.assertEqual(self.evaluate("3 false { 4 add } if"), (3,))

    def test_stack_operators_keep_order_and_zero_counts(self):
        for expression, expected in (
            ("1 2 exch", (2, 1)), ("3 dup", (3, 3)),
            ("1 2 2 copy", (1, 2, 1, 2)), ("1 2 0 copy", (1, 2)),
            ("1 2 1 index", (1, 2, 1)), ("1 2 pop", (1,)),
            ("1 2 3 3 1 roll", (3, 1, 2)), ("1 2 3 3 -1 roll", (2, 3, 1)),
            ("1 2 3 3 1000000000 roll", (3, 1, 2)),
            ("1 2 0 1 roll", (1, 2)),
        ):
            with self.subTest(expression=expression):
                self.assertEqual(self.evaluate(expression, ranges=(-100, 100)*len(expected)), expected)

    def test_invalid_syntax_and_non_numeric_results_are_rejected(self):
        codes = [
            "dup", "{ dup", "{ } }", "{ } { }", "{ 1e2 }", "{ 16#ff }",
            "{ /name }", "{ (text) }", "{ [1 2] }", "{ true {1} dup if }",
            "{ true {} }", "{ if }", "{ true }", "{ dup }", "{ pop }",
            "{ false { systemdict } if }", "{ false { 1 2 3 } { 1 } if }",
        ]
        for code in codes:
            with self.subTest(code=code), self.assertRaises(ValueError):
                compile_function(calculator(code))(.5)
        function = calculator("{ }")
        del function["/Range"]
        with self.assertRaises(ValueError):
            compile_function(function)

    def test_runtime_type_range_and_undefined_errors_are_rejected(self):
        codes = [
            "1 0 div", "1 0 idiv", "1 0 mod", "-1 sqrt", "0 ln", "-1 log",
            "0 0 atan", "-1 .5 exp", "10 999 exp", "true 1 add",
            "1 true and", "1.0 not", "false 1 lt", "1.0 1 idiv",
            "2147483648 cvi", "-2147483648 -1 idiv",
            "-1 copy", "2 copy", "-1 index", "1 index", "2 1 roll",
            "1 {} if", "pop", "1 exch", "1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 100 copy",
        ]
        for code in codes:
            with self.subTest(code=code), self.assertRaises(ValueError):
                self.evaluate(code)

    def test_stack_and_parse_limits(self):
        self.assertEqual(len(compile_function(calculator("{ "+ "0 "*99+"}",
                                                        ranges=(-1, 1)*100))(.5)), 100)
        with self.assertRaises(ValueError):
            compile_function(calculator("{ "+ "0 "*100+"}", ranges=(-1, 1)*101))(.5)
        self.assertEqual(compile_function(calculator("{ pop "+ "true {"*32+"0"+"} if "*32+"}"))(.5), (0,))
        with self.assertRaises(ValueError):
            compile_function(calculator("{ pop "+ "true {"*33+"0"+"} if "*33+"}"))
        with self.assertRaises(ValueError):
            compile_function(calculator("{ "+"0 pop "*20000+"}"))

    def test_known_renderer_differences_are_not_silently_exported(self):
        for code, expected in (("{ pop -6.5 round 10 add }", (4,)),
                               ("{ pop 1 32 bitshift }", (0,)),
                               ("{ pop 2147483647 1 add }", (2147483648,))):
            with self.subTest(code=code):
                function = compile_function(calculator(code, ranges=(-1e12, 1e12)))
                self.assertEqual(function(.5), expected)
                with self.assertRaisesRegex(ValueError, "source renderer"):
                    function.color(.5, office=True)
        # A changed intermediate result which is later popped does not change color.
        function = compile_function(calculator("{ pop -6.5 round pop .4 }"))
        self.assertEqual(function.color(.5, office=True), (.4,))

    def test_exponential_overflow_is_a_function_error(self):
        function = fixtures.dictionary(FunctionType=NumberObject(2), Domain=fixtures.array([1, 2]),
                                       C0=fixtures.array([0]), C1=fixtures.array([1]),
                                       N=NumberObject(10000))
        with self.assertRaises(ValueError):
            compile_function(function)(2)

    def test_calculator_axial_and_radial_native_office_roundtrip(self):
        rgb = "{ dup dup mul exch dup 90 mul sin exch 1 exch sub }"
        functions = [
            (2, calculator(rgb, ranges=(0, 1)*3), [0, 1]),
            (3, [calculator("{ dup mul }", ranges=(0, 1)),
                 calculator("{ 90 mul sin }", ranges=(0, 1)),
                 calculator("{ 1 exch sub }", ranges=(0, 1))], [0, 1]),
        ]
        self.fixture.specimen(functions)
        points = [(30, 150), (80, 150), (120, 150), (160, 150), (210, 150), (270, 150),
                  (10, 150), (50, 350)]
        self.fixture.assert_roundtrip([points, points])

    def test_renderer_difference_keeps_local_appearance_and_editable_title(self):
        function = calculator("{ pop -6.5 round 10 add 10 div .2 .7 }", ranges=(0, 1)*3)
        self.fixture.specimen([(2, function, [0, 1])])
        with fitz.open(self.pdf) as source:
            # MuPDF rounds -6.5 away from zero, giving (.3, .2, .7).
            self.assertTrue(all(abs(a-b) <= 1 for a, b in
                                zip(source[0].get_pixmap().pixel(120, 150), (76, 51, 178))))
        for tool, opts in (("pdf-to-word", {"word-mode": "positioned"}),
                           ("pdf-to-ppt", {"ppt-mode": "editable"})):
            result = run(Job(tool, {"file": str(self.pdf), **opts}, self.root/tool))
            self.assertNotIn("整页外观", result.message)
            with zipfile.ZipFile(result.files[0]) as archive:
                self.assertTrue(any(name.startswith(("word/media/", "ppt/media/"))
                                    for name in archive.namelist()))
                xml = b"\n".join(archive.read(name) for name in archive.namelist()
                                  if name.endswith(".xml"))
                self.assertIn(b"Editable title", xml)


if __name__ == "__main__":
    unittest.main()
