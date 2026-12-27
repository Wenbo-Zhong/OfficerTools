"""Watermarks operations."""
from __future__ import annotations

import io
import json
from PIL import Image, ImageOps
from pypdf import PdfReader, PdfWriter, Transformation
from officertools.engine.common import Result, safe_stem, unique
from officertools.engine.pdf.basic import _reader, _write, parse_ranges, _cjk_font
from .document import open_pdf
from .scan import rotate_preserved

WATERMARK_FIELDS = {"text", "image", "width", "height", "size", "angle", "color", "position", "opacity", "tile", "parity",
                    "watermark-type", "pdf", "pdf-page", "pdf-password", "shape"}


def parse_watermark_layers(raw):
    definitions = json.loads(raw)
    if not isinstance(definitions, list) or not 1 <= len(definitions) <= 32:
        raise ValueError("水印方案必须包含 1 到 32 个图层。")
    for definition in definitions:
        if (not isinstance(definition, dict) or not definition
                or not set(definition) <= WATERMARK_FIELDS
                or any(not isinstance(value, (str, int, float)) for value in definition.values())):
            raise ValueError("水印方案包含无效图层或未知字段。")
    return [{key: str(int(value)) if isinstance(value, bool) else str(value)
             for key, value in definition.items()} for definition in definitions]


def watermark(job):
    from PIL import ImageDraw
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.utils import ImageReader
    reader = _reader(job.file(), job.opt("password"))
    writer = PdfWriter()
    selected = set(parse_ranges(job.opt("ranges"), len(reader.pages)))
    layers = [job]
    if job.opt("layers"):
        from officertools.engine.common import Job
        layers = [Job(job.tool, definition, job.outdir)
                  for definition in parse_watermark_layers(job.opt("layers"))]
    for n, page in enumerate(reader.pages):
        job.checkpoint(n * 100 / len(reader.pages))
        active = [layer for layer in layers if layer.opt("parity", "all") in
                  ("all", "odd" if n % 2 == 0 else "even")]
        if n not in selected or not active:
            writer.add_page(page)
            continue
        if page.rotation:
            rotate_preserved(page, 0)
        w, h = float(page.mediabox.width), float(page.mediabox.height)
        for layer in active:
            kind = layer.opt("watermark-type", "auto")
            kind = ("image" if layer.opt("image") else "text") if kind == "auto" else kind
            if kind not in ("text", "image", "pdf", "shape"):
                raise ValueError("请选择文字、图片、PDF 或形状水印。")
            stamp = io.BytesIO()
            canvas = Canvas(stamp, pagesize=(w, h))
            canvas.saveState()
            opacity = max(0, min(1, layer.number("opacity", .18)))
            canvas.setFillAlpha(opacity)
            canvas.setStrokeAlpha(opacity)
            template = None
            if kind == "pdf":
                template_reader = _reader(layer.file("pdf"), layer.opt("pdf-password"))
                index = int(layer.number("pdf-page", 1)) - 1
                if not 0 <= index < len(template_reader.pages):
                    raise ValueError("PDF 水印页码超出范围。")
                import copy
                template = copy.deepcopy(template_reader.pages[index])
                template.transfer_rotation_to_content()
                sw = max(1, layer.number("width", 180))
                sh = sw * float(template.cropbox.height) / float(template.cropbox.width)
            elif kind == "shape":
                sw, sh = max(1, layer.number("width", 180)), max(1, layer.number("height", 100))
            elif kind == "image":
                with Image.open(layer.file("image")) as source:
                    im = source.convert("RGBA")
                sw = max(1, layer.number("width", 180))
                sh = sw * im.height / im.width
            else:
                text = layer.opt("text", "内部资料")
                size = max(6, min(300, int(layer.number("size", 48))))
                font = _cjk_font(size * 3)
                box = font.getbbox(text)
                im = Image.new("RGBA", (max(1, box[2]-box[0]+12), max(1,box[3]-box[1]+12)))
                ImageDraw.Draw(im).text((6-box[0],6-box[1]),text,font=font,fill=layer.opt("color", "#505050"))
                sw, sh = im.width/3, im.height/3
            if kind in ("text", "image"):
                blob = io.BytesIO()
                im.save(blob, "PNG")
            position = layer.opt("position", "center")
            x = 24 + sw/2 if "left" in position else w-24-sw/2 if "right" in position else w/2
            y = 24 + sh/2 if "bottom" in position else h-24-sh/2 if "top" in position else h/2
            points = [(x,y)]
            if layer.flag("tile"):
                points = [(x,y) for x in range(0,int(w)+1,max(80,int(sw+60))) for y in range(0,int(h)+1,max(80,int(sh+80)))]
            for x,y in points:
                if template is not None:
                    overlay = _pdf_watermark_overlay(template, opacity, sw, sh, x, y, layer.number("angle", 0), w, h)
                    page.merge_page(overlay)
                    continue
                canvas.saveState()
                canvas.translate(x,y)
                canvas.rotate(layer.number("angle", 0))
                if kind == "shape":
                    canvas.setFillColor(layer.opt("color", "#505050"))
                    canvas.setStrokeColor(layer.opt("color", "#505050"))
                    shape = layer.opt("shape", "rectangle")
                    if shape == "ellipse":
                        canvas.ellipse(-sw/2, -sh/2, sw/2, sh/2, fill=1, stroke=0)
                    elif shape == "rectangle":
                        canvas.rect(-sw/2, -sh/2, sw, sh, fill=1, stroke=0)
                    elif shape == "triangle":
                        polygon = canvas.beginPath()
                        polygon.moveTo(0, sh/2)
                        polygon.lineTo(-sw/2, -sh/2)
                        polygon.lineTo(sw/2, -sh/2)
                        polygon.close()
                        canvas.drawPath(polygon, fill=1, stroke=0)
                    else:
                        raise ValueError("请选择矩形、椭圆或三角形水印。")
                else:
                    canvas.drawImage(ImageReader(blob),-sw/2,-sh/2,width=sw,height=sh,mask="auto")
                canvas.restoreState()
            canvas.restoreState()
            canvas.save()
            if template is None:
                stamp.seek(0)
                page.merge_page(PdfReader(stamp).pages[0])
        writer.add_page(page)
    dest = job.outdir / (safe_stem(job.file()) + "_watermark.pdf")
    return Result("已添加水印。", [_write(writer,dest)])


def _pdf_watermark_overlay(template, opacity, sw, sh, x, y, angle, width, height):
    """Keep the PDF watermark vector content, wrapped in a transparency group."""
    from pypdf import PageObject
    from pypdf.generic import ArrayObject, DictionaryObject, FloatObject, NameObject, DecodedStreamObject

    form = DecodedStreamObject()
    contents = template.get_contents()
    form.set_data(contents.get_data() if contents is not None else b"")
    form.update({
        NameObject("/Type"): NameObject("/XObject"), NameObject("/Subtype"): NameObject("/Form"),
        NameObject("/BBox"): ArrayObject([FloatObject(value) for value in template.cropbox]),
        NameObject("/Resources"): template["/Resources"],
        NameObject("/Group"): DictionaryObject({NameObject("/S"): NameObject("/Transparency")}),
    })
    state = DictionaryObject({NameObject("/ca"): FloatObject(opacity), NameObject("/CA"): FloatObject(opacity)})
    overlay = PageObject.create_blank_page(width=width, height=height)
    overlay[NameObject("/Resources")] = DictionaryObject({
        NameObject("/XObject"): DictionaryObject({NameObject("/OTStamp"): form}),
        NameObject("/ExtGState"): DictionaryObject({NameObject("/OTAlpha"): state}),
    })
    box = template.cropbox
    transform = (Transformation().translate(-float(box.left), -float(box.bottom))
                 .scale(sw/float(box.width), sh/float(box.height)).translate(-sw/2, -sh/2)
                 .rotate(angle).translate(x, y))
    content = DecodedStreamObject()
    content.set_data(("q /OTAlpha gs {} cm /OTStamp Do Q".format(
        " ".join(str(value) for value in transform.ctm))).encode("ascii"))
    overlay[NameObject("/Contents")] = content
    return overlay


def remove_image_watermark(job):
    if job.opt("match") == "scan-repair":
        from .scan_repair import repair_scans
        return repair_scans(job)
    from pypdf.generic import ContentStream, DictionaryObject, NameObject, DecodedStreamObject
    from officertools.engine.image_match import similarity
    from .image_streams import decoded_image, page_images, sample_keys, sample_pixels, stream_key

    reader = _reader(job.file(), job.opt("password"))
    writer = PdfWriter()
    selected = set(parse_ranges(job.opt("ranges"), len(reader.pages)))
    preview = job.flag("preview") if job.opt("preview") else True
    mode = job.opt("match", "exact")
    approximate = mode in ("similar", "pdf-similar")
    from_pdf = mode in ("stream-md5", "pdf-exact", "pdf-similar")
    threshold = job.number("similarity", 97) if approximate else 100
    if mode not in ("exact", "similar", "stream-md5", "pdf-exact", "pdf-similar") or (
            mode != "stream-md5" and not 80 <= threshold <= 100):
        raise ValueError("请选择有效匹配方式，相似度须为 80～100。")
    log = []
    if from_pdf:
        samples, log = sample_keys(job)
        match_mask = job.flag("match-mask")
    else:
        with Image.open(job.file("sample")) as source:
            samples = [("", ImageOps.exif_transpose(source).convert("RGBA"))]
    scored = {}

    def best_match(doc, xref, mask, width, height):
        candidates = [(label, image) for label, image in samples
                      if approximate or image.size == (width, height)]
        if not candidates:
            return None
        image = (sample_pixels(doc, xref, mask, match_mask) if from_pdf
                 else decoded_image(doc, xref, mask))
        best = None
        for label, sample in candidates:
            job.checkpoint()
            if image.size == sample.size and image.tobytes() == sample.tobytes():
                return 100., label
            if approximate:
                score = similarity(sample, image)
                if score >= threshold and (best is None or score > best[0]):
                    best = score, label
        return best
    total = 0

    def prune(stream, resources, matches, depth=0):
        if depth > 20:
            raise ValueError("PDF 图片对象嵌套过深。")
        content = ContentStream(stream, reader)
        resources = DictionaryObject(resources)
        objects = DictionaryObject(resources.get("/XObject", {}).get_object()
                                   if "/XObject" in resources else {})
        operations = []
        removed = 0
        # A form resource can be painted many times on the same page. Traverse
        # its original contents once and count each placement independently.
        forms = {}
        for operands, operator in content.operations:
            job.checkpoint()
            if operator == b"Do" and operands[0] in objects:
                if operands[0] in forms:
                    removed += forms[operands[0]]
                    operations.append((operands, operator))
                    continue
                ref = objects.raw_get(operands[0])
                obj = ref.get_object()
                if getattr(ref, "idnum", None) in matches:
                    removed += 1
                    continue
                if obj.get("/Subtype") == "/Form":
                    nested, updated, count = prune(obj, obj.get("/Resources", resources), matches, depth+1)
                    forms[operands[0]] = count
                    removed += count
                    if count and not preview:
                        form = DecodedStreamObject()
                        form.update({key: value for key, value in obj.items() if key not in ("/Length", "/Filter", "/DecodeParms")})
                        form.set_data(nested.get_data())
                        form[NameObject("/Resources")] = updated
                        # Keep resource references in the reader's numbering until
                        # the entire changed branch is cloned into the writer.
                        objects[operands[0]] = form
            operations.append((operands, operator))
        content.operations = operations
        resources[NameObject("/XObject")] = objects
        return content, resources, removed

    # MuPDF decodes the actual image resources; pypdf's JPEG ImageFile helper
    # may re-encode on extraction, introducing another round of JPEG loss.
    if not preview:
        job.checkpoint()
        # Rebuilding just the pages loses outlines and optional-content settings.
        # This can reveal hidden layers even on an entirely unselected page.
        writer.clone_document_from_reader(reader)
    with open_pdf(job) as source_doc:
        for index, page in enumerate(reader.pages):
            job.checkpoint(index*100/len(reader.pages))
            removed = 0
            if index in selected:
                matches = set()
                for ordinal, (xref, mask, width, height) in enumerate(page_images(source_doc[index]), 1):
                    job.checkpoint()
                    if mode == "stream-md5":
                        key, size = stream_key(source_doc, xref, mask, match_mask)
                        matched = samples.get(key)
                        log.append("第 {} 页 · 图片 {} · 对象 {} · {}×{} · {} 字节 · MD5 {}{} · {}".format(
                            index+1, ordinal, xref, width, height, size, key[0] if key else "无原始流",
                            " · 软蒙版 " + (key[1] or "无") if match_mask and key else "",
                            "匹配样本 " + ", ".join(matched) if matched else "未匹配"))
                        if matched:
                            matches.add(xref)
                        continue
                    if (xref, mask) not in scored:
                        scored[xref, mask] = best_match(source_doc, xref, mask, width, height)
                    if scored[xref, mask] is not None:
                        score, label = scored[xref, mask]
                        matches.add(xref)
                        log.append("第 {} 页 · 图片 {} · 匹配分数 {:.2f}%{}".format(
                            index+1, xref, score, " · 匹配样本 " + label if label else ""))
                if matches and page.get_contents() is not None:
                    content, resources, removed = prune(page.get_contents(), page["/Resources"], matches)
                    if removed and not preview:
                        target = writer.pages[index]
                        replacement = DecodedStreamObject()
                        replacement.set_data(content.get_data())
                        target[NameObject("/Contents")] = writer._add_object(replacement.flate_encode())
                        target[NameObject("/Resources")] = resources.clone(writer)
                total += removed
                log.append("第 {} 页：匹配 {} 个图片水印".format(index+1, removed))
    job.checkpoint()
    report = unique(job.outdir / (safe_stem(job.file()) + "_watermark_matches.txt"))
    report.write_text("\n".join(log), encoding="utf-8")
    if preview:
        return Result("找到 {} 个图片水印，原文件未修改。\n".format(total) + "\n".join(log), [report])
    dest = unique(job.outdir / (safe_stem(job.file()) + "_no_watermark.pdf"))
    message = "已移除 {} 个匹配图片水印，原文件保留。".format(total)
    if from_pdf:
        message += " 仅移除图片绘制指令，不用于清除文件中的敏感数据。"
    return Result(message, [_write(writer, dest), report])
