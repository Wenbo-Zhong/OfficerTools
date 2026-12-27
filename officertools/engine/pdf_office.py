"""PDF tables to XLSX and page artwork / editable text to PPTX."""
import io

import fitz

from .common import Result, safe_stem, unique
from .pdf import parse_ranges
from .pdf.document import open_pdf
from .pdf_layout import table_cells, span_box, positioned_spans, positioned_image, detected_tables
from .pdf_shapes import font_name, add_ppt_path


def to_excel(job):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, Side
    from openpyxl.utils import get_column_letter
    workbook = Workbook()
    workbook.remove(workbook.active)
    count, no_tables = 0, 0
    with open_pdf(job) as doc:
        indexes = parse_ranges(job.opt("ranges"), len(doc))
        for position, n in enumerate(indexes):
            job.checkpoint(position*100/len(indexes), "提取第 {} 页表格".format(n+1))
            page = doc[n]
            sheet = workbook.create_sheet("第{}页".format(n+1))
            sheet.freeze_panes = "A2"
            tables = detected_tables(page, job.opt("table-strategy", "auto"))
            row_offset = 1
            for table in sorted(tables, key=lambda t: (t.bbox[1], t.bbox[0])):
                xs, ys, cells = table_cells(table)
                for y0, x0, y1, x1, text in cells:
                    cell = sheet.cell(row_offset+y0, x0+1, text)
                    # PDF strings such as "=1+1" and leading-zero IDs remain literal.
                    cell.data_type = "s"
                    cell.alignment = Alignment(wrap_text=True, vertical="top")
                    if not getattr(table, "borderless", False):
                        cell.border = Border(*(Side(style="thin", color="B8C2CC") for _ in range(4)))
                    if y0 == 0:
                        cell.font = Font(bold=True)
                    if y1-y0 > 1 or x1-x0 > 1:
                        sheet.merge_cells(start_row=row_offset+y0, start_column=x0+1,
                                          end_row=row_offset+y1-1, end_column=x1)
                for col in range(len(xs)-1):
                    name = get_column_letter(col+1)
                    sheet.column_dimensions[name].width = max(sheet.column_dimensions[name].width,
                                                               min(80, (xs[col+1]-xs[col])/5.5))
                for row in range(len(ys)-1):
                    sheet.row_dimensions[row_offset+row].height = max(15, ys[row+1]-ys[row])
                row_offset += len(ys)+1
                count += 1
            # Keep prose outside tables, without inventing spreadsheet columns.
            lines = []
            for block in page.get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    spans = [s["text"] for s in line["spans"]
                             if not any(fitz.Rect(t.bbox).contains(fitz.Rect(s["bbox"]).tl
                                    +(fitz.Rect(s["bbox"]).br-fitz.Rect(s["bbox"]).tl)/2) for t in tables)]
                    if spans:
                        lines.append("".join(spans))
            if not tables:
                no_tables += 1
            for text in lines or (["本页没有文字层，请先 OCR。"] if not tables else []):
                cell = sheet.cell(row_offset, 1, text)
                cell.data_type = "s"
                cell.alignment = Alignment(wrap_text=True, vertical="top")
                row_offset += 1
            if not tables:
                sheet.column_dimensions["A"].width = 100
    dest = unique(job.outdir/(safe_stem(job.file())+".xlsx"))
    workbook.save(dest)
    return Result("已导出 {} 张表格，保留合并单元格。{} 页未检测到表格，按文字行保存；扫描页需先 OCR。".format(count, no_tables), [dest])


def to_powerpoint(job):
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.util import Pt
    from pptx.enum.text import MSO_AUTO_SIZE
    from .pdf_fonts import PdfFonts
    from .pdf_text_geometry import OfficeText
    office_text = OfficeText()
    presentation = Presentation()
    editable = job.opt("ppt-mode", "visual") == "editable"
    native_tables = editable and job.flag("ppt-tables")
    table_count = 0
    fallback_pages, appearance_pages, composited_pages = [], [], []
    mask_shapes = 0
    appearance_reasons = set()
    with open_pdf(job) as doc:
        indexes = parse_ranges(job.opt("ranges"), len(doc))
        fonts = PdfFonts(doc, indexes, editable and job.flag("embed-fonts", True))
        first = doc[indexes[0]].rect
        # PowerPoint has one canvas size per deck; fit differing PDF sizes.
        factor = min(1, 4000/max(first.width, first.height))
        width, height = first.width*factor, first.height*factor
        presentation.slide_width, presentation.slide_height = Pt(width), Pt(height)
        for position, n in enumerate(indexes):
            job.checkpoint(position*100/len(indexes), "转换第 {} 页".format(n+1))
            page = doc[n]
            normalized = None
            if page.rotation:
                normalized = fitz.open()
                new = normalized.new_page(width=page.rect.width, height=page.rect.height)
                new.show_pdf_page(new.rect, doc, n)
                page = new
            try:
                slide = presentation.slides.add_slide(presentation.slide_layouts[6])
                scale = min(width/page.rect.width, height/page.rect.height)
                ox, oy = (width-page.rect.width*scale)/2, (height-page.rect.height*scale)/2
                ordered = []
                if editable:
                    from .pdf_layers import page_objects
                    blocks, paths, image_blocks, appearance = page_objects(
                        page, int(job.number("dpi", 150)), checkpoint=job.checkpoint,
                        extended=job.flag("extended-edit"),
                        prepare_text=lambda blocks: fonts.apply(n, blocks, geometry="powerpoint"))
                    if appearance.get("scope") == "page":
                        fallback_pages.append(str(n+1))
                    elif appearance.get("count"):
                        appearance_pages.append("{}（{} 个对象）".format(n+1, appearance["count"]))
                        appearance_reasons.update(appearance.get("reasons", []))
                    if appearance.get("composited_regions"):
                        composited_pages.append("{}（{} 块）".format(n+1, appearance["composited_regions"]))
                    mask_shapes += appearance.get("mask_shapes", 0)
                    if native_tables and not appearance:
                        from .pdf_ruled_tables import promote_tables
                        blocks, paths, tables = promote_tables(
                            slide, page, blocks, paths, image_blocks, scale, ox, oy, job.checkpoint)
                        ordered.extend(tables)
                        table_count += len(tables)
                else:
                    blocks, paths, image_blocks = [], [], []
                if not editable:
                    png = page.get_pixmap(dpi=int(job.number("dpi", 150)), alpha=False).tobytes("png")
                    slide.shapes.add_picture(io.BytesIO(png), Pt(ox), Pt(oy),
                                             width=Pt(page.rect.width*scale), height=Pt(page.rect.height*scale))
                else:
                    for path in paths:
                        shape = add_ppt_path(slide, path, scale, ox, oy)
                        ordered.append((path["seqno"], shape._element))
                    for block in image_blocks:
                        x0, y0, x1, y1 = block["bbox"]
                        shape = slide.shapes.add_picture(io.BytesIO(positioned_image(block)), Pt(ox+x0*scale), Pt(oy+y0*scale),
                                                        width=Pt((x1-x0)*scale), height=Pt((y1-y0)*scale))
                        ordered.append((block["seqno"], shape._element))
                if editable:
                    for block in blocks:
                        for line in block.get("lines", []):
                            for span in positioned_spans(line, exact_glyphs=True):
                                if not span["text"].strip():
                                    continue
                                x, y, w, h, angle = span_box(line, span)
                                box = slide.shapes.add_textbox(Pt(ox+x*scale), Pt(oy+y*scale),
                                                              Pt(w*scale), Pt(h*scale))
                                box.rotation = angle
                                ordered.append((span["seqno"], box._element))
                                frame = box.text_frame
                                frame.clear()
                                frame.word_wrap = False
                                frame.auto_size = MSO_AUTO_SIZE.NONE
                                frame.margin_left = frame.margin_top = frame.margin_right = frame.margin_bottom = 0
                                p = frame.paragraphs[0]
                                p.space_before = p.space_after = Pt(0)
                                run = p.add_run()
                                run.text = office_text(span["text"])
                                run.font.name = span.get("office_font", font_name(span["font"]))
                                from pptx.oxml.xmlchemy import OxmlElement
                                for name in ("ea", "cs"):
                                    family = OxmlElement("a:"+name)
                                    family.set("typeface", run.font.name)
                                    run._r.get_or_add_rPr().append(family)
                                run.font.size = Pt(max(1, span["size"]*scale))
                                run.font.bold = bool(span["flags"] & 16)
                                run.font.italic = bool(span["flags"] & 2)
                                # PDF glyph origins already include author-set
                                # kerning. Do not apply Office's AV/Ta kerning a
                                # second time on top of those positions.
                                run._r.get_or_add_rPr().set("kern", "400000")
                                run.font.color.rgb = RGBColor.from_string("{:06X}".format(span["color"]))
                                if span.get("appearance_preserved"):
                                    from pptx.oxml.ns import qn
                                    alpha = OxmlElement("a:alpha"); alpha.set("val", "0")
                                    run._r.get_or_add_rPr().find(".//"+qn("a:srgbClr")).append(alpha)
                    for _, element in sorted(ordered, key=lambda item: item[0]):
                        element.getparent().remove(element)
                        slide.shapes._spTree.insert_element_before(element, "p:extLst")
                slide.notes_slide.notes_text_frame.text = "原 PDF 第 {} 页".format(n+1)
            finally:
                if normalized:
                    normalized.close()
        fonts.powerpoint(presentation)
    dest = unique(job.outdir/(safe_stem(job.file())+".pptx"))
    presentation.save(dest)
    return Result("已导出 {} 页 PPTX。{}".format(len(indexes),
        ("文字、矢量裁剪/镂空/虚线、原生轴向渐变、径向色带和独立图片可编辑；"+fonts.report()+office_text.report()
         + ("已转换 {} 个可编辑表格。".format(table_count) if native_tables else "")
         + ("蒙版合成后的可见区域已导出为 {} 个可编辑图形。".format(mask_shapes) if mask_shapes else "")
         + ("第 {} 页的特殊对象单独保留为透明图片，相关文字保留为透明可编辑文本。".format("、".join(appearance_pages)) if appearance_pages else "")
         + ("保留局部图片的原因：{}。".format("；".join(sorted(appearance_reasons))) if appearance_reasons else "")
         + ("第 {} 页的背景混合已转换为可编辑的可见区域，编辑单位是交叠后的色块。".format(
             "、".join(composited_pages)) if composited_pages else "")
         + ("第 {} 页含依赖背景的混合或未知结构，保留整页外观及透明可编辑文字。".format("、".join(fallback_pages)) if fallback_pages else "")) if editable else
        "每页保留原始页面外观，可在 PowerPoint 中继续叠加编辑。"), [dest])
