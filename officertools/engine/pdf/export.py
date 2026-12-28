"""Export operations."""
from __future__ import annotations

import base64
import io
from pathlib import Path
import re
import tempfile
import fitz
from PIL import Image
from officertools.engine.common import Result, safe_stem, unique
from officertools.engine.pdf.basic import parse_ranges
from .document import open_pdf

def to_html(job):
    visual = job.opt("html-mode", "text") == "visual"
    with open_pdf(job) as doc:
        chosen=parse_ranges(job.opt("ranges"),len(doc))
        parts=[]
        for position, n in enumerate(chosen):
            job.checkpoint(position * 100 / len(chosen))
            page = doc[n]
            if visual:
                from officertools.engine.pdf_layout import selectable_svg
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
    """Infer disjoint columns from actual gaps, allowing unequal positions."""
    intervals = sorted((item[0][0], item[0][2]) for item in elements
                       if item[0][2]-item[0][0] <= width*.45)
    clusters = []
    gap = max(6, width*.025)
    for start, end in intervals:
        if clusters and start-clusters[-1][1] < gap:
            clusters[-1][1] = max(end, clusters[-1][1])
        else:
            clusters.append([start, end])
    if len(clusters) < 2:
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
    fmt = job.opt("word-format", "docx").lower()
    if fmt not in ("docx", "doc"):
        raise ValueError("Word 输出格式须为 docx 或 doc。")
    dest = job.outdir / (safe_stem(job.file()) + "." + fmt)
    if fmt == "docx":
        return _export_docx(job, unique(dest))

    from officertools.engine.office import convert_office_file
    with tempfile.TemporaryDirectory(prefix="officertools-word-") as temp:
        source = Path(temp) / "layout.docx"
        intermediate = _export_docx(job, source)
        job.checkpoint(99, "正在转换为旧版 DOC。")
        output = convert_office_file(job, source, "doc", dest)
    return Result("已导出旧版 DOC。请核对字体、表格及浮动对象的位置。"
                  + "转换前的排版报告：" + intermediate.message, [output])


def _export_docx(job, dest):
    from docx import Document
    from docx.shared import Pt
    from docx.enum.section import WD_SECTION_START
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
    from docx.oxml.ns import qn
    document=Document()
    with open_pdf(job) as doc:
        indexes=parse_ranges(job.opt("ranges"),len(doc))
        if job.opt("word-mode", "flow") == "positioned":
            from officertools.engine.pdf_layout import positioned_word
            document = positioned_word(job, doc, indexes)
            document.save(str(dest))
            warning = ("第 {} 页含依赖背景的混合或未知结构，保留整页外观及隐藏可编辑文字。".format(
                "、".join(document._pdf_fallback_pages)) if document._pdf_fallback_pages else "")
            if document._pdf_appearance_pages:
                warning += "第 {} 页的特殊对象单独保留为透明图片，相关文字保留为隐藏可编辑文本。".format(
                    "、".join(document._pdf_appearance_pages))
                if document._pdf_appearance_reasons:
                    warning += "保留局部图片的原因：{}。".format("；".join(document._pdf_appearance_reasons))
            if document._pdf_composited_pages:
                warning += "第 {} 页的背景混合已转换为可编辑的可见区域，编辑单位是交叠后的色块。".format(
                    "、".join(document._pdf_composited_pages))
            if document._pdf_mask_shapes:
                warning += "蒙版合成后的可见区域已导出为 {} 个可编辑图形。".format(document._pdf_mask_shapes)
            if document._pdf_rotated_pages:
                warning += "第 {} 页保留原生旋转文本框，部分阅读器会忽略框内文字旋转，请在 Microsoft Word 中核对。".format(
                    "、".join(map(str, document._pdf_rotated_pages)))
            return Result("已按页面位置导出可编辑文本框、矢量裁剪/镂空/虚线、原生轴向渐变、径向色带与独立图片。"
                          +warning+document._pdf_font_report, [dest])
        from officertools.engine.pdf_fonts import PdfFonts
        from officertools.engine.pdf_text_geometry import OfficeText
        from officertools.engine.pdf_word_table import table_styles
        office_text = OfficeText()
        styled_tables = 0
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
            from officertools.engine.pdf_layout import detected_tables
            tables = detected_tables(page, job.opt("table-strategy", "auto"))
            moved = set()
            for edge, candidates in edges[n].items():
                region = getattr(section, edge)
                region.is_linked_to_previous = False
                setattr(section, edge + "_distance", Pt(8))
                # Repeated labels in a table at the page edge belong to that
                # table. Copying them into a running header duplicates text.
                matching = [item for item in candidates if frequencies[edge, item[0]] >= 2
                            and not any(fitz.Rect(t.bbox).intersects(item[3]) for t in tables)]
                if matching:
                    setattr(section, "top_margin" if edge == "header" else "bottom_margin",
                            Pt(max(24, len(matching) * 14 + 10)))
                for index, (_, text, number, box) in enumerate(sorted(matching, key=lambda item: item[3][1])):
                    paragraph = region.paragraphs[0] if not index else region.add_paragraph()
                    paragraph.paragraph_format.space_after = Pt(0)
                    paragraph.add_run(office_text(text)).font.size = Pt(9)
                    center = (box[0] + box[2]) / (2 * page.rect.width)
                    if .4 <= center <= .6:
                        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    elif center > .6:
                        paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                    moved.add(number)
            elements = [(block["bbox"], "block", block)
                        for block in page.get_text("dict")["blocks"] if block.get("number") not in moved]
            blocks = [item[2] for item in elements]
            fonts.apply(n, blocks)
            styles = table_styles(page, tables, blocks, job.checkpoint)
            elements = [item for item in elements if item[2]["type"] != 0 or
                        not all(any(fitz.Rect(table.bbox).contains((fitz.Rect(span["bbox"]).tl+fitz.Rect(span["bbox"]).br)/2)
                                    for table in tables)
                                for line in item[2].get("lines", []) for span in line["spans"])]
            elements.extend((table.bbox, "table", table) for table in tables)
            groups = _reading_sections(elements, page.rect.width, page.rect.height)
            def write_element(kind, block, width):
                nonlocal styled_tables
                if kind == "table":
                    from officertools.engine.pdf_layout import word_table
                    style = styles.get(id(block)) if fitz.Rect(block.bbox).width <= width else None
                    word_table(document, block, office_text, style)
                    styled_tables += int(style is not None)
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
                        run=p.add_run(office_text(span["text"]))
                        from officertools.engine.pdf_layout import set_run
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
        document.save(str(dest))
    styles_report = f"已保留 {styled_tables} 个可编辑表格的底色与文字样式。" if styled_tables else ""
    return Result("已导出可编辑文字、图片和检测到的表格、多栏及重复页眉页脚。"
                  +styles_report+"文字推断表格与复杂版式需校对。"+fonts.report()+office_text.report(), [dest])
