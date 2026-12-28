"""Shared layout primitives for editable PDF exports."""
import io
import math
import re
import unicodedata
from types import SimpleNamespace
import xml.etree.ElementTree as ET

import fitz
from .pdf_shapes import font_name, add_word_path, word_canvas, word_shape, fully_covered

ET.register_namespace("", "http://www.w3.org/2000/svg")
ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")


def graphics_image(page, dpi=150, images=True):
    """Render only graphics, so editable overlay text is not duplicated."""
    root = ET.fromstring(page.get_svg_image(text_as_path=False))
    def remove_text(node):
        for child in list(node):
            if child.tag.rsplit("}", 1)[-1] in (("text", "image") if not images else ("text",)):
                node.remove(child)
            else:
                remove_text(child)
    remove_text(root)
    with fitz.open(stream=ET.tostring(root), filetype="svg") as svg:
        return svg[0].get_pixmap(dpi=dpi, alpha=True).tobytes("png")


def span_box(line, span, baseline=1, padding=(1, 1)):
    """Place the Office baseline at the PDF origin, including box rotation.

    The current Impress layout uses a one-em first baseline; Writer's exact
    one-em line spacing places its baseline at 0.8 em. PDF bbox tops use the source font's
    ascent instead and cannot be used as Office textbox tops. Include padding
    before computing the rotation center, or rotated text shifts along with it.
    """
    dx, dy = span.get("office_glyph_direction", line["dir"])
    angle = math.degrees(math.atan2(dy, dx))
    points = [fitz.Point(point) for char in span.get("chars", []) for point in char.get("pdf_quad", [])]
    if not points:
        points = list(fitz.recover_quad(tuple(line["dir"]), span))
    along = [point.x*dx+point.y*dy for point in points]
    across = [-point.x*dy+point.y*dx for point in points]
    font_height = span.get("font_height", span["size"])
    width = max(1, max(along)-min(along))+padding[0]
    height = max(font_height, max(across)-min(across))+padding[1]
    offset = height/2-font_height*baseline
    center = fitz.Point(span["origin"])+fitz.Point(dx*width/2-dy*offset, dy*width/2+dx*offset)
    return center.x-width/2, center.y-height/2, width, height, angle


def positioned_spans(line, exact_glyphs=False, separate_scripts=False):
    """Keep ordinary runs together; split only at measured PDF spacing changes."""
    dx, dy = line["dir"]
    for span in line["spans"]:
        chars = span.get("chars", [])
        if not chars or span.get("appearance_preserved"):
            yield span
            continue
        if (span.get("office_geometry_font") or span.get("office_vertical_glyphs")) and exact_glyphs:
            for char in chars:
                yield dict(span, text=char["c"], chars=[char], origin=char["origin"], bbox=char["bbox"])
            continue
        if span.get("office_vertical_glyphs"):
            # Writer traverses independent grouped textboxes in reverse order.
            # One source-ordered textbox retains the column's reading order.
            yield span
            continue
        groups, current = [], []
        for char in chars:
            if current and separate_scripts:
                before, after = current[-1]["c"], char["c"]
                def east_asian(value):
                    return unicodedata.east_asian_width(value) in ("W", "F") and value.isalnum()
                if ((east_asian(before) and after.isascii() and after.isalnum())
                        or (east_asian(after) and before.isascii() and before.isalnum())):
                    # Writer ignores OOXML autoSpaceDE/DN. Separate adjacent
                    # CJK/Latin scripts at their measured origins, preventing
                    # an extra 0.2 em gap and accidental line wrapping.
                    groups.append(current)
                    current = []
            if current and "pdf_advance" in char:
                previous = current[-1]
                delta = fitz.Point(char["origin"])-fitz.Point(previous["origin"])
                advance = previous.get("pdf_advance")
                if (advance is None or abs(delta.x*dx+delta.y*dy-advance) > .15
                        or abs(delta.y*dx-delta.x*dy) > .15):
                    groups.append(current)
                    current = []
            current.append(char)
        groups.append(current)
        if len(groups) == 1:
            yield span
            continue
        if exact_glyphs:
            # Impress ignores DrawingML's kerning threshold. Once a PDF run
            # uses explicit character/word spacing, place all its glyphs at
            # measured origins so automatic pair kerning cannot undo the gaps.
            groups = [[char] for char in chars]
        for group in groups:
            box = fitz.Rect(group[0]["bbox"])
            for char in group[1:]:
                box |= fitz.Rect(char["bbox"])
            yield dict(span, text="".join(char["c"] for char in group), chars=group,
                       origin=group[0]["origin"], bbox=tuple(box))


def positioned_image(block):
    """Apply an embedded image's rotation / reflection before Word placement."""
    from PIL import Image
    matrix = fitz.Matrix(block.get("transform", (1, 0, 0, 1, 0, 0)))
    if abs(matrix.b) < 1e-6 and abs(matrix.c) < 1e-6 and matrix.a > 0 and matrix.d > 0:
        return block["image"]
    with Image.open(io.BytesIO(block["image"])) as original:
        image = original.convert("RGBA")
    x0, y0, x1, y1 = block["bbox"]
    scale = 150/72
    inverse = ~matrix
    coefficients = (inverse.a*image.width/scale, inverse.c*image.width/scale,
                    (inverse.a*x0+inverse.c*y0+inverse.e)*image.width,
                    inverse.b*image.height/scale, inverse.d*image.height/scale,
                    (inverse.b*x0+inverse.d*y0+inverse.f)*image.height)
    transformed = image.transform((max(1, round((x1-x0)*scale)), max(1, round((y1-y0)*scale))),
                                  Image.Transform.AFFINE, coefficients, Image.Resampling.BICUBIC)
    stream = io.BytesIO()
    transformed.save(stream, "PNG")
    return stream.getvalue()


def selectable_svg(page):
    """Keep MuPDF's positioned SVG text in a transparent selection layer."""
    root = ET.fromstring(page.get_svg_image(text_as_path=False))
    def prune(node):
        if node.tag.rsplit("}", 1)[-1] in ("text", "tspan"):
            node.set("fill", "transparent")
            node.set("style", "fill:transparent;stroke:none;user-select:text")
            return True
        if node.tag.rsplit("}", 1)[-1] == "defs":
            return True
        for child in list(node):
            if not prune(child):
                node.remove(child)
        return bool(len(node))
    prune(root)
    root.set("class", "selection")
    root.set("aria-label", "可选择的页面文字")
    return ET.tostring(root, encoding="unicode")


def table_cells(table):
    """Return anchor cells and spans from MuPDF's geometric cell rectangles."""
    rectangles = [cell for row in table.rows for cell in row.cells if cell]
    def axis(values):
        result = []
        for value in sorted(values):
            if not result or abs(value-result[-1]) > 1:
                result.append(value)
        return result
    xs = axis([c[i] for c in rectangles for i in (0, 2)])
    ys = axis([c[i] for c in rectangles for i in (1, 3)])
    extracted = table.extract()
    cells, seen = [], set()
    for row_index, row in enumerate(table.rows):
        for column, rect in enumerate(row.cells):
            if not rect:
                continue
            x0, x1 = (min(range(len(xs)), key=lambda i: abs(xs[i]-rect[j])) for j in (0, 2))
            y0, y1 = (min(range(len(ys)), key=lambda i: abs(ys[i]-rect[j])) for j in (1, 3))
            key = y0, x0, y1, x1
            if key not in seen:
                cells.append((*key, extracted[row_index][column] or ""))
                seen.add(key)
    return xs, ys, cells


def detected_tables(page, strategy="auto"):
    """Prefer ruled tables; auto accepts only strongly aligned numeric grids."""
    if strategy not in ("auto", "lines", "text"):
        raise ValueError("表格识别方式须为 auto、lines 或 text。")
    ruled = [] if strategy == "text" else [table for table in page.find_tables(strategy="lines").tables
                                          if table.row_count >= 2 and table.col_count >= 2]
    if strategy == "lines":
        return ruled
    inferred = []
    for table in page.find_tables(strategy="text", min_words_vertical=3).tables:
        if table.col_count < 2 or any(fitz.Rect(t.bbox).intersects(fitz.Rect(table.bbox)) for t in ruled):
            continue
        extracted = table.extract()
        rows = [(i, row) for i, row in enumerate(extracted) if any(value and value.strip() for value in row)]
        def complete(row):
            return sum(bool(value and value.strip()) for value in row) >= table.col_count*.8
        while rows and not complete(rows[0][1]):
            rows.pop(0)
        while rows and not complete(rows[-1][1]):
            rows.pop()
        if len(rows) < 3 or sum(sum(bool(value and value.strip()) for value in row) >= table.col_count*.8
                                for _, row in rows) < len(rows)*.8:
            continue
        if strategy == "auto":
            numeric = lambda value: bool(re.fullmatch(r"\s*[$¥￥€£]?[+-]?\(?\d[\d,]*(?:\.\d+)?\)?%?\s*", value or ""))
            body = [row for _, row in rows[1:]]
            if (sum(any(numeric(value) for value in row) for row in body) < 2
                    or sum(numeric(value) for row in body for value in row) < len(body)*table.col_count*.4):
                continue
        xs, _, _ = table_cells(table)
        centers = [sum((cell[1]+cell[3])/2 for cell in table.rows[i].cells if cell)
                   /sum(bool(cell) for cell in table.rows[i].cells) for i, _ in rows]
        ys = [min(cell[1] for cell in table.rows[rows[0][0]].cells if cell),
              *[(a+b)/2 for a, b in zip(centers, centers[1:])],
              max(cell[3] for cell in table.rows[rows[-1][0]].cells if cell)]
        grid = [SimpleNamespace(cells=[(xs[j], ys[i], xs[j+1], ys[i+1]) for j in range(table.col_count)])
                for i in range(len(rows))]
        values = [row for _, row in rows]
        inferred.append(SimpleNamespace(bbox=(xs[0], ys[0], xs[-1], ys[-1]), rows=grid,
                                        row_count=len(rows), col_count=table.col_count,
                                        borderless=True, extract=lambda values=values: values))
    return ruled+inferred


def word_table(document, table, office_text, style=None):
    from docx.shared import Pt
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    xs, ys, cells = table_cells(table)
    rendered = document.add_table(rows=len(ys)-1, cols=len(xs)-1)
    rendered.style = "Normal Table" if getattr(table, "borderless", False) else "Table Grid"
    rendered.autofit = False
    if getattr(table, "borderless", False) or style:
        # Inferred cells end at the ink. In narrow ruled columns the default
        # padding can hide the entire label. Styled cells add measured indents.
        margins = OxmlElement("w:tblCellMar")
        for edge in ("top", "left", "bottom", "right"):
            margin = OxmlElement("w:"+edge)
            margin.set(qn("w:w"), "0")
            margin.set(qn("w:type"), "dxa")
            margins.append(margin)
        rendered._tbl.tblPr.insert_element_before(margins, "w:tblLook")
    for index, column in enumerate(rendered.columns):
        column.width = Pt(xs[index+1]-xs[index])
    if style:
        style.prepare(rendered, xs, ys)
    for y0, x0, y1, x1, text in cells:
        cell = rendered.cell(y0, x0)
        if y1-y0 > 1 or x1-x0 > 1:
            cell = cell.merge(rendered.cell(y1-1, x1-1))
        if style:
            style.write_cell(cell, (y0, x0), (xs[x0], ys[y0], xs[x1], ys[y1]), office_text)
        else:
            cell.text = office_text(text)
    return rendered


def set_run(run, span):
    from docx.shared import Pt, RGBColor
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    run.font.size = Pt(round(span.get("font_height", span["size"])*2)/2)
    family = span.get("office_font", font_name(span["font"]))
    run.font.name = family
    run.bold = bool(span["flags"] & 16)
    run.italic = bool(span["flags"] & 2)
    run.font.color.rgb = RGBColor.from_string("{:06X}".format(span["color"]))
    fonts = run._r.get_or_add_rPr().find(qn("w:rFonts"))
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        run._r.get_or_add_rPr().append(fonts)
    fonts.set(qn("w:eastAsia"), family)
    if "text_scale" in span:
        scale = OxmlElement("w:w")
        scale.set(qn("w:val"), str(max(1, min(600, round(span["text_scale"]*100)))))
        run._r.get_or_add_rPr().append(scale)


def positioned_word_runs(paragraph, span, office_text):
    """Compensate whole-percent scaling without breaking a readable text run."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    ratio = span.get("text_scale", 1)
    actual = round(ratio*100)/100
    chars = span.get("chars", [])
    if (span.get("appearance_preserved") or abs(actual-ratio) < 1e-5
            or not chars or any("pdf_advance" not in char for char in chars)):
        run = paragraph.add_run(office_text(span["text"]))
        set_run(run, span)
        return [run]
    runs, residual = [], 0.
    for char in chars:
        run = paragraph.add_run(office_text(char["c"]))
        set_run(run, span)
        # w:spacing is in physical twips, independent of w:w. Carry rounding
        # error to the next glyph so it cannot accumulate along a long line.
        residual += char["pdf_advance"]*(actual/ratio-1)
        correction = -round(residual*20)
        residual += correction/20
        spacing = OxmlElement("w:spacing")
        spacing.set(qn("w:val"), str(correction))
        run._r.get_or_add_rPr().append(spacing)
        runs.append(run)
    return runs


def positioned_word(job, doc, indexes):
    """Write editable text boxes and anchored pictures at PDF coordinates."""
    from docx import Document
    from docx.shared import Pt
    from docx.enum.section import WD_SECTION_START
    from docx.oxml import parse_xml, OxmlElement
    from docx.oxml.ns import nsdecls, qn
    from docx.text.paragraph import Paragraph
    from .pdf_fonts import PdfFonts
    from .pdf_text_geometry import OfficeText
    office_text = OfficeText()
    document = Document()
    fonts = PdfFonts(doc, indexes, job.flag("embed-fonts", True))
    fallback_pages, appearance_pages, composited_pages, rotated_pages = [], [], [], set()
    mask_shapes = 0
    appearance_reasons = set()
    for k, n in enumerate(indexes):
        job.checkpoint(k*100/len(indexes), "按位置转换第 {} 页".format(n+1))
        page = doc[n]
        # Normalize rotation into a temporary vector page. Text stays extractable.
        if page.rotation:
            normalized = fitz.open()
            new = normalized.new_page(width=page.rect.width, height=page.rect.height)
            new.show_pdf_page(new.rect, doc, n)
            page = new
        else:
            normalized = None
        try:
            section = document.sections[0] if k == 0 else document.add_section(WD_SECTION_START.NEW_PAGE)
            section.page_width, section.page_height = Pt(page.rect.width), Pt(page.rect.height)
            for attr in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
                setattr(section, attr, Pt(0))
            anchor = document.add_paragraph()
            anchor.paragraph_format.space_after = Pt(0)
            anchor.paragraph_format.line_spacing = Pt(1)
            from .pdf_layers import page_objects
            extended = job.flag("extended-edit")

            def prepare_word(blocks):
                fonts.apply(n, blocks, geometry="word")
                if extended:
                    from .pdf_vertical import review_word_vertical
                    review_word_vertical(page, blocks, fonts)

            blocks, paths, image_blocks, appearance = page_objects(
                page, int(job.number("dpi", 150)), word=True, checkpoint=job.checkpoint,
                extended=extended, prepare_text=prepare_word)
            canvas, ordered = word_canvas(anchor, page.rect), []
            vertical_text, text_boxes = False, []
            paint_bounds = page.get_bboxlog()
            if appearance.get("scope") == "page":
                fallback_pages.append(str(n+1))
                job.checkpoint(message="第 {} 页保留原 PDF 外观，文字作为隐藏可编辑内容保留：{}".format(n+1, appearance["reason"]))
            elif appearance.get("count"):
                appearance_pages.append("{}（{} 个对象）".format(n+1, appearance["count"]))
                appearance_reasons.update(appearance.get("reasons", []))
            if appearance.get("composited_regions"):
                composited_pages.append("{}（{} 块）".format(n+1, appearance["composited_regions"]))
            mask_shapes += appearance.get("mask_shapes", 0)
            for path in paths:
                ordered.append((path["seqno"], add_word_path(canvas, path)))
            for block in image_blocks:
                x0, y0, x1, y1 = block["bbox"]
                picture = anchor.add_run().add_picture(io.BytesIO(positioned_image(block)),
                                                       width=Pt(x1-x0), height=Pt(y1-y0))
                image = picture._inline.graphic.graphicData.pic
                image.nvPicPr.cNvPr.set("id", str(anchor.part.next_id))
                offset = image.spPr.xfrm.find(qn("a:off"))
                offset.set("x", str(round(x0*12700))); offset.set("y", str(round(y0*12700)))
                run = picture._inline.getparent().getparent()
                canvas.append(image)
                run.getparent().remove(run)
                ordered.append((block.get("seqno", 0), image))
            for block in blocks:
                for line in block.get("lines", []):
                    for span in positioned_spans(line, separate_scripts=True):
                        if not span["text"].strip():
                            continue
                        if span.get("office_vertical_glyphs"):
                            from .pdf_vertical import word_vertical_box
                            x0, y0, width, height, angle = word_vertical_box(span)
                            vertical_text = True
                        else:
                            x0, y0, width, height, angle = span_box(line, span, baseline=.8, padding=(.5, 0))
                        if abs(angle) > .01 and not span.get("appearance_preserved"):
                            rotated_pages.add(n+1)
                        if span.get("appearance_preserved"):
                            # Hidden source text may extend outside the PDF
                            # clip/page. Writer includes even hidden textbox
                            # bounds when resizing a group, shifting all paints.
                            x0, y0 = min(max(0, x0), page.rect.width-1), min(max(0, y0), page.rect.height-1)
                            width = min(width, page.rect.width-x0)
                            height = min(height, page.rect.height-y0)
                            angle = 0
                        # Text boxes remain individually editable; PDF line layout
                        # intentionally takes precedence over reflow in this mode.
                        # The grouped single-glyph text inset measured on
                        # round-trip is two twips. Keep paragraph indents
                        # relative to the unadjusted PDF glyph origin.
                        left = x0-.1 if span.get("office_separate_glyph") and not appearance else x0
                        shape = word_shape(fitz.Rect(left, y0, left+width, y0+max(1, height)), angle)
                        shape[0].set("txBox", "1")
                        shape[1].append(parse_xml('<a:prstGeom {} prst="rect"><a:avLst/></a:prstGeom>'.format(nsdecls("a"))))
                        shape[1].append(OxmlElement("a:noFill"))
                        stroke = OxmlElement("a:ln"); stroke.append(OxmlElement("a:noFill")); shape[1].append(stroke)
                        textbox = parse_xml(
                            '<wps:txbx xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">'
                            '<w:txbxContent {}/></wps:txbx>'.format(nsdecls("w")))
                        shape.insert(2, textbox)
                        content = shape.find(".//"+qn("w:txbxContent"))
                        glyphs = (dict(span, text=char["c"], chars=[char], bbox=char["bbox"],
                                       origin=char["origin"]) for char in span["chars"]) if span.get(
                                           "office_vertical_glyphs") else (span,)
                        for glyph in glyphs:
                            p = OxmlElement("w:p")
                            content.append(p)
                            paragraph = Paragraph(p, document._body)
                            paragraph.paragraph_format.space_after = Pt(0)
                            paragraph.paragraph_format.line_spacing = Pt(span.get("font_height", span["size"]))
                            if span.get("office_vertical_glyphs"):
                                paragraph.paragraph_format.left_indent = Pt(glyph["origin"][0]-x0)
                            # Measured origins already include CJK/Latin spacing.
                            for tag in ("autoSpaceDE", "autoSpaceDN"):
                                item = OxmlElement("w:"+tag)
                                item.set(qn("w:val"), "0")
                                p.get_or_add_pPr().append(item)
                            for run in positioned_word_runs(paragraph, glyph, office_text):
                                if glyph.get("appearance_preserved") or fully_covered(
                                        fitz.Rect(glyph["bbox"]), glyph.get("seqno", 0), paths):
                                    # Writer paints grouped textbox contents after
                                    # paths; do not expose occluded source glyphs.
                                    run.font.hidden = True
                        body = shape[-1]
                        for key, value in (("lIns", "0"), ("rIns", "0"), ("tIns", "0"), ("bIns", "0"),
                                           ("anchor", "t"), ("wrap", "none")):
                            body.set(key, value)
                        body.append(OxmlElement("a:noAutofit"))
                        ordered.append((span.get("seqno", 0), shape))
                        bounds = fitz.Rect(x0, y0, x0+width, y0+max(1, height))
                        sequence = span.get("seqno", -1)
                        if (not appearance and 0 <= sequence < len(paint_bounds)
                                and paint_bounds[sequence][0] == "fill-text"):
                            # Textbox line metrics can overlap in their empty
                            # ascent/descent margin; native ink bounds do not.
                            bounds = fitz.Rect(paint_bounds[sequence][1])
                        text_boxes.append((shape, bounds))
            if vertical_text:
                from .pdf_vertical import word_text_order
                independent = extended and not appearance and all(
                    span.get("office_independent_ink") for block in blocks
                    for line in block.get("lines", ()) for span in line["spans"])
                elements = word_text_order(ordered, text_boxes, independent_ink=independent)
            else:
                elements = [element for _, element in sorted(ordered, key=lambda item: item[0])]
            for element in elements:
                canvas.append(element)
        finally:
            if normalized:
                normalized.close()
    fonts.word(document)
    document._pdf_font_report = fonts.report()+office_text.report()
    document._pdf_fallback_pages = fallback_pages
    document._pdf_appearance_pages = appearance_pages
    document._pdf_appearance_reasons = sorted(appearance_reasons)
    document._pdf_composited_pages = composited_pages
    document._pdf_mask_shapes = mask_shapes
    document._pdf_rotated_pages = sorted(rotated_pages)
    return document
