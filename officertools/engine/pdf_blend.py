"""Bounded editable visible regions for standard PDF RGB blend modes.

MuPDF's non-isolated per-path wrappers first paint into their copied backdrop,
then recover source channels with integer division. Evaluate each constant
region with the same native renderer in one pixel; a floating PDF equation
alone misses the byte rounding at ColorBurn/ColorDodge division endpoints.
"""
import math
import struct

import fitz
import pyclipper

from .pdf_group_composite import editable_group_regions


BLEND_MODES = ("Multiply", "Screen", "Overlay", "Darken", "Lighten", "ColorDodge",
               "ColorBurn", "HardLight", "SoftLight", "Difference", "Exclusion")
NONSEPARABLE_MODES = ("Hue", "Saturation", "Color", "Luminosity")
SUPPORTED_MODES = (*BLEND_MODES, *NONSEPARABLE_MODES)


class BlendEvaluator:
    def __enter__(self):
        self.cache = {}
        native = fitz.mupdf
        self.path = native.FzPath()
        self.path.fz_rectto(0, 0, 1, 1)
        self.matrix = native.FzMatrix(1, 0, 0, 1, 0, 0)
        self.colorspace = native.fz_device_rgb()
        self.parameters = native.FzColorParams()
        self.colors = native.new_floats(3)
        return self

    def __exit__(self, *args):
        fitz.mupdf.delete_floats(self.colors)
        self.colors = None

    def function(self, mode):
        return (lambda source, backdrop: self.evaluate(mode, source, backdrop)) if mode in (
            "Normal", *SUPPORTED_MODES) else None

    def _draw(self, pixel, color, alpha, mode):
        native = fitz.mupdf
        for n, value in enumerate(color):
            native.floats_setitem(self.colors, n, value)
        device = native.fz_new_draw_device(self.matrix, pixel.this)
        try:
            if mode != "Normal":
                native.fz_begin_group(device, native.FzRect(0, 0, 1, 1), self.colorspace,
                                     0, 0, native.fz_lookup_blendmode(mode), 1)
            native.fz_fill_path(device, self.path, 0, self.matrix, self.colorspace,
                               self.colors, alpha, self.parameters)
            if mode != "Normal":
                native.fz_end_group(device)
            native.fz_close_device(device)
        finally:
            del device

    def evaluate(self, mode, source, backdrop):
        key = mode, source.color, source.alpha, backdrop.color, backdrop.alpha, backdrop.pixel
        if key not in self.cache:
            if len(self.cache) >= 4096:
                raise ValueError("PDF blend color limit")
            pixel = fitz.Pixmap(fitz.csRGB, 1, 1, bytes(backdrop.pixel or (0, 0, 0, 0)), True)
            if backdrop.pixel is None:
                self._draw(pixel, backdrop.color, backdrop.alpha, "Normal")
            self._draw(pixel, source.color, source.alpha, mode)
            values = pixel.pixel(0, 0)
            alpha = values[-1]
            self.cache[key] = (tuple(value/alpha for value in values[:3]) if alpha else (0, 0, 0),
                               alpha/255, values)
        return self.cache[key]

    def group_alpha(self, source, alpha):
        """Apply the renderer's group opacity to premultiplied bytes once."""
        native = fitz.mupdf
        values = source.pixel
        if values is None:
            pixel = fitz.Pixmap(fitz.csRGB, 1, 1, bytes(4), True)
            self._draw(pixel, source.color, source.alpha, "Normal")
            values = pixel.pixel(0, 0)
        # fz_draw_end_group converts its float alpha to an integer before
        # fz_paint_pixmap. Scaling a float region alpha loses nested rounding.
        opacity = int(struct.unpack("f", struct.pack("f", alpha*255))[0])
        values = tuple(native.fz_mul255(value, opacity) for value in values)
        result_alpha = values[-1]
        return (tuple(value/result_alpha for value in values[:3]) if result_alpha else (0, 0, 0),
                result_alpha/255, values)


def _checked_stream(tree, allow_backdrop=False):
    """Check uniform source colors before composing independently or in-page."""
    from .pdf_groups import DEFAULT_COLOR_SPACES, UNIFORM_COLOR_SPACES, compositable_group

    state, stack, mode, found = {}, [], 0, False
    group = tree.page.get("/Group", {})
    if (bool(getattr(group.get("/K", False), "value", group.get("/K", False)))
            or str(group.get("/CS", "/DeviceRGB")) not in (
                UNIFORM_COLOR_SPACES if allow_backdrop else ("/DeviceRGB",))):
        return False
    if (tree.root.forms and not allow_backdrop or len(tree.root.operations) > 8192
            or any(key in tree.root.resources.get("/ColorSpace", {})
                   for key in DEFAULT_COLOR_SPACES)):
        return False
    allowed = {b"q", b"Q", b"cm", b"w", b"J", b"j", b"M", b"d", b"ri", b"i",
               b"m", b"l", b"c", b"v", b"y", b"h", b"re", b"S", b"s", b"f", b"F",
               b"f*", b"B", b"B*", b"b", b"b*", b"n", b"W", b"W*", b"rg", b"RG",
               b"g", b"G", b"sc", b"SC", b"BT", b"ET", b"Tf", b"Tc", b"Tw", b"Tz",
               b"TL", b"Ts", b"Tm", b"Td", b"TD", b"T*", b"Tr", b"Tj", b"TJ", b"'", b'"'}
    for args, op in tree.root.operations:
        if op == b"q":
            stack.append((dict(state), mode))
        elif op == b"Q":
            state, mode = stack.pop()
        elif op == b"gs":
            values = tree.root.resources["/ExtGState"][args[0]].get_object()
            if any(values.get(key, "/Identity") not in ("/Identity", "/Default") for key in ("/TR", "/TR2")):
                return False
            if any(bool(getattr(values.get(key, False), "value", values.get(key, False)))
                   for key in ("/OP", "/op")):
                return False
            state.update({key: values[key] for key in ("/BM", "/SMask", "/AIS", "/ca", "/CA") if key in values})
            blend = state.get("/BM", "/Normal")
            if isinstance(blend, list):
                blend = blend[0] if blend else "/Normal"
            if blend not in ("/Normal", "/Compatible"):
                if str(blend).lstrip("/") not in SUPPORTED_MODES:
                    return False
                found = True
            if (state.get("/SMask", "/None") != "/None"
                    or bool(getattr(state.get("/AIS", False), "value", state.get("/AIS", False)))
                    or any(not math.isfinite(float(state.get(key, 1))) or not 0 <= float(
                        state.get(key, 1)) <= 1 for key in ("/ca", "/CA"))):
                return False
        elif op == b"Do":
            if not allow_backdrop:
                return False
            child = tree.root.resources["/XObject"][args[0]].get_object()
            if (child.get("/Subtype") != "/Form" or not compositable_group(
                    child, child.get("/Resources", tree.root.resources), tree.reader, state,
                    allow_backdrop=True, allow_knockout=True, allow_backdrop_knockout=True)):
                return False
            found = True
        elif op in (b"sh", b"INLINE IMAGE", b"scn", b"SCN"):
            return False
        elif op in (b"k", b"K") and not allow_backdrop:
            return False
        elif op in (b"cs", b"CS") and args[0] not in (
                UNIFORM_COLOR_SPACES if allow_backdrop else UNIFORM_COLOR_SPACES[:2]):
            return False
        elif op in (b"W", b"W*"):
            state["clip"] = True
        elif op == b"Tr":
            mode = int(args[0])
        elif op in (b"Tj", b"TJ", b"'", b'"'):
            if (mode != 0 or float(state.get("/ca", 1)) != 1
                    or state.get("/BM", "/Normal") not in ("/Normal", "/Compatible")
                    or state.get("/SMask", "/None") != "/None" or state.get("clip")):
                return False
        elif allow_backdrop and op not in allowed and op not in (b"cs", b"CS", b"k", b"K"):
            return False
    return found and not stack


def editable_blend_regions(page, tree, blocks, checkpoint=None):
    """Flatten only graphics whose background and source order are verified.

Normal text remains editable above the resulting regions only when no later
graphic overlaps it. Otherwise preserve original page composition. Checked
path-only Forms use actual in-page colors; shadings, masks and unsupported
colorspaces retain their original composition.
    """
    page._office_blend_reason = "依赖背景颜色的混合模式"
    try:
        source_forms = any(op == b"Do" for _, op in tree.root.operations)
        page_space = tree.page.get("/Group", {}).get("/CS")
        native_colors = source_forms or page_space in ("/DeviceGray", "/DeviceCMYK")
        for args, op in tree.root.operations:
            if op in (b"k", b"K") or op in (b"cs", b"CS") and str(args[0]) == "/DeviceCMYK":
                native_colors = True
            if op == b"gs":
                mode = tree.root.resources["/ExtGState"][args[0]].get_object().get("/BM", "/Normal")
                if isinstance(mode, list):
                    mode = mode[0] if mode else "/Normal"
                if str(mode).lstrip("/") in NONSEPARABLE_MODES:
                    native_colors = True
        if not _checked_stream(tree, allow_backdrop=native_colors):
            return None
        for block in blocks:
            for line in block.get("lines", []):
                for span in line["spans"]:
                    if span.get("text_deformation") or span.get("appearance_preserved"):
                        return None
        log = page.get_bboxlog()
        graphics = [(n, fitz.Rect(box)) for n, (kind, box) in enumerate(log)
                    if kind in ("fill-path", "stroke-path")]
        if any(any(n > index and fitz.Rect(box).intersects(bounds) for n, bounds in graphics)
               for index, (kind, box) in enumerate(log) if kind == "fill-text"):
            return None
        with BlendEvaluator() as evaluator:
            paths = editable_group_regions(page, blends=evaluator, isolated_knockout=native_colors,
                                           sample_knockout_colors=native_colors,
                                           backdrop_knockout=native_colors,
                                           native_page_colors=native_colors)
        if paths is not None and native_colors:
            from .pdf_backdrop import native_region_colors
            return native_region_colors(page, paths, checkpoint)
        return paths
    except (ValueError, KeyError, TypeError, IndexError, OverflowError, pyclipper.ClipperException) as error:
        page._office_blend_reason = str(error)
        return None
