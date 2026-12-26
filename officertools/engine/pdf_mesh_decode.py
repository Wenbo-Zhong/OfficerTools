"""Read PDF mesh streams and retain the source renderer's tessellation order."""
import math
import struct

import fitz


def _float(value):
    try:
        return struct.unpack("f", struct.pack("f", value))[0]
    except OverflowError as error:
        raise ValueError("PDF mesh number exceeds single precision") from error


def _point_transform(matrix):
    """Transform float32 samples in the pinned renderer's operation order.

    Point * matrix depends on the host build's multiply-add contraction.
    Round the y product first, accumulate the x product before rounding
    the dot product, then apply the translation separately.
    """
    a, b, c, d, e, f = map(_float, matrix)

    def transform(x, y):
        return fitz.Point(_float(_float(x*a+_float(y*c))+e),
                          _float(_float(x*b+_float(y*d))+f))

    return transform


def _integer(value):
    number = float(value)
    if not math.isfinite(number) or number != int(number):
        raise ValueError("Invalid PDF mesh integer")
    return int(number)


def _midpoint(first, last):
    return tuple(_float(_float(a+b)*.5) for a, b in zip(first, last))


def _split_curve(points):
    a, b, c, d = points
    ab, bc, cd = _midpoint(a, b), _midpoint(b, c), _midpoint(c, d)
    abc, bcd = _midpoint(ab, bc), _midpoint(bc, cd)
    middle = _midpoint(abc, bcd)
    return (a, ab, abc, middle), (middle, bcd, cd, d)


def _split(poles, colors, vertical):
    curves = poles if vertical else tuple(zip(*poles))
    halves = [_split_curve(curve) for curve in curves]
    first, last = tuple(pair[0] for pair in halves), tuple(pair[1] for pair in halves)
    if not vertical:
        first, last = tuple(zip(*first)), tuple(zip(*last))
    a, b, c, d = colors
    if vertical:
        ab, cd = _midpoint(a, b), _midpoint(c, d)
        return (first, (a, ab, cd, d)), (last, (ab, b, c, cd))
    bc, ad = _midpoint(b, c), _midpoint(a, d)
    return (first, (a, b, bc, ad)), (last, (ad, bc, c, d))


def _interior(a, b, c, d, e, f, g, h):
    result = []
    for i in range(2):
        value = _float(-4*a[i])
        # The pinned source uses fused multiply/add at each accumulation.
        for scale, pair in ((6, (b, c)), (-2, (d, e)), (3, (f, g))):
            value = _float(value+scale*_float(pair[0][i]+pair[1][i]))
        result.append(_float(_float(value-h[i])/9))
    return tuple(result)


def _patch_poles(points, kind):
    poles = [[None]*4 for _ in range(4)]
    order = ((0, 0), (0, 1), (0, 2), (0, 3), (1, 3), (2, 3),
             (3, 3), (3, 2), (3, 1), (3, 0), (2, 0), (1, 0),
             (1, 1), (1, 2), (2, 2), (2, 1))
    for (row, column), point in zip(order, points):
        poles[row][column] = tuple(point)
    if kind == 6:
        for row, column, indices in (
                (1, 1, (0, 1, 11, 3, 9, 8, 4, 6)),
                (1, 2, (3, 2, 4, 0, 6, 7, 11, 9)),
                (2, 1, (9, 8, 10, 6, 0, 1, 5, 3)),
                (2, 2, (6, 7, 5, 9, 3, 2, 10, 0))):
            poles[row][column] = _interior(*(points[i] for i in indices))
    return tuple(tuple(row) for row in poles)


def _tessellate(poles, colors, depth=3, vertical=True):
    first, last = _split(poles, colors, vertical)
    halves = (first, last) if vertical else (last, first)
    for points, samples in halves:
        if depth > 1:
            yield from _tessellate(points, samples, depth-1, vertical)
        elif vertical:
            yield from _tessellate(points, samples, 3, False)
        else:
            corners = (points[0][0], points[0][3], points[3][3], points[3][0])
            vertices = tuple((fitz.Point(point), color) for point, color in zip(corners, samples))
            yield vertices[0], vertices[1], vertices[3]
            yield vertices[3], vertices[2], vertices[1]


def _triangles(shading, matrix):
    """Read the continuous MSB stream and MuPDF's original edge/quad order."""
    kind = _integer(shading["/ShadingType"])
    channels = {"/DeviceRGB": 3, "/DeviceGray": 1, "/DeviceCMYK": 4}.get(str(shading["/ColorSpace"]))
    if not channels:
        raise ValueError("Mesh colors need their original appearance")
    function = "/Function" in shading
    if function:
        channels = 1
    coordinates = _integer(shading["/BitsPerCoordinate"])
    components = _integer(shading["/BitsPerComponent"])
    flags = _integer(shading["/BitsPerFlag"]) if kind in (4, 6, 7) else 0
    if (kind not in (4, 5, 6, 7) or coordinates not in (1, 2, 4, 8, 12, 16, 24, 32)
            or components not in (1, 2, 4, 8, 12, 16)
            or kind in (4, 6, 7) and flags not in (2, 4, 8)):
        raise ValueError("Unsupported PDF mesh bit depth")
    decode = tuple(_float(float(value)) for value in shading["/Decode"])
    if len(decode) != 4+2*channels or not all(map(math.isfinite, decode)):
        raise ValueError("Invalid PDF mesh Decode")
    data, position = shading.get_data(), 0
    transform = _point_transform(matrix)
    if len(data) > 16*1024*1024:
        raise ValueError("PDF mesh stream exceeds editable limit")
    record_bits = flags+coordinates*2+components*channels
    if kind in (6, 7):
        record_bits = flags+coordinates*2*(8 if kind == 6 else 12)+components*channels*2

    def read(bits):
        nonlocal position
        if position+bits > len(data)*8:
            raise ValueError("Truncated PDF mesh")
        first, end = position//8, (position+bits+7)//8
        result = (int.from_bytes(data[first:end], "big") >> (end*8-position-bits)) & ((1 << bits)-1)
        position += bits
        return result

    def sample(bits, low, high):
        scale = _float(1/(_float(2**bits)-1))
        return _float(low+_float(_float(read(bits))*_float(high-low))*scale)

    def point():
        value = transform(sample(coordinates, *decode[:2]), sample(coordinates, *decode[2:4]))
        if not all(map(math.isfinite, value)) or max(map(abs, value)) > 1e7:
            raise ValueError("PDF mesh coordinate out of range")
        return value

    def color():
        value = tuple(sample(components, *decode[4+2*i:6+2*i]) for i in range(channels))
        if not all(map(math.isfinite, value)) or not function and any(not 0 <= c <= 1 for c in value):
            raise ValueError("PDF mesh color out of range")
        return value

    def vertex():
        flag = read(flags) if flags else 0
        return flag, (point(), color())

    def remaining():
        count = len(data)*8-position
        if count >= record_bits:
            return True
        if count > 7 or count and read(count):
            raise ValueError("Truncated PDF mesh record")
        return False

    if kind == 4:
        triangle = None
        while remaining():
            flag, value = vertex()
            if flag == 0:
                triangle = (value, vertex()[1], vertex()[1])
            elif triangle is None or flag not in (1, 2):
                raise ValueError("Invalid PDF mesh edge reuse")
            elif flag == 1:
                triangle = (triangle[1], triangle[2], value)
            else:
                triangle = (triangle[0], triangle[2], value)
            yield triangle
    elif kind == 5:
        width = _integer(shading["/VerticesPerRow"])
        if not 2 <= width <= 4096:
            raise ValueError("Invalid PDF mesh row width")
        previous = None
        while remaining():
            row = [vertex()[1] for _ in range(width)]
            if previous is not None:
                for i in range(width-1):
                    yield previous[i], previous[i+1], row[i]
                    yield row[i], row[i+1], previous[i+1]
            previous = row
    else:
        previous = None
        while remaining():
            flag = read(flags)
            if flag not in (0, 1, 2, 3) or flag and previous is None:
                raise ValueError("Invalid PDF patch edge reuse")
            points, colors = [], []
            if flag:
                old_points, old_colors = previous
                points = [old_points[i % 12] for i in range(flag*3, flag*3+4)]
                colors = [old_colors[flag], old_colors[(flag+1) % 4]]
            points.extend(point() for _ in range((12 if kind == 6 else 16)-len(points)))
            colors.extend(color() for _ in range(4-len(colors)))
            yield from _tessellate(_patch_poles(points, kind), colors)
            previous = points, colors
