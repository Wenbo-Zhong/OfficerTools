"""Retain bounded single-paint PDF masks as native Office alpha fills."""
import math

import fitz

from .pdf_groups import DEFAULT_COLOR_SPACES, UNIFORM_COLOR_SPACES
from .pdf_path_geometry import contained, converted, filled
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


def editable_mask(tree, paint, page):
    """Return checked fills, or None when the original mask must be rendered.

    Luminosity converts the source lookup to DeviceGray before interpolation.
    It is not measured from ICC-converted display RGB. The
    outer mask group renders against black. Its alpha comes from the source
    paint's nonstroking graphics state; the mask's internal alpha is separate.
    Alpha masks may contain one constant-alpha fill. Arbitrary masks, images,
    text, transfers with jumps and overlapping mask paints keep their image.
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
            if mask_tree.backdrop or len(mask_tree.paints) != 1 or mask_tree.paints[0].raster:
                return None
            if mode == "/Luminosity":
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
    except (ValueError, KeyError, IndexError, TypeError, ZeroDivisionError, fitz.mupdf.FzErrorBase):
        return None
