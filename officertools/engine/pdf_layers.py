"""Isolate PDF paints with their original resources, clips and transparency.

Office cannot express every PDF compositing operation. Keep those appearances
as individual transparent pictures, while leaving unrelated paints editable.
Text represented by a picture is retained as an invisible editable text box.
"""
import io
from dataclasses import dataclass, field

import fitz
import pyclipper
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ContentStream, DecodedStreamObject, DictionaryObject, FloatObject, NameObject, NumberObject

from .pdf_image_clips import positioned_images
from .pdf_groups import compositable_group, splittable_group
from .pdf_shapes import editable_paths, fully_covered, paint_order
from .pdf_text_geometry import text_blocks, requires_appearance

PATH_PAINTS = {b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"}
TEXT_SHOWS = {b"Tj", b"TJ", b"'", b'"'}


def _boolean(value):
    return bool(getattr(value, "value", value))


def _backdrop_group(form, resources, reader, depth=0):
    """Non-isolated groups can depend on colors painted before the Form."""
    if depth > 32:
        raise ValueError("PDF Form nesting exceeds 32")
    group = form.get("/Group", {})
    if _boolean(group.get("/I")):
        return False
    if _boolean(group.get("/K")):
        return True
    for args, op in ContentStream(form, reader).operations:
        if op == b"gs":
            blend = resources["/ExtGState"][args[0]].get_object().get("/BM", "/Normal")
            if isinstance(blend, list):
                blend = blend[0] if blend else "/Normal"
            if blend not in ("/Normal", "/Compatible"):
                return True
        elif op == b"Do":
            child = resources["/XObject"][args[0]].get_object()
            if child.get("/Subtype") == "/Form" and _backdrop_group(
                    child, child.get("/Resources", resources), reader, depth+1):
                return True
    return False


@dataclass
class Paint:
    number: int
    kind: str
    raster: bool
    reason: str
    mask: object = None
    mask_matrix: tuple = None
    mask_alpha: float = 1
    mask_resources: object = None
    native_group: bool = False
    group_blends: bool = False
    native_group_colors: bool = False
    knockout_modes: frozenset = frozenset()


@dataclass
class Stream:
    source: object
    resources: object
    operations: list
    paints: dict = field(default_factory=dict)
    forms: dict = field(default_factory=dict)
    numbers: set = field(default_factory=set)


class PaintTree:
    def __init__(self, page, *, extended=False):
        self.extended = extended
        self.reader = PdfReader(io.BytesIO(page.parent.tobytes()))
        self.page = self.reader.pages[page.number]
        self.paints = []
        self.backdrop = False
        self.root = self._parse(self.page.get_contents(), self.page["/Resources"],
                                {"ctm": page.transformation_matrix}, 0)

    def _parse(self, source, resources, inherited, depth):
        if depth > 32:
            raise ValueError("PDF Form nesting exceeds 32")
        stream = Stream(source, resources, ContentStream(source, self.reader).operations)
        state, stack, text_start, text_raster, text_reason = dict(inherited), [], None, False, ""

        def add(index, kind, raster=False, reason="", mask=None):
            paint = Paint(len(self.paints), kind, raster, reason)
            if mask is not None:
                paint.mask, paint.mask_matrix = mask, tuple(state["mask_ctm"])
                paint.mask_alpha = float(state.get("/ca", 1))
                paint.mask_resources = state["mask_resources"]
            self.paints.append(paint)
            stream.paints[index] = paint
            stream.numbers.add(paint.number)
            return paint

        for index, (args, op) in enumerate(stream.operations):
            if op == b"q":
                stack.append(dict(state))
            elif op == b"Q":
                state = stack.pop()
            elif op == b"cm":
                state["ctm"] = fitz.Matrix(*map(float, args))*state["ctm"]
            elif op == b"gs":
                gs = resources["/ExtGState"][args[0]].get_object()
                for key in ("/SMask", "/BM", "/ca", "/CA", "/AIS", "/OP", "/op", "/TR", "/TR2"):
                    if key in gs:
                        state[key] = gs[key]
                if "/SMask" in gs:
                    state["mask_ctm"] = state["ctm"]
                    state["mask_resources"] = resources
                blend = state.get("/BM", "/Normal")
                if isinstance(blend, list):
                    blend = blend[0] if blend else "/Normal"
                if blend not in ("/Normal", "/Compatible"):
                    self.backdrop = True
            elif op in (b"W", b"W*"):
                state["clip"] = True
            elif op in (b"cs", b"CS"):
                state[op] = str(args[0])
            elif op == b"Tr":
                state["Tr"] = int(args[0])
            elif op == b"BT":
                text_start, text_raster, text_reason = index, False, ""
            masked = state.get("/SMask", "/None") != "/None"
            text_clip = state.get("text_clip", False)
            if text_start is not None and op in TEXT_SHOWS:
                mode = state.get("Tr", 0)
                effect = masked or state.get("clip") or text_clip or mode != 0 or float(state.get("/ca", 1)) != 1
                text_raster = text_raster or effect
                if effect:
                    text_reason = "文字裁剪、透明度或描边"
                if mode >= 4:
                    state["text_clip"] = True
            if op == b"ET" and text_start is not None:
                paint = add(text_start, "text", text_raster, text_reason)
                # All operations in BT/ET belong to a single text paint. Keep
                # text advancement (including TJ spacing) intact when hiding it.
                for text_index in range(text_start+1, index+1):
                    stream.paints[text_index] = paint
                text_start = None
            elif text_start is None and op in PATH_PAINTS | {b"sh", b"INLINE IMAGE", b"Do"}:
                native_group = False
                group_blends = False
                native_group_colors = False
                knockout_modes = frozenset()
                raster = masked or text_clip or state.get(b"cs") == "/Pattern" or state.get(b"CS") == "/Pattern"
                reason = "软蒙版或文字/图案裁剪" if raster else ""
                if op == b"Do":
                    form = resources["/XObject"][args[0]].get_object()
                    if form.get("/Subtype") == "/Form":
                        group = form.get("/Group")
                        if not group or not raster and splittable_group(
                                form, form.get("/Resources", resources), self.reader, state, depth+1):
                            transform = fitz.Matrix(*map(float, form.get("/Matrix", [1, 0, 0, 1, 0, 0])))
                            child = self._parse(form, form.get("/Resources", resources),
                                                dict(state, clip=True, ctm=transform*state["ctm"]), depth+1)
                            stream.forms[index] = child
                            stream.numbers.update(child.numbers)
                            continue
                        # A transparency group is one compositing unit; its
                        # internal overlaps must not be split into opaque paints.
                        if _backdrop_group(form, form.get("/Resources", resources), self.reader):
                            self.backdrop = True
                        native_group = not raster and splittable_group(
                            form, form.get("/Resources", resources), self.reader, state, depth+1,
                            allow_alpha=True)
                        if not native_group and not raster:
                            from .pdf_blend import NONSEPARABLE_MODES, SUPPORTED_MODES
                            used_modes = set()
                            group_blends = compositable_group(
                                form, form.get("/Resources", resources), self.reader, state, depth+1,
                                used_modes=used_modes, allow_knockout=True)
                            native_group = group_blends
                            if group_blends and used_modes.intersection(NONSEPARABLE_MODES):
                                self.backdrop = True
                            used_modes.clear()
                            if (not native_group and _boolean(group.get("/I")) and _boolean(group.get("/K"))
                                    and compositable_group(form, form.get("/Resources", resources),
                                                           self.reader, state, depth+1, allow_backdrop=True,
                                                           allow_knockout=True, sample_inner_blends=True,
                                                           extended_knockout=self.extended,
                                                           used_modes=used_modes)):
                                native_group = group_blends = native_group_colors = True
                                knockout_modes = frozenset(used_modes.intersection(SUPPORTED_MODES))
                            if not native_group and compositable_group(
                                    form, form.get("/Resources", resources), self.reader, state,
                                    depth+1, allow_backdrop=True):
                                # An isolated parent may contain a child that
                                # needs the parent's real internal backdrop.
                                self.backdrop = True
                        raster, reason = True, "透明度组"
                    elif float(state.get("/ca", 1)) != 1:
                        raster, reason = True, "图片透明度"
                elif op == b"INLINE IMAGE" and float(state.get("/ca", 1)) != 1:
                    raster, reason = True, "图片透明度"
                mask = (state["/SMask"] if masked and op in {b"S", b"s", b"f", b"F", b"f*"} and not text_clip
                        and state.get(b"cs") != "/Pattern" and state.get(b"CS") != "/Pattern"
                        and not _boolean(state.get("/AIS")) else None)
                paint = add(index, "shading" if op == b"sh" else "graphic", raster, reason, mask)
                paint.native_group = native_group
                paint.group_blends = group_blends
                paint.native_group_colors = native_group_colors
                paint.knockout_modes = knockout_modes
        return stream

    def isolated(self, selected, extract=False, remove_mask=False):
        writer = PdfWriter()
        page = writer.add_page(self.page)
        page.pop("/Annots", None)
        catalog = self.reader.trailer["/Root"]
        if "/OCProperties" in catalog:
            writer._root_object[NameObject("/OCProperties")] = catalog["/OCProperties"].clone(writer)

        def rewrite(stream, inherited_mode=0):
            resources = DictionaryObject(stream.resources.clone(writer))
            if remove_mask and "/ExtGState" in resources:
                states = DictionaryObject()
                for name, value in resources["/ExtGState"].items():
                    state = DictionaryObject(value.get_object())
                    state[NameObject("/SMask")] = NameObject("/None")
                    states[name] = writer._add_object(state)
                resources[NameObject("/ExtGState")] = states
            xobjects = DictionaryObject(resources.get("/XObject", {}))
            resources[NameObject("/XObject")] = xobjects
            operations, mode, stack = [], inherited_mode, []
            for index, (args, op) in enumerate(stream.operations):
                paint = stream.paints.get(index)
                keep = paint is not None and paint.number == selected
                if index in stream.forms:
                    child = stream.forms[index]
                    # Forms restore graphics state on return, so a sibling
                    # invocation cannot contribute a clip to the selected paint.
                    if selected not in child.numbers:
                        continue
                    content, child_resources = rewrite(child, mode)
                    form = DecodedStreamObject()
                    for key, value in child.source.get_object().items():
                        if key not in ("/Length", "/Filter", "/DecodeParms", "/Resources"):
                            form[key] = value.clone(writer)
                    form.set_data(content.get_data())
                    form[NameObject("/Resources")] = child_resources
                    # Each invocation receives its own name. Reused Form
                    # resources must never be overwritten for other invocations.
                    name = NameObject("/OfficePaint{}".format(index))
                    while name in xobjects:
                        name = NameObject(str(name)+"_")
                    xobjects[name] = writer._add_object(form)
                    operations.append(([name], op))
                    continue
                if op == b"q":
                    stack.append(mode)
                elif op == b"Q":
                    mode = stack.pop()
                elif op == b"Tr":
                    mode = int(args[0])
                if op in TEXT_SHOWS:
                    if not keep:
                        if not extract:
                            operations.extend([([NumberObject(7 if mode >= 4 else 3)], b"Tr"),
                                               (args, op), ([NumberObject(mode)], b"Tr")])
                    else:
                        operations.append((args, op))
                    continue
                if op in PATH_PAINTS and not keep:
                    operations.append(([], b"n"))
                elif op in (b"sh", b"Do", b"INLINE IMAGE") and not keep:
                    continue
                else:
                    operations.append((args, op))
            content = ContentStream(None, writer)
            content.operations = operations
            return content, resources

        content, resources = rewrite(self.root)
        page[NameObject("/Resources")] = resources
        page.replace_contents(content)
        output = io.BytesIO()
        writer.write(output)
        return fitz.open(stream=output.getvalue(), filetype="pdf")

    def mask_document(self, paint, transformation):
        """Expose just a checked mask Form, without its outer group operation."""
        writer = PdfWriter()
        page = writer.add_page(self.page)
        page.pop("/Annots", None)
        original = paint.mask["/G"].get_object()
        form = DecodedStreamObject()
        form.set_data(original.get_data())
        for key, value in original.items():
            if key not in ("/Group", "/Length", "/Filter", "/DecodeParms"):
                form[key] = value.clone(writer)
        if "/Resources" not in form:
            form[NameObject("/Resources")] = paint.mask_resources.clone(writer)
        name = NameObject("/OfficeMask")
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/XObject"): DictionaryObject({name: writer._add_object(form)})})
        content = ContentStream(None, writer)
        matrix = fitz.Matrix(*paint.mask_matrix)*~transformation
        content.operations = [([FloatObject(value) for value in matrix], b"cm"), ([name], b"Do")]
        page.replace_contents(content)
        output = io.BytesIO()
        writer.write(output)
        return fitz.open(stream=output.getvalue(), filetype="pdf")


def _page_blocks(page):
    blocks = text_blocks(page)
    # A page with both images and shadings goes through paint isolation below;
    # extract each original image there without invoking the shading rasterizer.
    if not any(kind == "fill-shade" for kind, _ in page.get_bboxlog()):
        blocks.extend(_image_blocks(page))
    paint_order(page, blocks)
    return blocks


def _image_blocks(page):
    if not any(kind == "fill-image" for kind, _ in page.get_bboxlog()):
        return []
    return [block for block in page.get_text("dict")["blocks"] if block["type"] == 1]


def _text_blocks(page):
    return [block for block in _page_blocks(page) if block["type"] == 0]


def _spans(blocks):
    for block in blocks:
        for line in block.get("lines", []):
            yield from line["spans"]


def _picture(page, dpi, number):
    """Crop native PDF rendering to painted pixels, without SVG round-tripping."""
    pix = page.get_pixmap(dpi=dpi, alpha=True)
    with Image.open(io.BytesIO(pix.tobytes("png"))) as image:
        box = image.getchannel("A").getbbox()
        if box is None:
            return []
        output = io.BytesIO()
        image.crop(box).save(output, "PNG")
    scale = dpi/72
    return [{"type": 1, "image": output.getvalue(),
             "bbox": tuple((value+(pix.x if i % 2 == 0 else pix.y))/scale for i, value in enumerate(box)),
             "transform": (1, 0, 0, 1, 0, 0), "seqno": number, "clipped": True}]


def _needs_word_layers(page, blocks, paths):
    graphics = [(i, fitz.Rect(box)) for i, (kind, box) in enumerate(page.get_bboxlog())
                if kind in ("fill-path", "stroke-path", "fill-image", "fill-shade")]
    return any(not fully_covered(fitz.Rect(span["bbox"]), span.get("seqno", 0), paths)
               and any(seq > span.get("seqno", 0) and fitz.Rect(span["bbox"]).intersects(box)
                       for seq, box in graphics) for span in _spans(blocks))


def page_objects(page, dpi=150, word=False, checkpoint=None, prepare_text=None, *, extended=False):
    """Return (text blocks, paths, image blocks, appearance report).

    Report scope is either ``objects`` (only selected paints are rasterized) or
    ``page`` (backdrop blending/unknown structure requires the original page).
    """
    blocks = _page_blocks(page)
    if prepare_text:
        prepare_text(blocks)
    tree = None
    try:
        if page.first_annot or page.first_widget:
            raise ValueError("页面批注或表单外观")
        tree = PaintTree(page, extended=extended)
        paths = editable_paths(page, image_clips=True)
        complex_paints = any(paint.raster for paint in tree.paints)
        image_with_shading = {kind for kind, _ in page.get_bboxlog()} >= {"fill-image", "fill-shade"}
        outside_text = any(not page.rect.contains(fitz.Rect(span["bbox"])) for span in _spans(blocks))
        if not tree.backdrop and not complex_paints and not image_with_shading and not outside_text and not requires_appearance(blocks, word) and paths is not None and not (word and _needs_word_layers(page, blocks, paths)):
            images = positioned_images(page, blocks, dpi)
            if images is not None:
                return blocks, paths, images, {}
        if tree.backdrop:
            from .pdf_blend import editable_blend_regions
            regions = editable_blend_regions(page, tree, blocks, checkpoint)
            if regions is not None:
                return blocks, regions, [], {"scope": "objects", "count": 0,
                                            "composited_regions": len(regions)}
            raise ValueError(getattr(page, "_office_blend_reason", "依赖背景颜色的混合模式"))
        layers, reasons = [], set()
        for paint in tree.paints:
            if checkpoint:
                checkpoint(message="分离第 {} / {} 个 PDF 绘制对象".format(paint.number+1, len(tree.paints)))
            with tree.isolated(paint.number, extract=True) as text_doc:
                text = _text_blocks(text_doc[0])
            if prepare_text:
                prepare_text(text)
            with tree.isolated(paint.number) as isolated:
                current = isolated[0]
                deformed = requires_appearance(text, word)
                raster = paint.raster or deformed or any(not page.rect.contains(fitz.Rect(span["bbox"])) for span in _spans(text))
                paths, images = [], []
                prepared_paths = False
                if paint.mask is not None and not deformed:
                    from .pdf_masks import editable_mask
                    masked_paths = editable_mask(tree, paint, page)
                    if masked_paths is not None:
                        paths, raster, prepared_paths = masked_paths, False, True
                if paint.native_group and not deformed:
                    if paint.group_blends:
                        from .pdf_blend import BlendEvaluator
                        from .pdf_group_composite import editable_group_regions
                        with BlendEvaluator() as evaluator:
                            group_paths = editable_group_regions(
                                current, blends=evaluator, isolated_knockout=True,
                                sample_knockout_colors=paint.native_group_colors,
                                knockout_modes=paint.knockout_modes)
                        if group_paths and paint.native_group_colors:
                            from .pdf_backdrop import native_region_colors
                            try:
                                group_paths = native_region_colors(current, group_paths, checkpoint,
                                                                  verify_fill=bool(paint.knockout_modes))
                            except (ValueError, pyclipper.ClipperException):
                                group_paths = None
                    else:
                        group_paths = editable_paths(current, image_clips=True, group_opacity=True)
                    if group_paths is None and not paint.group_blends:
                        from .pdf_group_composite import editable_group_regions
                        group_paths = editable_group_regions(current)
                    if group_paths is not None:
                        paths, raster, prepared_paths = group_paths, False, True
                if paint.kind != "text" and not raster:
                    if not prepared_paths:
                        paths = editable_paths(current, image_clips=True)
                    if paths is not None:
                        image_blocks = _image_blocks(current)
                        paint_order(current, image_blocks)
                        images = positioned_images(current, image_blocks, dpi)
                    raster = paths is None or images is None
                if raster:
                    images, paths = _picture(current, dpi, paint.number), []
                    reasons.add(paint.reason or getattr(current, "_office_shading_reason", "") or
                                ("文字剪切、镜像或非等比变换" if deformed else "Office 无对应绘制能力"))
                for item in paths+images:
                    item["seqno"] = paint.number
                for span in _spans(text):
                    span["seqno"] = paint.number
                    span["appearance_preserved"] = raster
                layers.append([paint, text, paths, images, raster])
        if word:
            for index, (paint, text, paths, images, raster) in enumerate(layers):
                if not text or raster:
                    continue
                later = [fitz.Rect(item["rect"] if "rect" in item else item["bbox"])
                         for _, _, paths_after, images_after, _ in layers[index+1:]
                         for item in paths_after+images_after]
                if any(fitz.Rect(span["bbox"]).intersects(box) for span in _spans(text) for box in later):
                    with tree.isolated(paint.number) as isolated:
                        layers[index][3] = _picture(isolated[0], dpi, paint.number)
                    layers[index][2], layers[index][4] = [], True
                    for span in _spans(text):
                        span["appearance_preserved"] = True
                    reasons.add("文字与后续对象重叠")
        report = {"scope": "objects", "count": sum(raster for *_, raster in layers), "reasons": sorted(reasons)}
        sampled = sum(len(paths) for paint, _, paths, _, raster in layers if paint.knockout_modes and not raster)
        if sampled:
            report["composited_regions"] = sampled
        if extended:
            masked = sum(len(paths) for paint, _, paths, _, raster in layers
                         if paint.mask is not None and not raster)
            if masked:
                report["mask_shapes"] = masked
        return ([block for _, text, _, _, _ in layers for block in text],
                [path for _, _, paths, _, _ in layers for path in paths],
                [image for _, _, _, images, _ in layers for image in images],
                report)
    except (ValueError, KeyError, IndexError, TypeError, NotImplementedError) as error:
        # Render the real PDF, including clips/fonts/masks. SVG import does not
        # preserve all these semantics and can silently expose hidden content.
        blocks = _text_blocks(page)
        for span in _spans(blocks):
            span["appearance_preserved"] = True
            span["seqno"] = 0
        return blocks, [], _picture(page, dpi, 0), {"scope": "page", "reason": str(error)}
