"""One-input PDF functions for axial/radial shading (ISO 32000, 7.10)."""
import bisect
import math
from dataclasses import dataclass

from .pdf_calculator import compile_calculator


def _numbers(values, length=None):
    result = tuple(float(value) for value in values)
    if (length is not None and len(result) != length) or not all(map(math.isfinite, result)):
        raise ValueError("Invalid PDF function numeric array")
    return result


def _pairs(values, length=None):
    values = _numbers(values, length)
    if not values or len(values) % 2 or any(a > b for a, b in zip(values[::2], values[1::2])):
        raise ValueError("Invalid PDF function domain/range")
    return tuple(zip(values[::2], values[1::2]))


def _integer(value):
    number = float(value)
    if not math.isfinite(number) or number != int(number):
        raise ValueError("Invalid PDF function integer")
    return int(number)


@dataclass
class PdfFunction:
    domain: tuple
    outputs: int
    raw: object
    ranges: tuple
    kind: int

    def color(self, value, office=False):
        low, high = self.domain
        value = float(value)
        if not math.isfinite(value):
            raise ValueError("Non-finite PDF function input")
        values = self.raw(min(high, max(low, value)), office)
        if len(values) != self.outputs or not all(map(math.isfinite, values)):
            raise ValueError("Invalid PDF function result")
        clipped = (tuple(min(b, max(a, v)) for v, (a, b) in zip(values, self.ranges))
                   if self.ranges else values)
        # MuPDF and Poppler ignore Range on a stitching function itself. The
        # converter uses MuPDF appearances elsewhere; do not silently change
        # this paint's colors relative to the source render.
        if office and self.kind == 3 and clipped != values:
            raise ValueError("Stitching Range differs from source renderer")
        return clipped

    def __call__(self, value):
        return self.color(value)


def compile_function(source, depth=0):
    """Read/validate a function once; decode only samples actually requested.

    Shading types 2/3 always supply one input. Multidimensional Type 0 and
    cubic Order=3 are deliberately not approximated as one-input/linear.
    """
    if depth > 32:
        raise ValueError("Recursive PDF function")
    source = source.get_object()
    domain = _pairs(source["/Domain"], 2)[0]
    low, high = domain
    kind = _integer(source["/FunctionType"])
    ranges = _pairs(source["/Range"]) if "/Range" in source else ()
    if kind == 0:
        if not ranges or not hasattr(source, "get_data"):
            raise ValueError("Sampled PDF function needs stream and Range")
        sizes = source["/Size"]
        if len(sizes) != 1:
            raise ValueError("Shading needs a one-input sampled function")
        size = _integer(sizes[0])
        bits = _integer(source["/BitsPerSample"])
        if size < 1 or bits not in (1, 2, 4, 8, 12, 16, 24, 32):
            raise ValueError("Invalid PDF sample size or depth")
        if _integer(source.get("/Order", 1)) != 1:
            raise ValueError("Cubic PDF samples need their original appearance")
        if high == low:
            raise ValueError("Degenerate sampled function domain")
        encode = _numbers(source.get("/Encode", (0, size-1)), 2)
        decode = _numbers(source.get("/Decode", source["/Range"]), len(ranges)*2)
        outputs = len(ranges)
        data = source.get_data()
        if len(data)*8 < size*outputs*bits:
            raise ValueError("Truncated PDF sample stream")
        maximum = (1 << bits)-1

        def sample(index, channel):
            start = (index*outputs+channel)*bits
            first, end = start//8, (start+bits+7)//8
            shift = end*8-start-bits
            return (int.from_bytes(data[first:end], "big") >> shift) & maximum

        def raw(value, office):
            encoded = encode[0]+(value-low)/(high-low)*(encode[1]-encode[0])
            encoded = min(size-1, max(0, encoded))
            first, last = math.floor(encoded), math.ceil(encoded)
            fraction = encoded-first
            result = []
            for channel in range(outputs):
                a, b = sample(first, channel), sample(last, channel)
                normalized = (a+(b-a)*fraction)/maximum
                result.append(decode[2*channel]+normalized*(decode[2*channel+1]-decode[2*channel]))
            return tuple(result)

    elif kind == 2:
        first = _numbers(source.get("/C0", (0,)))
        last = _numbers(source.get("/C1", (1,)), len(first))
        exponent = float(source["/N"])
        if not first or not math.isfinite(exponent):
            raise ValueError("Invalid exponential PDF function")
        if (low < 0 and exponent != int(exponent)) or (low <= 0 <= high and exponent < 0):
            raise ValueError("Undefined exponential PDF function domain")
        outputs = len(first)

        def raw(value, office):
            try:
                power = math.pow(value, exponent)
            except (ValueError, OverflowError) as error:
                raise ValueError("Undefined exponential PDF function result") from error
            return tuple(a+(b-a)*power for a, b in zip(first, last))

    elif kind == 3:
        children = tuple(compile_function(child, depth+1) for child in source["/Functions"])
        if not children or len({child.outputs for child in children}) != 1:
            raise ValueError("Incompatible PDF stitching functions")
        bounds = _numbers(source["/Bounds"], len(children)-1)
        if (any(a >= b for a, b in zip(bounds, bounds[1:])) or
                bounds and (bounds[0] <= low or bounds[-1] > high)):
            raise ValueError("Invalid PDF stitching bounds")
        if high == low and len(children) > 1:
            raise ValueError("Degenerate PDF stitching domain")
        encode = _numbers(source["/Encode"], len(children)*2)
        intervals = (low, *bounds, high)
        outputs = children[0].outputs

        def raw(value, office):
            index = bisect.bisect_right(bounds, value)
            a, b = intervals[index:index+2]
            target = encode[2*index]
            if a != b:
                target += (value-a)/(b-a)*(encode[2*index+1]-target)
            return children[index].color(target, office)

    elif kind == 4:
        if not ranges or not hasattr(source, "get_data"):
            raise ValueError("Calculator PDF function needs stream and Range")
        outputs = len(ranges)
        raw = compile_calculator(source.get_data(), ranges)

    else:
        raise ValueError("Unsupported PDF shading function")
    if ranges and len(ranges) != outputs:
        raise ValueError("PDF function Range dimension mismatch")
    return PdfFunction(domain, outputs, raw, ranges, kind)
