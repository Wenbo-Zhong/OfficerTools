"""Document operations that preserve untouched PDF pages and their text."""
import base64
import io
import json
import math
import os
import re
import shutil
import tempfile
from pathlib import Path

import fitz
from PIL import Image, ImageChops, ImageOps, ImageStat, ImageSequence
from pypdf import PdfReader, PdfWriter, Transformation

from .common import Result, safe_stem, unique
from .pdf import _reader, _write, parse_ranges, _cjk_font


def open_pdf(job):
    doc = fitz.open(str(job.file()))
    if doc.needs_pass and not doc.authenticate(job.opt("password")):
        doc.close()
        raise RuntimeError("请输入正确的 PDF 打开密码。")
    return doc


def page_image(page, dpi):
    pix = page.get_pixmap(dpi=dpi, alpha=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def otsu(image):
    histogram = image.convert("L").histogram()
    count = sum(histogram)
    total = sum(i * n for i, n in enumerate(histogram))
    weight, subtotal, best, threshold = 0, 0, -1, 127
    for i, n in enumerate(histogram):
        weight += n
        subtotal += i * n
        if not weight or weight == count:
            continue
        variance = (subtotal / weight - (total - subtotal) / (count - weight)) ** 2 * weight * (count - weight)
        if variance > best:
            best, threshold = variance, i
    return threshold


def estimate_angle(image, maximum=10, check=lambda: None, method="projection", trim_sample=True):
    if method == "hough":
        from .scan_geometry import hough_angle
        return hough_angle(image, maximum, otsu, check, trim_sample)
    if method != "projection":
        raise ValueError("请选择 hough 或 projection 纠偏算法。")
    maximum = max(0.2, min(90, float(maximum)))
    small = image.convert("L")
    small.thumbnail((900, 900))
    threshold = otsu(small)
    bw = small.point(lambda p: 0 if p <= threshold else 255)
    if ImageStat.Stat(bw).stddev[0] < 2:
        return 0.0
    def score(angle):
        check()
        turned = bw.rotate(angle, resample=Image.Resampling.NEAREST, fillcolor=255)
        rows = list(turned.resize((1, turned.height), Image.Resampling.BOX).getdata())
        return sum((255 - value) ** 2 for value in rows)
    coarse = [round(-maximum + i, 2) for i in range(int(maximum * 2) + 1)] + [0.0]
    angle = max(coarse, key=score)
    fine = [round(angle + i * 0.1, 2) for i in range(-6, 7) if abs(angle + i * .1) <= maximum]
    result = max(fine, key=score)
    return result if abs(result) >= .15 else 0.0


def detect_orientation(image, job):
    """Use OSD, retaining small glyphs on a bounded high-resolution retry."""
    from .common import find_tool, run_cmd
    executable = find_tool(["tesseract"])
    if not executable:
        raise RuntimeError("自动朝向需要 Tesseract 和 osd 模型，请使用完整发布包或安装相应组件。")
    data = Path(executable).parent.parent / "tessdata"
    if not data.is_dir():
        data = Path(executable).parent / "tessdata"
    options = []
    if data.is_dir():
        if not (data / "osd.traineddata").is_file():
            raise RuntimeError("缺少 osd.traineddata 自动朝向模型，请更新完整发布包。")
        options = ["--tessdata-dir", str(data)]
    threshold = job.number("orientation-confidence", 5)
    if not math.isfinite(threshold) or threshold < 0:
        raise ValueError("朝向最低置信度必须是大于或等于 0 的数值。")

    def recognize(path, edge):
        sample = image.copy()
        sample.thumbnail((edge, edge))
        sample.save(path, dpi=(200, 200))
        job.checkpoint()
        try:
            output = run_cmd([executable, str(path.resolve()), "stdout", *options,
                              "-l", "osd", "--psm", "0", "--dpi", "200"])
        except RuntimeError as exc:
            if "Too few characters" in str(exc) or "Empty page" in str(exc):
                return None
            raise
        rotation = re.search(r"(?m)^Rotate:\s*(0|90|180|270)\s*$", output)
        confidence = re.search(r"(?m)^Orientation confidence:\s*([0-9.]+)", output)
        if not rotation or not confidence:
            raise RuntimeError("Tesseract 未返回有效的页面朝向。")
        return int(rotation.group(1)), float(confidence.group(1))

    with tempfile.TemporaryDirectory(prefix="officertools-orientation-") as folder:
        path = Path(folder) / "page.png"
        initial = recognize(path, 2400)
        if initial and initial[1] >= threshold:
            return -initial[0], "朝向顺时针校正 {}°（置信度 {:.2f}）".format(*initial)
        reason = ("朝向置信度 {:.2f}".format(initial[1]) if initial else "文字不足")
        # Upscaling cannot recover missing glyph details. Retry only when the
        # first pass discarded at least a quarter of the available resolution.
        if max(image.size) >= 3000:
            detailed = recognize(path, 4000)
            if initial and detailed and initial[0] != detailed[0]:
                return 0, reason + "；高分辨率复核方向不一致，保留原朝向"
            if detailed and detailed[1] >= threshold:
                confirmation = initial
                if confirmation is None and max(image.size) > 3200:
                    confirmation = recognize(path, 3200)
                    if confirmation and confirmation[1] < threshold:
                        confirmation = None
                if confirmation and confirmation[0] == detailed[0]:
                    return -detailed[0], (
                        "朝向顺时针校正 {}°（高分辨率复核置信度 {:.2f}；{}）"
                        .format(*detailed, reason))
            reason += "；高分辨率复核未获一致的充分依据"
    return 0, reason + "，保留原朝向"


def _trim(image, margin):
    from .scan_geometry import content_box
    return image.crop(content_box(image, margin))


def crop_preserved(page, box, image_size):
    """Change the visible PDF box while keeping original objects and links."""
    from pypdf.generic import NameObject, RectangleObject
    x0, y0, x1, y1 = box
    width, height = image_size
    original = page.cropbox
    sx, sy = float(original.width)/width, float(original.height)/height
    left, bottom = float(original.left), float(original.bottom)
    page[NameObject("/CropBox")] = RectangleObject((
        left+x0*sx, bottom+(height-y1)*sy, left+x1*sx, bottom+(height-y0)*sy))


def render_preserved(page, dpi):
    writer, stream = PdfWriter(), io.BytesIO()
    writer.add_page(page)
    writer.write(stream)
    with fitz.open(stream=stream.getvalue(), filetype="pdf") as document:
        return page_image(document[0], dpi)


class BlankScanPage(ValueError):
    """Every page in a scan operation was skipped as blank."""


def rotate_preserved(page, angle):
    """Expand the visible page and transform annotation rectangles with its content."""
    from pypdf.generic import ArrayObject, FloatObject, NameObject, RectangleObject

    # Include the existing /Rotate in the same transform, including annotations.
    transform = Transformation().rotate(angle - page.rotation)
    box = page.cropbox
    points = [transform.apply_on(point) for point in
              ((box.left, box.bottom), (box.right, box.bottom), (box.right, box.top), (box.left, box.top))]
    left, bottom = min(p[0] for p in points), min(p[1] for p in points)
    right, top = max(p[0] for p in points), max(p[1] for p in points)
    transform = transform.translate(-left, -bottom)
    page.rotation = 0
    page.add_transformation(transform)
    for key in ("/MediaBox", "/CropBox", "/BleedBox", "/TrimBox", "/ArtBox"):
        if key in page or key in ("/MediaBox", "/CropBox"):
            page[NameObject(key)] = RectangleObject((0, 0, right-left, top-bottom))
    for ref in page.get("/Annots", []):
        annotation = ref.get_object()
        if "/Rect" in annotation:
            rect = annotation["/Rect"]
            corners = [transform.apply_on(point) for point in
                       ((rect[0], rect[1]), (rect[2], rect[1]), (rect[2], rect[3]), (rect[0], rect[3]))]
            annotation[NameObject("/Rect")] = RectangleObject((
                min(p[0] for p in corners), min(p[1] for p in corners),
                max(p[0] for p in corners), max(p[1] for p in corners)))
        if "/QuadPoints" in annotation:
            values = annotation["/QuadPoints"]
            annotation[NameObject("/QuadPoints")] = ArrayObject([
                FloatObject(value) for i in range(0, len(values), 2)
                for value in transform.apply_on((values[i], values[i+1]))])


def publish_scan(job, path, dest, revision):
    if not job.flag("replace-original"):
        return [dest], "原文件保留"
    backup_dir = Path(job.opt("backup-dir")) if job.opt("backup-dir") else path.parent / "OfficerTools备份"
    if backup_dir.resolve() == path.parent.resolve():
        raise ValueError("备份目录必须与原文件目录分开。处理结果已保存在输出目录。")
    backup_dir.mkdir(parents=True, exist_ok=True)
    if (path.stat().st_size, path.stat().st_mtime_ns) != revision:
        raise OSError("原文件在处理期间已变化，未覆盖。处理结果已保存在输出目录。")
    backup = unique(backup_dir / path.name)
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".officertools-") as folder:
        staged = Path(folder) / path.name
        shutil.copy2(dest, staged)
        shutil.copy2(path, backup)
        if (path.stat().st_size, path.stat().st_mtime_ns) != revision:
            raise OSError("原文件在备份期间已变化，未覆盖。")
        job.checkpoint()
        os.replace(staged, path)
    return [path, backup], "已覆盖原文件，原件已备份到 " + str(backup)


def scan_process(job, *, preview_page=None):
    from .scan_geometry import SMALL_ANGLE, midline_sample, midline_size, centered_box, content_box
    path = job.file()
    info = path.stat()
    revision = (info.st_size, info.st_mtime_ns)
    dpi = max(72, min(600, int(job.number("dpi", 200))))
    is_tiff = path.suffix.lower() in (".tif", ".tiff")
    source = Image.open(path) if is_tiff else open_pdf(job)
    count = getattr(source, "n_frames", 1) if is_tiff else len(source)
    chosen = set(parse_ranges(job.opt("ranges"), count))
    writer, frames, log = PdfWriter(), [], []
    reader = None if is_tiff else _reader(path, job.opt("password"))
    scan_color = job.opt("scan-color", "original")
    removed = 0
    if preview_page is not None and not 0 <= preview_page < count:
        source.close()
        raise ValueError("页码超出文件范围。")
    indexes = range(count) if preview_page is None else (preview_page,)
    try:
        for n in indexes:
            job.checkpoint(n * 100 / count, "第 {} / {} 页".format(n + 1, count))
            if is_tiff:
                source.seek(n)
                image = source.copy() if source.mode == "L" else source.convert("RGB")
            else:
                image = page_image(source[n], dpi) if n in chosen else None
            if n not in chosen:
                if is_tiff:
                    frames.append(image)
                else:
                    writer.add_page(reader.pages[n])
                continue
            image_objects = (not is_tiff and job.tool == "pdf-deskew"
                             and job.opt("mode", "preserve") == "images")
            if not image_objects and min(image.size) < job.number("min-edge", 0):
                if is_tiff:
                    frames.append(image)
                else:
                    writer.add_page(reader.pages[n])
                continue
            if job.flag("drop-blank"):
                histogram = image.convert("L").histogram()
                if sum(histogram[:235]) <= image.width * image.height * .0005:
                    removed += 1
                    continue
            if image_objects:
                from .scan_pdf_images import deskew_images
                page = writer.add_page(reader.pages[n])
                log.extend(deskew_images(page, writer, job, n+1, estimate_angle, detect_orientation, otsu))
                continue
            angle = 0
            if job.tool == "pdf-deskew":
                orientation = 0
                if job.flag("auto-orient"):
                    orientation, message = detect_orientation(image, job)
                    log.append("第 {} 页：{}".format(n + 1, message))
                    if orientation:
                        image = image.rotate(orientation, expand=True, fillcolor="white")
                sample = midline_sample(image) if job.flag("midline") else image
                skew = estimate_angle(sample, job.number("max-angle", 10), job.checkpoint,
                                      job.opt("deskew-method", "hough"), trim_sample=not job.flag("midline"))
                if abs(skew) <= SMALL_ANGLE:
                    skew = 0
                angle = skew + orientation
                log.append("第 {} 页：校正角度 {:.1f}°".format(n + 1, angle))
                target = midline_size(*image.size, skew, job.checkpoint) if job.flag("crop-pages") and skew else None
                if job.flag("crop-pages") and skew:
                    log.append("第 {} 页：{}".format(n+1, "页面裁剪目标 {}×{}".format(*target) if target else "页面裁剪尺寸无解，保留普通旋转"))
                if (not is_tiff and scan_color == "original"
                        and job.opt("mode", "preserve") == "preserve"):
                    page = reader.pages[n]
                    rotate_preserved(page, angle)
                    if target or job.flag("trim"):
                        rendered = render_preserved(page, dpi)
                        if target:
                            region = centered_box(rendered.size, target)
                            crop_preserved(page, region, rendered.size)
                            rendered = rendered.crop(region)
                        if job.flag("trim"):
                            crop_preserved(page, content_box(rendered, max(0, int(job.number("margin", 12)))), rendered.size)
                    writer.add_page(page)
                    continue
                interpolation = {"fast": "fast", "nearest": Image.Resampling.NEAREST, "bilinear": Image.Resampling.BILINEAR,
                                 "bicubic": Image.Resampling.BICUBIC}.get(job.opt("interpolation", "bicubic"))
                if interpolation is None:
                    raise ValueError("请选择有效的旋转插值方式。")
                if skew:
                    from .scan_rotation import rotate_scan
                    from .scan_shear import rotate_crop_scan
                    from .scan_encoding import rotation_fill
                    image = (rotate_crop_scan(image, skew, job.checkpoint, fill=rotation_fill(job)) if target else
                             rotate_scan(image, skew, interpolation, job.checkpoint, fill=rotation_fill(job)))
                if target:
                    image = image.crop(centered_box(image.size, target))
                if scan_color == "gray":
                    image = image.convert("L")
                elif scan_color == "mono":
                    gray = image.convert("L")
                    threshold = otsu(gray)
                    image = gray.point(lambda p: 255 if p > threshold else 0, mode="1")
            else:
                gray = image.convert("L")
                mode = job.opt("bw-mode", "auto")
                if mode == "gray":
                    image = gray
                elif mode == "dither":
                    image = gray.convert("1", dither=Image.Dither.FLOYDSTEINBERG)
                else:
                    threshold = otsu(gray) if mode == "auto" else int(job.number("threshold", 160))
                    if not 0 <= threshold <= 255:
                        raise RuntimeError("阈值必须在 0 到 255 之间。")
                    image = gray.point(lambda p: 255 if p > threshold else 0, mode="1")
            if job.flag("trim"):
                image = _trim(image, max(0, int(job.number("margin", 12))))
            if is_tiff:
                frames.append(image)
            else:
                blob = io.BytesIO()
                image.save(blob, format="PDF", resolution=dpi, quality=max(10, min(100, int(job.number("quality", 92)))))
                blob.seek(0)
                writer.add_page(PdfReader(blob).pages[0])
        dest = job.outdir / (safe_stem(path) + ("_deskew" if job.tool == "pdf-deskew" else "_bw") + (".tiff" if is_tiff else ".pdf"))
        if removed == len(indexes):
            raise BlankScanPage("所有页面都被判定为空白，未生成输出。")
        if is_tiff:
            frames[0].save(dest, save_all=True, append_images=frames[1:], compression="tiff_lzw", dpi=(dpi,dpi))
        else:
            _write(writer, dest)
    finally:
        source.close()
    outputs, disposition = publish_scan(job, path, dest, revision) if preview_page is None else ([dest], "仅预览")
    return Result("已处理 {} 页，跳过 {} 个空白页，{}。\n".format(len(chosen), removed, disposition) + "\n".join(log), outputs)


def scan_preview(job, page_number):
    """Render the selected input page and the actual single-page export."""
    index = page_number - 1
    path = job.file()
    is_tiff = path.suffix.lower() in (".tif", ".tiff")
    with (Image.open(path) if is_tiff else open_pdf(job)) as source:
        count = source.n_frames if is_tiff else len(source)
        if not 0 <= index < count:
            raise ValueError("请输入 1 到 {} 之间的页码。".format(count))
        if is_tiff:
            source.seek(index)
            before = source.convert("RGB")
        else:
            before = page_image(source[index], 110)
        before.thumbnail((700, 800))
    try:
        result = scan_process(job, preview_page=index)
    except BlankScanPage:
        return before, None, "此页被判定为空白，批量输出时会跳过。"
    with (Image.open(result.files[0]) if is_tiff else fitz.open(result.files[0])) as source:
        after = source.convert("RGB") if is_tiff else page_image(source[0], 110)
        after.thumbnail((700, 800))
    if index not in parse_ranges(job.opt("ranges"), count):
        message = "此页不在处理范围内，批量输出时会原样保留。"
    else:
        message = next((line for line in result.message.splitlines() if "°" in line),
                       "此页保留原样，请检查短边过滤设置。")
    return before, after, message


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
        from .common import Job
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
    from pypdf.generic import ContentStream, DictionaryObject, NameObject, DecodedStreamObject
    from .image_match import similarity

    with Image.open(job.file("sample")) as source:
        sample = ImageOps.exif_transpose(source).convert("RGBA")
    reader = _reader(job.file(), job.opt("password"))
    writer = PdfWriter()
    selected = set(parse_ranges(job.opt("ranges"), len(reader.pages)))
    preview = job.flag("preview") if job.opt("preview") else True
    mode = job.opt("match", "exact")
    threshold = job.number("similarity", 97)
    if mode not in ("exact", "similar") or not 80 <= threshold <= 100:
        raise ValueError("请选择有效匹配方式，相似度须为 80～100。")
    log = []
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
        for operands, operator in content.operations:
            job.checkpoint()
            if operator == b"Do" and operands[0] in objects:
                ref = objects.raw_get(operands[0])
                obj = ref.get_object()
                if getattr(ref, "idnum", None) in matches:
                    removed += 1
                    continue
                if obj.get("/Subtype") == "/Form":
                    nested, updated, count = prune(obj, obj.get("/Resources", resources), matches, depth+1)
                    if count:
                        form = DecodedStreamObject()
                        form.update({key: value for key, value in obj.items() if key not in ("/Length", "/Filter", "/DecodeParms")})
                        form.set_data(nested.get_data())
                        form[NameObject("/Resources")] = updated
                        objects[operands[0]] = writer._add_object(form.clone(writer))
                        removed += count
            operations.append((operands, operator))
        content.operations = operations
        resources[NameObject("/XObject")] = objects
        return content, resources, removed

    # MuPDF decodes the actual image resources; pypdf's JPEG ImageFile helper
    # may re-encode on extraction, introducing another round of JPEG loss.
    with open_pdf(job) as source_doc:
        for index, page in enumerate(reader.pages):
            job.checkpoint(index*100/len(reader.pages))
            removed = 0
            if index in selected:
                matches = set()
                for entry in source_doc[index].get_images(full=True):
                    xref, mask = entry[:2]
                    if not xref:
                        continue
                    pix = fitz.Pixmap(source_doc, xref)
                    if pix.colorspace and pix.colorspace.n != 3:
                        pix = fitz.Pixmap(fitz.csRGB, pix)
                    if mask:
                        pix = fitz.Pixmap(pix, fitz.Pixmap(source_doc, mask))
                    image = Image.frombytes("RGBA" if pix.alpha else "RGB", (pix.width, pix.height), pix.samples).convert("RGBA")
                    exact = image.size == sample.size and image.tobytes() == sample.tobytes()
                    score = 100. if exact else similarity(sample, image) if mode == "similar" else 0.
                    if exact or mode == "similar" and score >= threshold:
                        matches.add(xref)
                        log.append("第 {} 页 · 图片 {} · 匹配分数 {:.2f}%".format(index+1, xref, score))
                if matches and page.get_contents() is not None:
                    content, resources, removed = prune(page.get_contents(), page["/Resources"], matches)
                    if not preview:
                        page[NameObject("/Contents")] = content
                        page[NameObject("/Resources")] = resources
                total += removed
                log.append("第 {} 页：匹配 {} 个图片水印".format(index+1, removed))
            writer.add_page(page)
    report = job.outdir / (safe_stem(job.file()) + "_watermark_matches.txt")
    report.write_text("\n".join(log), encoding="utf-8")
    if preview:
        return Result("找到 {} 个图片水印，原文件未修改。\n".format(total) + "\n".join(log), [report])
    dest = job.outdir / (safe_stem(job.file()) + "_no_watermark.pdf")
    return Result("已移除 {} 个匹配图片水印，原文件保留。".format(total), [_write(writer, dest), report])


def page_master(job):
    reader = _reader(job.file(), job.opt("password"))
    order = job.opt("order") or "1-{}".format(len(reader.pages))
    writer = PdfWriter()
    for token in order.replace("，", ",").split(","):
        if token.strip().lower() in ("blank", "空白", "0"):
            p = reader.pages[0]
            writer.add_blank_page(width=float(p.mediabox.width),height=float(p.mediabox.height))
        else:
            for i in parse_ranges(token, len(reader.pages)):
                writer.add_page(reader.pages[i])
    dest = job.outdir / (safe_stem(job.file())+"_reordered.pdf")
    return Result("已编排 {} 页。".format(len(writer.pages)), [_write(writer,dest)])


def page_cut(job):
    reader = _reader(job.file(), job.opt("password"))
    rows, cols = int(job.number("rows",2)), int(job.number("cols",1))
    if not (1 <= rows <= 20 and 1 <= cols <= 20):
        raise RuntimeError("行列数需在 1 到 20 之间。")
    writer = PdfWriter()
    chosen = set(parse_ranges(job.opt("ranges"),len(reader.pages)))
    import copy
    for n,page in enumerate(reader.pages):
        job.checkpoint(n*100/len(reader.pages))
        if n not in chosen:
            writer.add_page(page)
            continue
        page.transfer_rotation_to_content()
        b=page.mediabox
        for row in range(rows):
            for col in range(cols):
                new=copy.deepcopy(page)
                from pypdf.generic import RectangleObject
                box=RectangleObject((float(b.left)+b.width*col/cols, float(b.top)-b.height*(row+1)/rows,
                                     float(b.left)+b.width*(col+1)/cols,float(b.top)-b.height*row/rows))
                new.mediabox=box
                new.cropbox=box
                writer.add_page(new)
    return Result("已切成 {} 页。".format(len(writer.pages)),[_write(writer,job.outdir/(safe_stem(job.file())+"_cut.pdf"))])


def add_links(job):
    from PIL import ImageColor
    with open_pdf(job) as doc:
        values=[float(v.strip()) for v in job.opt("rect","36,36,250,90").split(",")]
        if len(values)!=4 or values[2]<=values[0] or values[3]<=values[1]:
            raise RuntimeError("链接区域格式：左,上,右,下，单位为点。")
        url=job.opt("url")
        kind = job.opt("link-kind", "url")
        if kind == "url" and not url:
            raise RuntimeError("请输入链接地址。")
        target = int(job.number("target-page", 1)) - 1
        if kind not in ("url", "page") or (kind == "page" and not 0 <= target < len(doc)):
            raise ValueError("链接类型或目标页码无效。")
        width = job.number("border-width", 0)
        if not math.isfinite(width) or not 0 <= width <= 20:
            raise ValueError("链接边框宽度需在 0 到 20 点之间。")
        colors = tuple(value/255 for value in ImageColor.getrgb(job.opt("border-color", "#0000ff")))
        styles = {"solid": "S", "dashed": "D", "underline": "U", "inset": "I", "beveled": "B"}
        style = styles.get(job.opt("border-style", "solid"))
        if style is None:
            raise ValueError("请选择有效的链接边框样式。")
        for i in parse_ranges(job.opt("ranges"),len(doc)):
            job.checkpoint()
            page = doc[i]
            visible = fitz.Rect(values)
            if visible.is_infinite or visible.is_empty or not page.rect.contains(visible):
                raise ValueError("链接矩形必须位于第 {} 页的可见范围内。".format(i+1))
            link = {"from": visible * page.derotation_matrix}
            link.update({"kind": fitz.LINK_URI, "uri": url} if kind == "url" else
                        {"kind": fitz.LINK_GOTO, "page": target, "to": fitz.Point(0, 0)})
            existing = {item["xref"] for item in page.get_links()}
            page.insert_link(link)
            page = doc.reload_page(page)
            xref = next(item["xref"] for item in page.get_links() if item["xref"] not in existing)
            doc.xref_set_key(xref, "C", "[{}]".format(" ".join(str(value) for value in colors)))
            doc.xref_set_key(xref, "BS", "<< /W {} /S /{}{} >>".format(width, style, " /D [3 2]" if style == "D" else ""))
            doc.xref_set_key(xref, "H", "/I")
        dest=job.outdir/(safe_stem(job.file())+"_links.pdf")
        doc.save(str(dest),garbage=4,deflate=True)
    return Result("已添加可点击链接。",[dest])


def to_html(job):
    visual = job.opt("html-mode", "text") == "visual"
    with open_pdf(job) as doc:
        chosen=parse_ranges(job.opt("ranges"),len(doc))
        parts=[]
        for position, n in enumerate(chosen):
            job.checkpoint(position * 100 / len(chosen))
            page = doc[n]
            if visual:
                from .pdf_layout import selectable_svg
                svg = page.get_svg_image(text_as_path=True).encode("utf-8")
                image = base64.b64encode(svg).decode("ascii")
                parts.append('<div id="page{}" style="width:{}pt;height:{}pt"><img '
                             'style="width:100%;height:100%" alt="第 {} 页" '
                             'src="data:image/svg+xml;base64,{}">{}<br></div>'.format(
                                 n + 1, page.rect.width, page.rect.height, n + 1, image, selectable_svg(page)))
            else:
                parts.append(page.get_text("html").replace('id="page0"','id="page{}"'.format(n+1)))
        from html import escape
        dest=job.outdir/(safe_stem(job.file())+".html")
        dest.write_text("<!doctype html><meta charset='utf-8'><title>"+escape(job.file().name)+"</title><style>body{background:#eee}div[id^=page]{position:relative;background:white;margin:20px auto;box-shadow:0 2px 10px #bbb;overflow:hidden}div[id^=page] p{position:absolute;margin:0;white-space:pre}div[id^=page] img{position:absolute}.selection{position:absolute;inset:0;width:100%;height:100%}.selection text{cursor:text;pointer-events:all}::selection{background:#80bfff80}@media print{body{background:white}div[id^=page]{margin:0;box-shadow:none;break-after:page}}</style>"+"\n".join(parts),encoding="utf-8")
    message = "已导出保留矢量外观且可选择文字的 HTML。" if visual else "已导出含文字位置、字体和图片的 HTML。"
    return Result(message, [dest])


def _edge_blocks(page):
    height = page.rect.height
    candidates = {"header": [], "footer": []}
    for x0, y0, x1, y1, text, block_no, kind in page.get_text("blocks"):
        label = " ".join(text.split())
        if kind or not label or len(label) > 140:
            continue
        edge = "header" if y1 <= height * .075 else "footer" if y0 >= height * .925 else None
        if edge:
            signature = re.sub(r"\d+", "#", label)
            candidates[edge].append((signature, label, block_no, (x0, y0, x1, y1)))
    return candidates


def _reading_bands(elements, width, height):
    """Infer two to six columns from actual gaps, allowing unequal positions."""
    intervals = sorted((item[0][0], item[0][2]) for item in elements
                       if item[0][2]-item[0][0] <= width*.45)
    clusters = []
    gap = max(6, width*.025)
    for start, end in intervals:
        if clusters and start-clusters[-1][1] < gap:
            clusters[-1][1] = max(end, clusters[-1][1])
        else:
            clusters.append([start, end])
    if not 2 <= len(clusters) <= 6:
        return (elements,)
    cuts = [(left[1]+right[0])/2 for left, right in zip(clusters, clusters[1:])]
    if any(any(item[0][0] < cut < item[0][2] for cut in cuts) for item in elements):
        return (elements,)
    columns = [[] for _ in clusters]
    for item in elements:
        columns[sum(item[0][0] >= cut for cut in cuts)].append(item)
    if any(not column for column in columns):
        return (elements,)
    overlap = min(max(item[0][3] for item in column) for column in columns)
    overlap -= max(min(item[0][1] for item in column) for column in columns)
    return tuple(columns) if overlap >= height*.06 else (elements,)


def _reading_sections(elements, width, height):
    """Restart column detection around full-width headings, tables and figures."""
    narrow = [item for item in elements if item[0][2]-item[0][0] <= width*.45]
    bands = _reading_bands(narrow, width, height)
    if len(bands) <= 1:
        return [[elements]] if elements else []
    edges = [(min(item[0][0] for item in band), max(item[0][2] for item in band)) for band in bands]
    cuts = [(left[1]+right[0])/2 for left, right in zip(edges, edges[1:])]
    wide = sorted((item for item in elements if any(item[0][0] < cut < item[0][2] for cut in cuts)),
                  key=lambda item: item[0][1])
    pending, groups = list(elements), []
    for divider in wide:
        before = [item for item in pending if item[0][3] <= divider[0][1]+1 and item is not divider]
        if before:
            groups.append(before)
            pending = [item for item in pending if not any(item is old for old in before)]
        if any(item is divider for item in pending):
            # Overlapping material cannot safely be split into columns.
            overlap = [item for item in pending if item[0][1] < divider[0][3] and item[0][3] > divider[0][1]]
            groups.append(overlap)
            pending = [item for item in pending if not any(item is old for old in overlap)]
    if pending:
        groups.append(pending)
    result = []
    for group in groups:
        bounds_height = max(item[0][3] for item in group)-min(item[0][1] for item in group)
        bands = _reading_bands(group, width, min(height, max(50, bounds_height)))
        result.append(list(bands))
    return result


def to_docx(job):
    from docx import Document
    from docx.shared import Pt
    from docx.enum.section import WD_SECTION_START
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
    from docx.oxml.ns import qn
    document=Document()
    with open_pdf(job) as doc:
        indexes=parse_ranges(job.opt("ranges"),len(doc))
        if job.opt("word-mode", "flow") == "positioned":
            from .pdf_layout import positioned_word
            document = positioned_word(job, doc, indexes)
            dest = unique(job.outdir/(safe_stem(job.file())+".docx"))
            document.save(str(dest))
            warning = ("第 {} 页含依赖背景的混合或未知结构，保留整页外观及隐藏可编辑文字。".format(
                "、".join(document._pdf_fallback_pages)) if document._pdf_fallback_pages else "")
            if document._pdf_appearance_pages:
                warning += "第 {} 页的特殊对象单独保留为透明图片，相关文字保留为隐藏可编辑文本。".format(
                    "、".join(document._pdf_appearance_pages))
                if document._pdf_appearance_reasons:
                    warning += "保留局部图片的原因：{}。".format("；".join(document._pdf_appearance_reasons))
            if document._pdf_rotated_pages:
                warning += "第 {} 页保留原生旋转文本框；LibreOffice 目前会忽略框内文字旋转，请在 Microsoft Word 中核对。".format(
                    "、".join(map(str, document._pdf_rotated_pages)))
            return Result("已按页面位置导出可编辑文本框、矢量裁剪/镂空/虚线、原生轴向渐变、径向色带与独立图片。"
                          +warning+document._pdf_font_report, [dest])
        from .pdf_fonts import PdfFonts
        fonts = PdfFonts(doc, indexes, job.flag("embed-fonts", True))
        edges = {}
        frequencies = {}
        for n in indexes:
            job.checkpoint()
            edges[n] = _edge_blocks(doc[n])
            for edge, candidates in edges[n].items():
                for signature in {item[0] for item in candidates}:
                    frequencies[edge, signature] = frequencies.get((edge, signature), 0) + 1

        def columns(section, count):
            column_element = section._sectPr.find(qn("w:cols"))
            column_element.set(qn("w:num"), str(count))
            column_element.set(qn("w:space"), "720")

        for k,n in enumerate(indexes):
            job.checkpoint(k*100/len(indexes),"转换第 {} 页".format(n+1))
            page=doc[n]
            section=document.sections[0] if k==0 else document.add_section(WD_SECTION_START.NEW_PAGE)
            section.page_width=Pt(page.rect.width)
            section.page_height=Pt(page.rect.height)
            columns(section, 1)
            for attr in ("left_margin","right_margin","top_margin","bottom_margin"):
                setattr(section,attr,Pt(24))
            from .pdf_layout import detected_tables
            tables = detected_tables(page, job.opt("table-strategy", "auto"))
            moved = set()
            for edge, candidates in edges[n].items():
                region = getattr(section, edge)
                region.is_linked_to_previous = False
                setattr(section, edge + "_distance", Pt(8))
                matching = [item for item in candidates if frequencies[edge, item[0]] >= 2]
                if matching:
                    setattr(section, "top_margin" if edge == "header" else "bottom_margin",
                            Pt(max(24, len(matching) * 14 + 10)))
                for index, (_, text, number, box) in enumerate(sorted(matching, key=lambda item: item[3][1])):
                    paragraph = region.paragraphs[0] if not index else region.add_paragraph()
                    paragraph.paragraph_format.space_after = Pt(0)
                    paragraph.add_run(text).font.size = Pt(9)
                    center = (box[0] + box[2]) / (2 * page.rect.width)
                    if .4 <= center <= .6:
                        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    elif center > .6:
                        paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                    moved.add(number)
            elements = [(block["bbox"], "block", block)
                        for block in page.get_text("dict")["blocks"] if block.get("number") not in moved]
            fonts.apply(n, [item[2] for item in elements])
            elements = [item for item in elements if item[2]["type"] != 0 or
                        not all(any(fitz.Rect(table.bbox).contains((fitz.Rect(span["bbox"]).tl+fitz.Rect(span["bbox"]).br)/2)
                                    for table in tables)
                                for line in item[2].get("lines", []) for span in line["spans"])]
            elements.extend((table.bbox, "table", table) for table in tables)
            groups = _reading_sections(elements, page.rect.width, page.rect.height)
            def write_element(kind, block, width):
                if kind == "table":
                    from .pdf_layout import word_table
                    word_table(document, block)
                    return
                if block["type"]==1:
                    try:
                        document.add_picture(io.BytesIO(block["image"]),width=Pt(min(block["width"],width)))
                    except Exception:
                        image=Image.open(io.BytesIO(block["image"])).convert("RGB")
                        blob=io.BytesIO(); image.save(blob,"PNG"); blob.seek(0)
                        document.add_picture(blob,width=Pt(min(block["width"],width)))
                    return
                p = None
                for line in block.get("lines",[]):
                    visible_spans = []
                    for span in line["spans"]:
                        bounds = fitz.Rect(span["bbox"])
                        center = (bounds.tl + bounds.br) / 2
                        if not any(fitz.Rect(table.bbox).contains(center) for table in tables):
                            visible_spans.append(span)
                    if not visible_spans:
                        continue
                    if p is None:
                        p = document.add_paragraph()
                        p.paragraph_format.space_after = Pt(3)
                    elif p.runs:
                        p.add_run().add_break()
                    for span in visible_spans:
                        run=p.add_run(span["text"])
                        from .pdf_layout import set_run
                        set_run(run, span)
            previous_columns = 1
            for group in groups:
                if previous_columns != len(group):
                    section = document.add_section(WD_SECTION_START.CONTINUOUS)
                    columns(section, len(group))
                previous_columns = len(group)
                for index, band in enumerate(group):
                    if index:
                        document.add_paragraph().add_run().add_break(WD_BREAK.COLUMN)
                    available = max(12, (page.rect.width - 48 - 36*(len(group)-1))/len(group))
                    for _, kind, block in sorted(band, key=lambda item: (item[0][1], item[0][0])):
                        write_element(kind, block, available)
        fonts.word(document)
        dest=job.outdir/(safe_stem(job.file())+".docx")
        document.save(str(dest))
    return Result("已导出可编辑文字、图片和检测到的表格、多栏及重复页眉页脚。"
                  "文字推断表格与复杂版式需校对。"+fonts.report(), [dest])
