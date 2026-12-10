"""Editable PDF meshes, with bounded Gouraud color subdivision."""
import math

import fitz
import pyclipper

from .pdf_path_geometry import SCALE, integers, intersect, polygon_path
from .pdf_functions import compile_function
from .pdf_mesh_decode import _float, _triangles

MAX_PIECES = 32768
COLOR_STEP = 4/255


def _linear_gradient(vertices, polygons, seqno, lookup=None):
    """A rank-one RGB field (and any gray field) is one native Office fill."""
    points, colors = zip(*vertices)
    channel = max(range(len(colors[0])), key=lambda i: max(c[i] for c in colors)-min(c[i] for c in colors))
    first = min(range(3), key=lambda i: colors[i][channel])
    last = max(range(3), key=lambda i: colors[i][channel])
    difference = colors[last][channel]-colors[first][channel]
    if difference <= 1e-8:
        item = polygon_path(polygons, {"seqno": seqno},
                            lookup(colors[0][0]) if lookup else colors[0], 1)
        if item is not None:
            item["_mesh_field"] = tuple((0., 0., round(value, 6)) for value in colors[0])
            item["_mesh_vertices"] = vertices
        return item
    values = [(color[channel]-colors[first][channel])/difference for color in colors]
    if any(abs(color[i]-(colors[first][i]+value*(colors[last][i]-colors[first][i]))) > 1/(255*4)
           for color, value in zip(colors, values) for i in range(len(color))):
        return None
    a, b, c = points
    determinant = (b.x-a.x)*(c.y-a.y)-(c.x-a.x)*(b.y-a.y)
    if abs(determinant) < 1e-10:
        return None
    gx = ((values[1]-values[0])*(c.y-a.y)-(values[2]-values[0])*(b.y-a.y))/determinant
    gy = ((b.x-a.x)*(values[2]-values[0])-(c.x-a.x)*(values[1]-values[0]))/determinant
    item = polygon_path(polygons, {"seqno": seqno},
                        lookup(colors[first][0]) if lookup else colors[first], 1)
    if item is None:
        return None
    bounds = item["rect"]
    samples = [values[0]+gx*(p.x-a.x)+gy*(p.y-a.y)
               for p in (bounds.tl, bounds.tr, bounds.br, bounds.bl)]
    low, high = min(samples), max(samples)
    if high-low <= 1e-10:
        return item
    stops = {0., 1.}
    if lookup:
        stops.update((value-low)/(high-low)
                     for value in ((i/255-colors[first][0])/difference for i in range(256))
                     if low < value < high)
        values_at_stops = [(position, lookup(colors[first][0]+difference*(low+(high-low)*position)))
                           for position in sorted(stops)]
    else:
        stops.update((value-low)/(high-low) for value in (0, 1) if low < value < high)
        values_at_stops = [
            (position, tuple(x+(y-x)*min(1, max(0, low+(high-low)*position))
                             for x, y in zip(colors[first], colors[last])))
            for position in sorted(stops)]
    item["gradient"] = {
        "angle": math.degrees(math.atan2(gy, gx)),
        "stops": values_at_stops}
    base = values[0]-gx*a.x-gy*a.y
    item["_mesh_field"] = tuple(
        (round(gx*(y-x), 8), round(gy*(y-x), 8), round(x+base*(y-x), 6))
        for x, y in zip(colors[first], colors[last]))
    item["_mesh_vertices"] = vertices
    return item


def _merge_gradients(result, footprints, area, seqno, lookup=None):
    """Remove shared antialiased edges only when mesh interiors are disjoint."""
    union = pyclipper.SimplifyPolygons(footprints, pyclipper.PFT_NONZERO)
    disjoint = area <= abs(sum(pyclipper.Area(p) for p in union))+1
    groups, merged = {}, []
    for item in result:
        field = item.pop("_mesh_field", None)
        vertices = item.pop("_mesh_vertices", None)
        if not disjoint or field is None:
            merged.append(item)
            continue
        if field not in groups:
            groups[field] = (len(merged), vertices, [])
            merged.append(item)
        _, _, polygons = groups[field]
        # Polygon commands already carry the clipped, possibly holed footprint.
        from .pdf_path_geometry import filled
        polygons.extend(filled(item["commands"]))
    for index, vertices, polygons in groups.values():
        polygons = pyclipper.SimplifyPolygons(polygons, pyclipper.PFT_NONZERO)
        item = _linear_gradient(vertices, polygons, seqno, lookup)
        item.pop("_mesh_field", None)
        item.pop("_mesh_vertices", None)
        merged[index] = item
    return merged


def _function_lookup(shading, reference, space):
    """Use the source renderer's post-interpolation table for scalar meshes."""
    from .pdf_shading import _color_samples, _source_samples
    source = shading["/Function"].get_object()
    functions = tuple(compile_function(item) for item in source) if isinstance(source, list) else (compile_function(source),)
    channels = {"/DeviceRGB": 3, "/DeviceGray": 1, "/DeviceCMYK": 4}[space]
    if (sum(item.outputs for item in functions) != channels
            or isinstance(source, list) and any(item.outputs != 1 for item in functions)):
        raise ValueError("Mesh function color component count mismatch")
    low, high = map(_float, shading["/Decode"][4:6])
    if not math.isfinite(low) or not math.isfinite(high) or high == low:
        raise ValueError("Degenerate mesh function Decode")
    for i in range(256):
        for function in functions:
            function.color(low+(high-low)*i/255, office=True)
    samples = _source_samples(reference, channels, kinds=(4, 5, 6, 7))
    samples = _color_samples(samples, space)
    if any(max(abs(a-b) for a, b in zip(first, last)) > 8/255+1e-9
           for first, last in zip(samples, samples[1:])):
        raise ValueError("Mesh function lookup changes too fast for a native gradient")

    def lookup(value):
        position = min(1, max(0, value))*255
        first, last = math.floor(position), math.ceil(position)
        return tuple(a+(b-a)*(position-first) for a, b in zip(samples[first], samples[last]))
    return lookup, low, high


def editable_mesh(shading, matrix, clips, seqno, opacity, reference=None):
    if opacity != 1:
        raise ValueError("Translucent mesh subdivision needs an isolated group")
    if "/BBox" in shading:
        bounds = fitz.Rect(*map(float, shading["/BBox"]))
        clips = clips+[[integers([p*matrix for p in (bounds.tl, bounds.tr, bounds.br, bounds.bl)])]]
    space = str(shading["/ColorSpace"])
    lookup, domain = None, None
    if "/Function" in shading:
        lookup, low, high = _function_lookup(shading, reference, space)
        domain = low, high
    return _editable_triangles(_triangles(shading, matrix), clips, seqno, space, lookup, domain)


def _editable_triangles(triangles, clips, seqno, space, lookup=None, domain=None):
    """Share bounded native fills and clipping between meshes and radial cones."""
    result, footprints, area = [], [], 0
    if lookup is None and space != "/DeviceRGB":
        source_space = {"/DeviceGray": fitz.mupdf.fz_device_gray,
                        "/DeviceCMYK": fitz.mupdf.fz_device_cmyk}.get(space)
        if source_space is None:
            raise ValueError("Unsupported PDF mesh colorspace")
        source_space = source_space()
        destination, intermediate = fitz.mupdf.fz_device_rgb(), fitz.mupdf.FzColorspace()
        params = fitz.mupdf.FzColorParams(fitz.mupdf.fz_default_color_params)
        converted = {}
    for number, triangle in enumerate(triangles):
        if number >= MAX_PIECES:
            raise ValueError("PDF mesh exceeds source triangle limit")
        outline = integers([value[0] for value in triangle])
        if abs(pyclipper.Area(outline)) < 1:
            continue
        if not pyclipper.Orientation(outline):
            outline.reverse()
        polygons = intersect([outline], clips)
        if not polygons:
            continue
        footprints.extend(polygons)
        area += abs(sum(pyclipper.Area(p) for p in polygons))
        if domain is not None:
            low, high = domain
            triangle = tuple((point, (_float(_float(color[0]-low)/_float(high-low)),))
                             for point, color in triangle)
        elif lookup is None and space != "/DeviceRGB":
            values = []
            for point, color in triangle:
                if color not in converted:
                    converted[color] = fitz.mupdf.fz_convert_color(
                        source_space, color, destination, intermediate, params)[:3]
                values.append((point, converted[color]))
            triangle = tuple(values)
        item = _linear_gradient(triangle, polygons, seqno, lookup)
        if item is not None:
            result.append(item)
        else:
            pending = [triangle]
            while pending:
                vertices = pending.pop()
                colors = [value[1] for value in vertices]
                if max(max(c[i] for c in colors)-min(c[i] for c in colors)
                       for i in range(len(colors[0]))) > COLOR_STEP:
                    a, b, c = vertices
                    def midpoint(x, y):
                        return (x[0]+y[0])/2, tuple((u+v)/2 for u, v in zip(x[1], y[1]))
                    ab, bc, ca = midpoint(a, b), midpoint(b, c), midpoint(c, a)
                    pending.extend([(a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca)])
                else:
                    # Opaque subtriangles overlap by 0.1 pt to prevent Office
                    # antialiasing cracks, then clip to the original triangle.
                    points = integers([value[0] for value in vertices])
                    offset = pyclipper.PyclipperOffset()
                    offset.AddPath(points, pyclipper.JT_MITER, pyclipper.ET_CLOSEDPOLYGON)
                    pieces = intersect(offset.Execute(.1*SCALE), clips+[[outline]])
                    color = tuple(sum(c[i] for c in colors)/3 for i in range(len(colors[0])))
                    item = polygon_path(pieces, {"seqno": seqno}, color, 1)
                    if item is not None:
                        result.append(item)
                if len(result)+len(pending) > MAX_PIECES:
                    raise ValueError("PDF mesh exceeds editable shape limit")
        if len(result) > MAX_PIECES:
            raise ValueError("PDF mesh exceeds editable shape limit")
    return _merge_gradients(result, footprints, area, seqno, lookup)
