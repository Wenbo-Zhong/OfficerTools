"""Retain bounded PDF masks as native Office alpha fills."""
import math

import fitz
import pyclipper
from pypdf.generic import ContentStream

from .pdf_groups import DEFAULT_COLOR_SPACES, UNIFORM_COLOR_SPACES
from .pdf_path_geometry import contained, converted, filled, intersect
from .pdf_shapes import editable_paths, path_commands
from .pdf_mask_transfer import transfer_table, transferred


def _boolean(value):
    return bool(getattr(value, "value", value))


def _black_backdrop(mask, space):
    """CMYK zero components are white; require native zero luminosity."""
    if str(mask.get("/S")) == "/Alpha":
        return True  # PDF BC supplies color for luminosity only.
    values = tuple(float(value) for value in mask.get("/BC", []))
    if str(mask.get("/S")) == "/Luminosity" and space == "/DeviceCMYK":
        if len(values) != 4 or any(not math.isfinite(v) or not 0 <= v <= 1 for v in values):
            return False
        from .pdf_shading import _color_samples
        return _color_samples((values,), space, "/DeviceGray") == ((0.0,),)
    return not any(value != 0 for value in values)


def _default_colors(resources):
    if hasattr(resources, "get_object"):
        resources = resources.get_object()
    if not isinstance(resources, dict):
        raise ValueError("非法 PDF 蒙版资源")
    colors = resources.get("/ColorSpace", {})
    if hasattr(colors, "get_object"):
        colors = colors.get_object()
    if not isinstance(colors, dict):
        raise ValueError("非法 PDF 蒙版色彩空间")
    return any(key in colors for key in DEFAULT_COLOR_SPACES)


def _remap_gradient(mask, bounds, color, opacity, table=None, mask_opacity=1):
    """Keep the same scalar alpha field when clipping changes shape bounds."""
    gradient, old = mask["gradient"], mask["rect"]
    angle = math.radians(gradient["angle"])
    direction = fitz.Point(math.cos(angle), math.sin(angle))

    def interval(rect):
        values = [p.x*direction.x+p.y*direction.y for p in (rect.tl, rect.tr, rect.br, rect.bl)]
        return min(values), max(values)

    low, high = interval(old)
    start, end = interval(bounds)
    if min(high-low, end-start) <= 1e-9:
        raise ValueError("Degenerate mask gradient")
    stops = [(low+(high-low)*position, components[0]) for position, components in gradient["stops"]]

    def alpha(value):
        if value <= stops[0][0]:
            return stops[0][1]
        for (a, ca), (b, cb) in zip(stops, stops[1:]):
            if value <= b:
                return ca+(cb-ca)*(value-a)/(b-a)
        return stops[-1][1]

    positions = [start, *[value for value, _ in stops if start < value < end], end]
    values = [max(0, min(1, alpha(value))) for value in positions]
    if table is not None:
        values = [transferred(value*mask_opacity, table) for value in values]
        if any(abs(a-b) > 8/255+1e-9 for a, b in zip(values, values[1:])):
            raise ValueError("Composed mask gradient changes too quickly")
    return {"angle": gradient["angle"],
            "stops": [((value-start)/(end-start), color) for value in positions],
            "opacities": [value*opacity for value in values]}


def _gray_mask_fields(current, ops):
    """Derive coverage from PDF gray, not from ICC-converted display RGB."""
    from .pdf_group_composite import editable_group_regions

    gray = None
    levels, saved = [], []
    for args, op in ops:
        if op == b"q":
            saved.append(gray)
        elif op == b"Q":
            gray = saved.pop()
        elif op == b"g":
            gray = float(args[0])
        elif op in (b"f", b"F", b"f*"):
            if gray is None or not 0 < gray <= 1:
                return None
            levels.append(gray)
    if saved or not 1 <= len(levels) <= 32:
        return None
    # Retain the existing overlap partitioner only for white rectangles.
    # The ordinary alpha of mixed grays is not their resulting luminosity.
    if (all(level == 1 for level in levels)
            and all(op in (b"q", b"Q", b"gs", b"g", b"re", b"f") for _, op in ops)):
        return editable_group_regions(current)
    paths = editable_paths(current, image_clips=True)
    if not paths or len(paths) != len(levels):
        return None
    result, previous = [], []
    for path, level in zip(paths, levels):
        if path.get("type") != "f" or not 0 < path["fill_opacity"] <= 1:
            return None
        # Disjoint supports on a black backdrop have luminosity gray * ca.
        # Use actual clipped contours: two bounding boxes may overlap even
        # when a later fill is wholly contained in a hole of the first.
        polygons = filled(path_commands(path), path.get("even_odd", False))
        if not polygons or (previous and intersect(polygons, [previous])):
            return None
        previous.extend(polygons)
        if sum(map(len, previous)) > 65536:
            return None
        result.append(dict(path, fill_opacity=level*path["fill_opacity"]))
    return result


def _solid_mask_regions(tree, paint, form, current, mode, table):
    """Partition a bounded union of constant alpha paints before clipping.

    Alpha is independent of the Device color components. With a black
    luminosity backdrop and white paints the coverage is also the luminosity.
    Other gray levels require independent, non-overlapping support.
    """
    from .pdf_backdrop import native_region_colors
    from .pdf_group_composite import editable_group_regions

    resources = form.get("/Resources", paint.mask_resources)
    if (resources is None or paint.mask_alpha != 1
            or table is not None and table[0] != 0):
        return None
    resources = resources.get_object()
    ops = ContentStream(form, tree.reader).operations
    if len(ops) > 1024:
        return None
    # These are solid path fills and clips only. Strokes, external objects,
    # nested masks, patterns and non-normal blending keep their appearance.
    arity = {b"q": 0, b"Q": 0, b"gs": 1, b"g": 1, b"re": 4, b"f": 0,
             b"cm": 6, b"m": 2, b"l": 2, b"h": 0, b"c": 6, b"v": 4, b"y": 4,
             b"f*": 0, b"F": 0, b"W": 0, b"W*": 0, b"n": 0}
    if mode == "/Alpha":
        arity.update({b"rg": 3, b"k": 4})
    for args, op in ops:
        if arity.get(op) != len(args):
            return None
        if op == b"gs":
            gs = resources["/ExtGState"][args[0]].get_object()
            if any(key not in ("/Type", "/ca") for key in gs) or not 0 < float(gs.get("/ca", 1)) <= 1:
                return None
        elif op in (b"g", b"rg", b"k"):
            if any(not 0 <= float(c) <= 1 for c in args):
                return None
        elif any(not math.isfinite(float(value)) for value in args):
            return None

    fields = editable_group_regions(current) if mode == "/Alpha" else _gray_mask_fields(current, ops)
    if not fields:
        return None
    with tree.isolated(paint.number, remove_mask=True) as unmasked:
        paths = editable_paths(unmasked[0], image_clips=True)
    if not paths or len(paths) != 1 or paths[0].get("type") != "f":
        return None
    source = paths[0]
    commands = path_commands(source)
    result = []
    for field in fields:
        # Apply the transfer once to the completed coverage of each region.
        # Applying it to each input paint would change the overlap.
        coverage = (transferred(field["fill_opacity"], table) if table is not None
                    else int(field["fill_opacity"]*255)/255)
        footprint = filled(path_commands(field), field.get("even_odd", False))
        for item in converted(source, commands, [footprint]):
            item["fill_opacity"] *= coverage
            result.append(item)
    if not result:
        return None
    with tree.isolated(paint.number) as masked:
        return native_region_colors(masked[0], result, verify_fill=True)


def _stacked_axial(tree, paint, form, current, count):
    """Compose aligned luminosity fields at their shared native stop positions."""
    from .pdf_shading import editable_shadings

    resources = form.get("/Resources", paint.mask_resources)
    if count != 2 or paint.mask_alpha != 1 or not resources:
        return None
    resources = resources.get_object()
    operations = ContentStream(form, tree.reader).operations
    if len(operations) > 64:
        return None
    axis = None
    shadings = 0
    for args, op in operations:
        if op == b"gs" and len(args) == 1:
            state = resources["/ExtGState"][args[0]].get_object()
            if (any(key not in ("/Type", "/ca") for key in state)
                    or not 0 < float(state.get("/ca", 1)) <= 1):
                return None
        elif op == b"sh" and len(args) == 1:
            shadings += 1
            shading = resources["/Shading"][args[0]].get_object()
            if (shading.get("/ShadingType") != 2 or shading.get("/ColorSpace") != "/DeviceGray"
                    or "/BBox" in shading or "/Background" in shading
                    or tuple(map(_boolean, shading.get("/Extend", ()))) != (True, True)):
                return None
            coords = tuple(map(float, shading["/Coords"]))
            if len(coords) != 4 or not all(map(math.isfinite, coords)) or axis not in (None, coords):
                return None
            axis = coords
        elif op not in (b"q", b"Q") or args:
            return None
    if shadings != count:
        return None
    fields = editable_shadings(current, target_space="/DeviceGray", intermediate_space="/DeviceGray")
    if not fields or len(fields) != count:
        return None
    first = fields[0]
    gradient = first["gradient"]
    # Round-trips of angled fields or two translucent paints exceeded
    # our interior tolerance. Check the transformed direction, not /Coords.
    if gradient["angle"] != 0 or not any(field["fill_opacity"] == 1 for field in fields):
        return None
    positions = [x for x, _ in gradient["stops"]]
    # Require the gradient to span the complete mask before source clipping.
    # A short extended axis would pack many stops into a narrow interval.
    if len(positions) != 256 or any(abs(x-i/255) > 1e-7 for i, x in enumerate(positions)):
        return None
    # A black backdrop starts at zero luminance. Each constant-opacity
    # paint contributes gray * alpha over the preceding result. Because
    # positions match, interpolating after composition is piecewise exact.
    values = [0.] * len(positions)
    for field in fields:
        ramp = field["gradient"]
        alpha = field["fill_opacity"]
        if (field["commands"] != first["commands"] or ramp["angle"] != gradient["angle"]
                or [x for x, _ in ramp["stops"]] != positions or not 0 < alpha <= 1):
            return None
        for i, (_, (gray,)) in enumerate(ramp["stops"]):
            if not 0 <= gray <= 1:
                return None
            values[i] += alpha * (gray - values[i])
    # Low-coverage tails in a partial overlap exceeded the PPTX error
    # bound. Reject those and ramps steeper than one gray level per sample.
    if ((fields[-1]["fill_opacity"] != 1 and min(values) < .2)
            or any(abs(a-b) > 1/255 + 1e-7 for a, b in zip(values, values[1:]))):
        return None
    stops = [(x, (gray,)) for x, gray in zip(positions, values)]
    return dict(first, fill_opacity=1, gradient=dict(gradient, stops=stops))


def editable_mask(tree, paint, page):
    """Return checked fills, or None when the original mask must be rendered.

    Luminosity converts the source lookup to DeviceGray before interpolation.
    It is not measured from ICC-converted display RGB. The
    outer mask group renders against black. Its alpha comes from the source
    paint's nonstroking graphics state; the mask's internal alpha is separate.
    A pair of aligned horizontal grayscale shadings can be composed in
    native lookup order. Alpha masks may contain a constant-alpha fill or verified solid path
    layers. Arbitrary masks, images, text and abrupt transfers keep their image.
    A nonzero transferred background is supported only when all source paint
    lies inside the mask footprint. Transfers run after internal/group alpha.
    """
    try:
        mask = paint.mask.get_object()
        mode, form = str(mask["/S"]), mask["/G"].get_object()
        group = form["/Group"].get_object()
        if (mode not in ("/Luminosity", "/Alpha") or group.get("/S") != "/Transparency"
                or not _boolean(group.get("/I")) or _boolean(group.get("/K"))
                or mode == "/Luminosity" and str(group.get("/CS")) not in UNIFORM_COLOR_SPACES
                or not _black_backdrop(mask, str(group.get("/CS")))):
            return None
        if not math.isfinite(paint.mask_alpha) or not 0 <= paint.mask_alpha <= 1:
            return None
        if mode == "/Alpha" and str(group.get("/CS", "/DeviceRGB")) not in UNIFORM_COLOR_SPACES:
            return None
        if any(_default_colors(resources) for resources in (
                form.get("/Resources", {}), paint.mask_resources or {})):
            return None
        table = transfer_table(mask.get("/TR", "/Identity"), allow_background=True)
        with tree.mask_document(paint, page.transformation_matrix) as document:
            current = document[0]
            from .pdf_layers import PaintTree
            mask_tree = PaintTree(current)
            if mask_tree.backdrop or not mask_tree.paints or any(p.raster for p in mask_tree.paints):
                return None
            if len(mask_tree.paints) > 1:
                if (len(mask_tree.paints) > 32 or "/CS" not in group
                        or (mode == "/Luminosity" and str(group["/CS"]) != "/DeviceGray")):
                    return None
                if all(p.kind == "graphic" for p in mask_tree.paints):
                    return _solid_mask_regions(tree, paint, form, current, mode, table)
                if (mode != "/Luminosity" or table is not None
                        or any(p.kind != "shading" for p in mask_tree.paints)):
                    return None
                field = _stacked_axial(tree, paint, form, current, len(mask_tree.paints))
                if field is None:
                    return None
                masks = [field]
            elif mode == "/Luminosity":
                if mask_tree.paints[0].kind == "graphic" and group.get("/CS") == "/DeviceGray":
                    return _solid_mask_regions(tree, paint, form, current, mode, table)
                if mask_tree.paints[0].kind != "shading":
                    return None
                from .pdf_shading import editable_shadings
                # The mask's isolated group converts paints into its own
                # color space first. The outer luminosity buffer is gray.
                # In particular CMYK -> RGB -> Gray differs from CMYK -> Gray.
                masks = editable_shadings(current, target_space="/DeviceGray",
                                          intermediate_space=str(group["/CS"]))
                if not masks or len(masks) != 1 or "gradient" not in masks[0]:
                    return None
            else:
                if mask_tree.paints[0].kind != "graphic":
                    return None
                masks = editable_paths(current, image_clips=True)
                if not masks or len(masks) != 1 or masks[0].get("type") != "f":
                    return None
            field = masks[0]
            footprint = filled(path_commands(field), field.get("even_odd", False))
            with tree.isolated(paint.number, remove_mask=True) as unmasked:
                paths = editable_paths(unmasked[0], image_clips=True)
                if paths is None or any("gradient" in path for path in paths):
                    return None
                if (len(mask_tree.paints) > 1 and
                        (len(paths) != 1 or paths[0].get("type") != "f" or paths[0].get("fill_opacity") != 1)):
                    return None
                result = []
                for path in paths:
                    if table is not None and table[0] != 0:
                        # Source bbox/centerline containment is insufficient:
                        # fill holes and complete stroke outlines determine
                        # where a transferred transparent background appears.
                        if any(not contained(filled(path_commands(item), item.get("even_odd", False)), footprint)
                               for item in converted(path, path_commands(path), [])):
                            return None
                    for item in converted(path, path_commands(path), [footprint]):
                        opacity = item["fill_opacity"]
                        if not math.isfinite(opacity) or not 0 <= opacity <= 1:
                            return None
                        if mode == "/Luminosity":
                            mask_opacity = field["fill_opacity"]*paint.mask_alpha
                            item["gradient"] = _remap_gradient(
                                field, item["rect"], item["fill"],
                                opacity if table is not None else opacity*mask_opacity,
                                table, mask_opacity)
                        else:
                            # The source path renderer converts alpha to a byte
                            # before painting into its alpha-only mask buffer.
                            alpha = (transferred(field["fill_opacity"]*paint.mask_alpha, table)
                                     if table is not None else
                                     int(field["fill_opacity"]*255)/255*paint.mask_alpha)
                            item["fill_opacity"] *= alpha
                        result.append(item)
                return result
    except (ValueError, KeyError, IndexError, TypeError, ZeroDivisionError,
            pyclipper.ClipperException, fitz.mupdf.FzErrorBase):
        return None
