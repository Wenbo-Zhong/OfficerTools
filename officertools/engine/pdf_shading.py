"""Native axial Office gradients and vector bands for radial PDF shadings."""
import io
import math

import fitz
from pypdf import PdfReader
from pypdf.generic import ContentStream

from .pdf_functions import compile_function
from .pdf_groups import splittable_group
from .pdf_path_geometry import filled, integers, intersect, polygon_path


class _NeedsAppearance(ValueError):
    """A supported function whose sampled colors Office cannot safely retain."""


def _boolean(value):
    # pypdf's BooleanObject(False) is a truthy Python object.
    return bool(getattr(value, "value", value))


def _source_samples(reference, channels, kinds=(2, 3)):
    """Copy the pinned renderer's lookup while its owning shade is alive."""
    document, source = reference
    try:
        shade = fitz.mupdf.pdf_load_shading(document, source)
        raw = shade.m_internal
        # One-input shadings contain 256 entries and a final alpha component.
        # Check the layout before indexing the native float buffer.
        if raw.type not in kinds or raw.function_stride != channels+1 or raw.function is None:
            raise ValueError("Unexpected source shading lookup")
        samples = tuple(tuple(fitz.mupdf.floats_getitem(raw.function, i*(channels+1)+c)
                              for c in range(channels+1)) for i in range(256))
        if any(not all(map(math.isfinite, sample)) or sample[-1] != 1 for sample in samples):
            raise ValueError("Invalid source shading lookup")
        return tuple(sample[:-1] for sample in samples)
    except (fitz.mupdf.FzErrorBase, ValueError) as error:
        raise _NeedsAppearance("无法读取源渐变颜色表，保留该对象的原始外观") from error


def _color_samples(samples, space, target_space="/DeviceRGB", *, intermediate=False):
    """Convert source lookup entries before interpolation, as MuPDF does."""
    factories = {"/DeviceGray": fitz.mupdf.fz_device_gray,
                 "/DeviceRGB": fitz.mupdf.fz_device_rgb,
                 "/DeviceCMYK": fitz.mupdf.fz_device_cmyk}
    if (space not in factories or target_space not in factories or
            not intermediate and target_space not in ("/DeviceRGB", "/DeviceGray")):
        raise ValueError("Unsupported shading colorspace")
    if space == target_space:
        return samples
    source, destination = factories[space](), factories[target_space]()
    intermediate = fitz.mupdf.FzColorspace()
    params = fitz.mupdf.FzColorParams(fitz.mupdf.fz_default_color_params)
    channels = {"/DeviceRGB": 3, "/DeviceGray": 1, "/DeviceCMYK": 4}[target_space]
    return tuple(tuple(fitz.mupdf.fz_convert_color(source, color, destination, intermediate, params)[:channels])
                 for color in samples)


def _shading_color(shading, reference, target_space="/DeviceRGB", intermediate_space=None):
    source = shading["/Function"].get_object()
    functions = tuple(compile_function(f) for f in source) if isinstance(source, list) else (compile_function(source),)
    domain = list(map(float, shading.get("/Domain", [0, 1])))
    channels = {"/DeviceRGB": 3, "/DeviceGray": 1, "/DeviceCMYK": 4}.get(str(shading["/ColorSpace"]))
    if (len(domain) != 2 or domain[0] >= domain[1] or not all(map(math.isfinite, domain)) or
            sum(f.outputs for f in functions) != channels or
            isinstance(source, list) and any(f.outputs != 1 for f in functions)):
        raise ValueError("Shading color component count mismatch")

    def evaluate(value):
        parameter = domain[0]+(domain[1]-domain[0])*value
        return tuple(component for f in functions for component in f.color(parameter, office=True))
    # Validate bounded standard syntax and supported semantics first. Source
    # appearances use the renderer's actual lookup, including its numeric
    # lexer, float operations and branches; a double-precision re-evaluation
    # at i/255 can give entirely different colors for valid large numbers.
    for i in range(256):
        evaluate(i/255)
    samples = _source_samples(reference, channels)
    for a, b in zip(samples, samples[1:]):
        delta = tuple(abs(x-y) for x, y in zip(a, b))
        change = max(delta[i]+delta[3] for i in range(3)) if channels == 4 else max(delta)
        if change > 8/255+1e-9:
            # Smooth native gradients and radial bands cannot preserve large
            # jumps in this discrete lookup. Only this paint becomes an image.
            raise _NeedsAppearance("渐变颜色变化过快，Office 色点或色带无法保留源渲染外观")
    source_space = str(shading["/ColorSpace"])
    if intermediate_space is not None:
        samples = _color_samples(samples, source_space, intermediate_space, intermediate=True)
        source_space = intermediate_space
    samples = _color_samples(samples, source_space, target_space)
    if target_space == "/DeviceGray" and any(
            abs(a[0]-b[0]) > 8/255+1e-9 for a, b in zip(samples, samples[1:])):
        raise _NeedsAppearance("蒙版灰度变化过快，Office 透明度色点无法保留源渲染外观")

    def color(value):
        position = min(1, max(0, value))*255
        first, last = math.floor(position), math.ceil(position)
        fraction = position-first
        return tuple(a+(b-a)*fraction for a, b in zip(samples[first], samples[last]))
    return color


def _axial(shading, matrix, clips, seqno, opacity, page_rect, color):
    """Keep one native fill in page coordinates, including affine transforms.

    A PDF affine transform changes the scalar color field by the inverse
    transpose, rather than simply rotating its original axis. Native gradient
    stops span the projection of the shape's bounding box onto that direction.
    """
    coordinates = list(map(float, shading["/Coords"]))
    start, end = fitz.Point(*coordinates[:2]), fitz.Point(*coordinates[2:])
    vector = end-start
    length = abs(vector)
    if length <= 1e-9 or abs(matrix.a*matrix.d-matrix.b*matrix.c) <= 1e-12:
        raise ValueError("Degenerate axial shading")
    direction, normal, inverse = vector/length, fitz.Point(-vector.y/length, vector.x/length), ~matrix
    corners = [p*inverse for p in (page_rect.tl, page_rect.tr, page_rect.br, page_rect.bl)]
    project = lambda p, axis: (p-start).x*axis.x+(p-start).y*axis.y
    across, side = [project(p, direction) for p in corners], [project(p, normal) for p in corners]
    extend = [_boolean(value) for value in shading.get("/Extend", [False, False])]
    left = min(across)-1 if extend[0] else 0
    right = max(across)+1 if extend[1] else length
    if right <= left:
        return []
    points = [start+direction*x+normal*y for x, y in
              ((left, min(side)-1), (right, min(side)-1), (right, max(side)+1), (left, max(side)+1))]
    polygons = intersect([integers([p*matrix for p in points])], clips)
    if not polygons:
        return []
    gx, gy = inverse.a*direction.x+inverse.b*direction.y, inverse.c*direction.x+inverse.d*direction.y
    angle = math.degrees(math.atan2(gy, gx))
    item = polygon_path(polygons, {"seqno": seqno}, color(0), opacity)
    if not item:
        return []
    # Stops include both PDF endpoint positions, even when the shape extends
    # beyond them. A native fill avoids overlapping translucent band seams.
    bounds = item["rect"]
    parameters = [project(p*inverse, direction)/length for p in (bounds.tl, bounds.tr, bounds.br, bounds.bl)]
    low, high = min(parameters), max(parameters)
    if high-low <= 1e-12:
        raise ValueError("Degenerate gradient bounds")
    positions = {0., 1.}
    for value in (i/255 for i in range(256)):
        position = (value-low)/(high-low)
        if 0 < position < 1:
            positions.add(position)
    colors = [(position, color(low+(high-low)*position)) for position in sorted(positions)]
    item["gradient"] = {"stops": colors, "angle": angle}
    return [item]


def _color(function, value):
    return compile_function(function)(value)


def _bands(shading, matrix, clips, seqno, opacity, page_rect, reference, target_space="/DeviceRGB",
           intermediate_space=None):
    kind = int(shading["/ShadingType"])
    if kind in (4, 5, 6, 7):
        from .pdf_mesh import editable_mesh
        return editable_mesh(shading, matrix, clips, seqno, opacity, reference)
    space = shading["/ColorSpace"]
    channels = {"/DeviceRGB": 3, "/DeviceGray": 1, "/DeviceCMYK": 4}.get(str(space))
    if not channels or kind not in (2, 3):
        raise ValueError("Unsupported shading")
    if "/Background" in shading:
        raise ValueError("Shading background needs separate paint")
    if "/BBox" in shading:
        bounds = fitz.Rect(*map(float, shading["/BBox"]))
        if not all(map(math.isfinite, bounds)) or bounds.is_empty:
            raise ValueError("Invalid shading bounds")
        clips = clips+[[integers([p*matrix for p in (bounds.tl, bounds.tr, bounds.br, bounds.bl)])]]
    color = _shading_color(shading, reference, target_space, intermediate_space)
    if kind == 2:
        return _axial(shading, matrix, clips, seqno, opacity, page_rect, color)
    if opacity != 1:
        raise ValueError("Translucent radial bands need an isolated compositing group")
    coordinates = list(map(float, shading["/Coords"]))
    extend = [_boolean(value) for value in shading.get("/Extend", [False, False])]
    inverse = ~matrix
    corners = [p*inverse for p in (page_rect.tl, page_rect.tr, page_rect.br, page_rect.bl)]
    x0, y0, r0, x1, y1, r1 = coordinates
    reverse = r1 < r0
    if reverse:
        x0, y0, r0, x1, y1, r1 = x1, y1, r1, x0, y0, r0
        extend.reverse()
    center, delta, growth = fitz.Point(x0, y0), fitz.Point(x1-x0, y1-y0), r1-r0
    if min(r0, r1) < 0:
        raise ValueError("Invalid radial radius")
    if growth <= abs(delta)+1e-6:
        from .pdf_mesh import _editable_triangles
        from .pdf_radial import _radial_triangles
        return _editable_triangles(_radial_triangles(shading, matrix), clips, seqno,
                                   "/DeviceRGB", color)
    parameters = [i/256 for i in range(257)]
    if extend[0] and r0 > 0:
        parameters.insert(0, -r0/growth)
    maximum = max(abs(p-center) for p in corners)+1
    if extend[1]:
        # For nested eccentric circles, r(t)-|c(t)-c(0)| bounds
        # the inscribed disk and eventually covers the whole page.
        parameters.append(max(1, (maximum-r0)/(growth-abs(delta))))
    overlap = 1/(growth*max(.01, min(math.hypot(matrix.a, matrix.b), math.hypot(matrix.c, matrix.d))))
    strips = []
    for index, (a, b) in enumerate(zip(parameters, parameters[1:])):
        inner = max(-r0/growth, a-overlap) if index else a
        outer = b+overlap if index < len(parameters)-2 else b
        inner_center, outer_center = center+delta*inner, center+delta*outer
        inner_radius, outer_radius = max(0, r0+growth*inner), max(0, r0+growth*outer)
        # Sagitta bounded in page points, including anisotropic transforms.
        radius = outer_radius*max(math.hypot(matrix.a, matrix.b), math.hypot(matrix.c, matrix.d))
        count = max(24, min(4096, math.ceil(math.pi/math.acos(max(-1, 1-.04/max(.04, radius))))))
        ring = [integers([(outer_center+fitz.Point(outer_radius*math.cos(t*2*math.pi/count),
                                                 outer_radius*math.sin(t*2*math.pi/count)))*matrix for t in range(count)])]
        if inner_radius > 0:
            ring.append(integers([(inner_center+fitz.Point(inner_radius*math.cos(t*2*math.pi/count),
                                                          inner_radius*math.sin(t*2*math.pi/count)))*matrix for t in reversed(range(count))]))
        value = min(1, max(0, (a+b)/2))
        strips.append((ring, 1-value if reverse else value))
    result = []
    strips.reverse()  # Inner bands cover outward overlap, preserving the focal color.
    for polygons, t in strips:
        item = polygon_path(intersect(polygons, clips), {"seqno": seqno}, color(t), opacity)
        if item:
            result.append(item)
    return result


def editable_shadings(page, target_space="/DeviceRGB", intermediate_space=None):
    """Walk real PDF resources/CTMs/clip states, including nested Form XObjects."""
    page._office_shading_reason = ""
    sequence = [i for i, (kind, _) in enumerate(page.get_bboxlog()) if kind == "fill-shade"]
    if not sequence:
        return []
    document = page.parent
    reader = PdfReader(io.BytesIO(document.tobytes()))
    source = reader.pages[page.number]
    native = fitz.mupdf.pdf_document_from_fz_document(document.this)
    native_page = fitz.mupdf.pdf_lookup_page_obj(native, page.number)
    native_resources = fitz.mupdf.pdf_dict_get_inheritable(native_page, fitz.mupdf.pdf_new_name("Resources"))
    page_clip = [integers([page.rect.tl, page.rect.tr, page.rect.br, page.rect.bl])]
    result, cursor = [], 0

    def walk(stream, resources, native_resources, matrix, clips, opacity=1, depth=0):
        nonlocal cursor
        if depth > 32:
            raise ValueError("Recursive PDF Form")
        stack, commands, pending_clip, last = [], [], None, None
        for operands, operator in ContentStream(stream, reader).operations:
            if operator == b"q":
                stack.append((matrix, clips, opacity))
            elif operator == b"Q":
                matrix, clips, opacity = stack.pop()
            elif operator == b"cm":
                matrix = fitz.Matrix(*map(float, operands))*matrix
            elif operator == b"gs":
                state = resources["/ExtGState"][operands[0]].get_object()
                if state.get("/BM", "/Normal") != "/Normal" or state.get("/SMask", "/None") != "/None":
                    raise ValueError("Blended or masked shading")
                opacity = float(state.get("/ca", opacity))
            elif operator == b"Tr" and int(operands[0]) >= 4:
                raise ValueError("Text clipping")
            elif operator in (b"m", b"l"):
                last = fitz.Point(*map(float, operands))*matrix
                commands.append(("m" if operator == b"m" else "l", [last]))
            elif operator in (b"c", b"v", b"y"):
                points = [fitz.Point(*map(float, operands[i:i+2]))*matrix for i in range(0, len(operands), 2)]
                if operator == b"v":
                    points.insert(0, last)
                elif operator == b"y":
                    points.append(points[-1])
                commands.append(("c", points))
                last = points[-1]
            elif operator == b"re":
                x, y, w, h = map(float, operands)
                points = [fitz.Point(a, b)*matrix for a, b in ((x, y), (x+w, y), (x+w, y+h), (x, y+h))]
                commands.extend([("m", points[:1]), *[("l", [p]) for p in points[1:]], ("z", [])])
                last = points[0]
            elif operator == b"h":
                commands.append(("z", []))
            elif operator in (b"W", b"W*"):
                pending_clip = operator == b"W*"
            elif operator in (b"n", b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"):
                if pending_clip is not None:
                    clips = clips+[filled(commands, pending_clip)]
                commands, pending_clip, last = [], None, None
            elif operator == b"Do":
                form = resources["/XObject"][operands[0]].get_object()
                if form["/Subtype"] == "/Form":
                    group = form.get("/Group")
                    if group and not splittable_group(
                            form, form.get("/Resources", resources), reader, {"/ca": opacity}, depth+1):
                        raise ValueError("Isolated Form shading")
                    transform = fitz.Matrix(*map(float, form.get("/Matrix", [1, 0, 0, 1, 0, 0])))*matrix
                    bounds = fitz.Rect(*map(float, form["/BBox"]))
                    clip = integers([p*transform for p in (bounds.tl, bounds.tr, bounds.br, bounds.bl)])
                    native_form = fitz.mupdf.pdf_dict_gets(
                        fitz.mupdf.pdf_dict_gets(native_resources, "XObject"), str(operands[0])[1:])
                    form_resources = (fitz.mupdf.pdf_dict_gets(native_form, "Resources")
                                      if "/Resources" in form else native_resources)
                    walk(form, form.get("/Resources", resources), form_resources,
                         transform, clips+[ [clip] ], opacity, depth+1)
            elif operator == b"sh":
                if cursor >= len(sequence):
                    raise ValueError("Shading paint order mismatch")
                native_shading = fitz.mupdf.pdf_dict_gets(
                    fitz.mupdf.pdf_dict_gets(native_resources, "Shading"), str(operands[0])[1:])
                result.extend(_bands(resources["/Shading"][operands[0]].get_object(),
                                     matrix, clips, sequence[cursor], opacity, page.rect,
                                     (native, native_shading), target_space, intermediate_space))
                cursor += 1
    try:
        walk(source.get_contents(), source["/Resources"], native_resources, page.transformation_matrix, [page_clip])
        return result if cursor == len(sequence) else None
    except (ValueError, KeyError, IndexError, TypeError, ZeroDivisionError, fitz.mupdf.FzErrorBase) as error:
        if isinstance(error, _NeedsAppearance):
            page._office_shading_reason = str(error)
        return None
    finally:
        # Recursive closure holds the native PDF (and the Windows file lock).
        # Release it on both success and fallback, without waiting for cyclic GC.
        del walk
