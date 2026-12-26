"""Source-order radial shading triangles for non-nested circles and cones."""
import math

import fitz

from .pdf_mesh_decode import _float, _point_transform


def _annulus(matrix, first, r0, c0, last, r1, c1, count):
    theta = _float(math.atan2(_float(last[1]-first[1]), _float(last[0]-first[0])))
    step = _float(fitz.mupdf.FZ_PI/count)
    transform = _point_transform(matrix)

    def vertex(center, radius, angle, color):
        point = transform(_float(center[0]+_float(math.cos(angle))*radius),
                          _float(center[1]+_float(math.sin(angle))*radius))
        return point, (color,)

    a = 0.
    for index in range(1, count+1):
        b = _float(index*step)
        for sign in (1, -1):
            t0 = vertex(first, r0, _float(theta+sign*a), c0)
            t1 = vertex(first, r0, _float(theta+sign*b), c0)
            t2 = vertex(last, r1, _float(theta+sign*a), c1)
            t3 = vertex(last, r1, _float(theta+sign*b), c1)
            yield t0, t2, t1
            yield t1, t3, t2
        a = b


def _radial_triangles(shading, matrix):
    coordinates = tuple(_float(float(value)) for value in shading["/Coords"])
    if (len(coordinates) != 6 or not all(map(math.isfinite, coordinates))
            or max(map(abs, coordinates)) > 1e7 or min(coordinates[2], coordinates[5]) < 0):
        raise ValueError("Invalid PDF radial coordinates")
    p0, r0, p1, r1 = coordinates[:2], coordinates[2], coordinates[3:5], coordinates[5]
    expansion = fitz.mupdf.fz_matrix_expansion(fitz.mupdf.FzMatrix(*matrix))
    if not math.isfinite(expansion) or expansion <= 1e-12:
        raise ValueError("Degenerate PDF radial matrix")
    count = max(3, min(1024, int(4*_float(math.sqrt(_float(expansion*max(r0, r1)))))))
    extend = [bool(getattr(value, "value", value)) for value in shading.get("/Extend", [False, False])]
    if len(extend) != 2:
        raise ValueError("Invalid PDF radial Extend")

    def endpoint(first, radius, last, other, ratio):
        point = tuple(_float(a+_float(b-a)*ratio) for a, b in zip(first, last))
        return point, _float(radius+_float(other-radius)*ratio)

    if extend[0]:
        ratio = _float(r0/_float(r0-r1)) if r0 < r1 else -32000.
        point, radius = endpoint(p0, r0, p1, r1, ratio)
        yield from _annulus(matrix, point, radius, 0., p0, r0, 0., count)
    yield from _annulus(matrix, p0, r0, 0., p1, r1, 1., count)
    if extend[1]:
        ratio = _float(r1/_float(r1-r0)) if r0 > r1 else -32000.
        point, radius = endpoint(p1, r1, p0, r0, ratio)
        yield from _annulus(matrix, p1, r1, 1., point, radius, 1., count)
