"""Document operations that preserve untouched PDF pages and their text."""
import base64
import io
import json
import math
import re
import tempfile
from pathlib import Path

import fitz
from PIL import Image, ImageChops, ImageOps, ImageStat, ImageSequence
from pypdf import PdfReader, PdfWriter, Transformation

from .common import Result, safe_stem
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


def estimate_angle(image, maximum=10, check=lambda: None):
    maximum = max(0.2, min(45, float(maximum)))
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


def _trim(image, margin):
    gray = image.convert("L")
    box = gray.point(lambda p: 255 if p < 245 else 0).getbbox()
    if not box:
        return image
    x0, y0, x1, y1 = box
    return image.crop((max(0, x0-margin), max(0, y0-margin), min(image.width, x1+margin), min(image.height, y1+margin)))


class BlankScanPage(ValueError):
    """Every page in a scan operation was skipped as blank."""


def scan_process(job, *, preview_page=None):
    path = job.file()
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
                image = source.convert("RGB")
            else:
                image = page_image(source[n], dpi) if n in chosen else None
            if n not in chosen:
                if is_tiff:
                    frames.append(image)
                else:
                    writer.add_page(reader.pages[n])
                continue
            if min(image.size) < job.number("min-edge", 0):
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
            angle = 0
            if job.tool == "pdf-deskew":
                angle = estimate_angle(image, job.number("max-angle", 10), job.checkpoint)
                log.append("第 {} 页：校正角度 {:.1f}°".format(n + 1, angle))
                if (not is_tiff and scan_color == "original"
                        and job.opt("mode", "preserve") == "preserve" and not job.flag("trim")):
                    page = reader.pages[n]
                    page.transfer_rotation_to_content()
                    # Image y points down; PDF y points up. Rotate about the page centre.
                    w, h = float(page.mediabox.width), float(page.mediabox.height)
                    page.add_transformation(Transformation().translate(-w/2, -h/2).rotate(angle).translate(w/2, h/2))
                    writer.add_page(page)
                    continue
                image = image.rotate(angle, Image.Resampling.BICUBIC, expand=True, fillcolor="white")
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
        return Result("已处理 {} 页，跳过 {} 个空白页，原文件保留。\n".format(len(chosen), removed) + "\n".join(log), [dest])
    finally:
        source.close()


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


WATERMARK_FIELDS = {"text", "image", "width", "size", "angle", "color", "position", "opacity", "tile", "parity"}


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
        w, h = float(page.mediabox.width), float(page.mediabox.height)
        stamp = io.BytesIO()
        canvas = Canvas(stamp, pagesize=(w, h))
        for layer in active:
            canvas.saveState()
            opacity = max(0, min(1, layer.number("opacity", .18)))
            canvas.setFillAlpha(opacity)
            canvas.setStrokeAlpha(opacity)
            if layer.opt("image"):
                im = Image.open(layer.file("image")).convert("RGBA")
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
            blob = io.BytesIO()
            im.save(blob, "PNG")
            position = layer.opt("position", "center")
            x = 24 + sw/2 if "left" in position else w-24-sw/2 if "right" in position else w/2
            y = 24 + sh/2 if "bottom" in position else h-24-sh/2 if "top" in position else h/2
            points = [(x,y)]
            if layer.flag("tile"):
                points = [(x,y) for x in range(0,int(w)+1,max(80,int(sw+60))) for y in range(0,int(h)+1,max(80,int(sh+80)))]
            for x,y in points:
                canvas.saveState()
                canvas.translate(x,y)
                canvas.rotate(layer.number("angle", 0))
                canvas.drawImage(ImageReader(blob),-sw/2,-sh/2,width=sw,height=sh,mask="auto")
                canvas.restoreState()
            canvas.restoreState()
        canvas.save()
        stamp.seek(0)
        page.merge_page(PdfReader(stamp).pages[0])
        writer.add_page(page)
    dest = job.outdir / (safe_stem(job.file()) + "_watermark.pdf")
    return Result("已添加水印。", [_write(writer,dest)])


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
    with open_pdf(job) as doc:
        values=[float(v.strip()) for v in job.opt("rect","36,36,250,90").split(",")]
        if len(values)!=4 or values[2]<=values[0] or values[3]<=values[1]:
            raise RuntimeError("链接区域格式：左,上,右,下，单位为点。")
        url=job.opt("url")
        if not url:
            raise RuntimeError("请输入链接地址。")
        for i in parse_ranges(job.opt("ranges"),len(doc)):
            doc[i].insert_link({"kind":fitz.LINK_URI,"from":fitz.Rect(values),"uri":url})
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
                svg = page.get_svg_image(text_as_path=True).encode("utf-8")
                image = base64.b64encode(svg).decode("ascii")
                parts.append('<div id="page{}" style="width:{}pt;height:{}pt"><img '
                             'style="width:100%;height:100%" alt="第 {} 页" '
                             'src="data:image/svg+xml;base64,{}"></div>'.format(
                                 n + 1, page.rect.width, page.rect.height, n + 1, image))
            else:
                parts.append(page.get_text("html").replace('id="page0"','id="page{}"'.format(n+1)))
        from html import escape
        dest=job.outdir/(safe_stem(job.file())+".html")
        dest.write_text("<!doctype html><meta charset='utf-8'><title>"+escape(job.file().name)+"</title><style>body{background:#eee}div[id^=page]{position:relative;background:white;margin:20px auto;box-shadow:0 2px 10px #bbb;overflow:hidden}div[id^=page] p{position:absolute;margin:0;white-space:pre}div[id^=page] img{position:absolute}</style>"+"\n".join(parts),encoding="utf-8")
    message = "已导出矢量页面 HTML。" if visual else "已导出含文字位置、字体和图片的 HTML。"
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
    """Find a body gutter between two overlapping streams of editable content."""
    middle = width / 2
    gap = max(6, width * .025)
    left = [item for item in elements if item[0][2] <= middle - gap]
    right = [item for item in elements if item[0][0] >= middle + gap]
    if not left or not right:
        return (elements,)
    left, right = left[:], right[:]
    overlap = min(max(item[0][3] for item in column) for column in (left, right))
    overlap -= max(min(item[0][1] for item in column) for column in (left, right))
    if overlap < height * .06:
        return (elements,)
    start = min(item[0][1] for item in left + right)
    stop = max(item[0][3] for item in left + right)
    wide = [item for item in elements if item[0][2] > middle - gap and item[0][0] < middle + gap]
    if any(item[0][3] > start + 1 and item[0][1] < stop - 1 for item in wide):
        return (elements,)
    return ([item for item in wide if item[0][3] <= start + 1],
            left, right, [item for item in wide if item[0][3] > start + 1])


def to_docx(job):
    from docx import Document
    from docx.shared import Pt
    from docx.enum.section import WD_SECTION_START
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
    from docx.oxml.ns import qn
    document=Document()
    with open_pdf(job) as doc:
        indexes=parse_ranges(job.opt("ranges"),len(doc))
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

        for k,n in enumerate(indexes):
            job.checkpoint(k*100/len(indexes),"转换第 {} 页".format(n+1))
            page=doc[n]
            section=document.sections[0] if k==0 else document.add_section(WD_SECTION_START.NEW_PAGE)
            section.page_width=Pt(page.rect.width)
            section.page_height=Pt(page.rect.height)
            columns(section, 1)
            for attr in ("left_margin","right_margin","top_margin","bottom_margin"):
                setattr(section,attr,Pt(24))
            tables = [table for table in page.find_tables().tables
                      if table.row_count >= 2 and table.col_count >= 2]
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
            elements.extend((table.bbox, "table", table) for table in tables)
            bands = _reading_bands(elements, page.rect.width, page.rect.height)
            def write_element(kind, block, width):
                if kind == "table":
                    rows = block.extract()
                    rendered = document.add_table(rows=len(rows), cols=block.col_count)
                    rendered.style = "Table Grid"
                    for row_index, row in enumerate(rows):
                        for column, value in enumerate(row):
                            rendered.cell(row_index, column).text = value or ""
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
                        run.font.size=Pt(span["size"])
                        run.bold=bool(span["flags"] & 16)
                        run.italic=bool(span["flags"] & 2)
                        run.font.name=span["font"]
            for band_index, band in enumerate(bands):
                if len(bands) == 4 and band_index == 1:
                    if bands[0]:
                        section = document.add_section(WD_SECTION_START.CONTINUOUS)
                    columns(section, 2)
                if len(bands) == 4 and band_index == 2:
                    document.add_paragraph().add_run().add_break(WD_BREAK.COLUMN)
                if len(bands) == 4 and band_index == 3 and band:
                    section = document.add_section(WD_SECTION_START.CONTINUOUS)
                    columns(section, 1)
                available = max(12, page.rect.width - 48)
                if len(bands) == 4 and band_index in (1, 2):
                    available = max(12, (available - 36) / 2)
                for _, kind, block in sorted(band, key=lambda item: (item[0][1], item[0][0])):
                    write_element(kind, block, available)
        dest=job.outdir/(safe_stem(job.file())+".docx")
        document.save(str(dest))
    return Result("已导出可编辑文字、图片和检测到的表格、双栏及重复页眉页脚。复杂版式可能需要手动调整。", [dest])
