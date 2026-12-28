"""Retain editable colors and typography on unambiguous flow-mode tables."""
import math
import re
from bisect import bisect_right
from dataclasses import dataclass

import fitz
from pypdf.errors import PdfReadError
from pypdf.generic import ContentStream, DecodedStreamObject

from .pdf_ruled_tables import verified_grid
from .pdf_shapes import font_name
from .pdf_text_geometry import _INVALID_XML


@dataclass
class TableStyle:
    pen: tuple
    fills: dict
    labels: dict

    def prepare(self, table, xs, ys):
        from docx.enum.table import WD_ROW_HEIGHT_RULE
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
        from docx.shared import Pt

        rgb, width = self.pen
        borders = OxmlElement("w:tblBorders")
        for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
            border = OxmlElement("w:"+edge)
            border.set(qn("w:val"), "single")
            border.set(qn("w:sz"), str(round(width*8)))
            border.set(qn("w:color"), f"{rgb:06X}")
            borders.append(border)
        table._tbl.tblPr.insert_element_before(borders, "w:tblLayout", "w:tblLook")
        # Set preferred cell widths as well as the grid, before python-docx
        # adds widths on merge. Keep rows free to grow when text is edited.
        for r, row in enumerate(table.rows):
            row.height = Pt(ys[r+1]-ys[r])
            row.height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
            for c, cell in enumerate(row.cells):
                cell.width = Pt(xs[c+1]-xs[c])
                if (r, c) in self.fills:
                    shade = OxmlElement("w:shd")
                    shade.set(qn("w:val"), "clear")
                    shade.set(qn("w:fill"), f"{self.fills[r,c]:06X}")
                    cell._tc.get_or_add_tcPr().append(shade)

    def write_cell(self, cell, key, box, office_text):
        from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Pt

        from .pdf_layout import set_run
        lines = self.labels.get(key)
        if not lines:
            return
        ink = fitz.Rect()
        for line in lines:
            for span in line:
                ink.include_rect(span["bbox"])
        left, right = ink.x0-box[0], box[2]-ink.x1
        top, bottom = ink.y0-box[1], box[3]-ink.y1
        valign = WD_CELL_VERTICAL_ALIGNMENT
        cell.vertical_alignment = (valign.TOP if bottom > 3*top else
                                   valign.BOTTOM if top > 3*bottom else valign.CENTER)
        paragraph = cell.paragraphs[0]
        # Keep a spare em for font substitution. On a very narrow label even
        # the default cell padding alone can consume the entire column.
        indent = max(0, min(left, right, left+right-lines[0][0]["size"]))
        if abs(left-right) < 1:
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        elif left > right:
            paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            paragraph.paragraph_format.right_indent = Pt(indent)
        else:
            paragraph.paragraph_format.left_indent = Pt(indent)
        paragraph.paragraph_format.space_before = Pt(0)
        paragraph.paragraph_format.space_after = Pt(0)
        paragraph.paragraph_format.line_spacing = 1
        for i, spans in enumerate(lines):
            if i:
                paragraph.add_run().add_break()
            for span in spans:
                set_run(paragraph.add_run(office_text(span["text"])), span)


def _style(table, paths, images, paints, blocks):
    grid = verified_grid(table, paths, images, paints)
    if not grid:
        return None
    xs, ys, cells, pen, backgrounds, _ = grid
    if not backgrounds:
        return None
    slots, fills = {}, {}
    for i, (r0, c0, r1, c1, _) in enumerate(cells):
        if i in backgrounds:
            color, seq = backgrounds[i]
            rect = fitz.Rect(xs[c0], ys[r0], xs[c1], ys[r1])
            # Check the whole ink extent, including earlier glyphs merged by
            # MuPDF into one span. A later fill may deliberately hide them.
            if any(op == "fill-text" and rect.intersects(bounds) for op, bounds in paints[:seq]):
                return None
        for row in range(r0, r1):
            for col in range(c0, c1):
                slots[row, col] = i
                if i in backgrounds:
                    fills[row, col] = color

    box = fitz.Rect(table.bbox)
    labels = {}
    for block in blocks:
        for line in block.get("lines", ()):
            runs = {}
            for span in line["spans"]:
                bounds = fitz.Rect(span["bbox"])
                if not box.intersects(bounds):
                    continue
                if (tuple(line["dir"]) != (1., 0.) or line.get("wmode") or span.get("alpha", 255) != 255
                        or _INVALID_XML.search(span.get("office_font", font_name(span["font"])))
                        or not all(map(math.isfinite, bounds)) or not 1 <= span["size"] <= 400):
                    return None
                x, y = span["origin"]
                index = slots.get((bisect_right(ys, y)-1, bisect_right(xs, x)-1))
                if index is None:
                    return None
                r0, c0, r1, c1, _ = cells[index]
                if not fitz.Rect(xs[c0], ys[r0], xs[c1], ys[r1]).contains(bounds):
                    return None
                runs.setdefault((r0, c0), []).append(span)
            for key, spans in runs.items():
                labels.setdefault(key, []).append(spans)
    # Never change the text or order selected by the existing table detector.
    for r, c, _, _, value in cells:
        lines = labels.get((r, c), [])
        for previous, current in zip(lines, lines[1:]):
            # A missing horizontal rule can turn two distinct rows into an
            # apparent multiline label. Don't infer common styling across it.
            step = current[0]["origin"][1]-previous[0]["origin"][1]
            size = max(s["size"] for s in previous+current)
            if not size <= step <= 2*size:
                return None
        observed = "\n".join("".join(span["text"] for span in line) for line in lines)
        if observed != value:
            return None
    return TableStyle(pen, fills, labels) if labels else None


def table_styles(page, tables, blocks, checkpoint):
    """Optional formatting only. Avoid isolating paints or rasterizing pages."""
    ruled = [t for t in tables if not getattr(t, "borderless", False)]
    if not ruled or len(tables) > 32 or len(blocks) > 4096:
        return {}
    try:
        paints = page.get_bboxlog()
        kinds = {kind for kind, _ in paints}
        if ("fill-path" not in kinds or len(paints) > 8192 or page.rotation
                or page.first_annot or page.first_widget
                or kinds - {"fill-path", "stroke-path", "fill-text", "fill-image"}):
            return {}
        # Parse just this page. Clipping, forms, patterns and external graphics
        # state can change the visible colors without changing a path's bbox.
        contents = page.read_contents()
        # The isolated stream has no cross-reference table. Do not resolve
        # indirect marked-content operands or parse unbounded inline data.
        if len(contents) > 4_000_000 or re.search(rb"\b\d+\s+\d+\s+R\b", contents):
            return {}
        stream = DecodedStreamObject()
        stream.set_data(contents)
        unsafe = {b"gs", b"Do", b"W", b"W*", b"sh", b"scn", b"SCN", b"Tr"}
        try:
            if any(op in unsafe for _, op in ContentStream(stream, None).operations):
                return {}
        except AssertionError:
            # pypdf cannot resolve indirect operands in a standalone stream.
            return {}
        paths = page.get_drawings(extended=True)
        if (len(paths) > 4096 or sum(len(p.get("items", ())) for p in paths) > 8192
                or any(p["type"] not in ("s", "f", "fs") for p in paths)):
            return {}
    except (PdfReadError, RuntimeError, ValueError, TypeError, IndexError, KeyError, OverflowError):
        return {}
    images = [{"bbox": box} for op, box in paints if op == "fill-image"]
    plans = {}
    for table in ruled:
        checkpoint()
        box = fitz.Rect(table.bbox)
        if any(other is not table and box.intersects(other.bbox) for other in tables):
            continue
        try:
            style = _style(table, paths, images, paints, blocks)
        except (ValueError, TypeError, IndexError, KeyError, RuntimeError, ZeroDivisionError, OverflowError):
            continue
        if style:
            plans[id(table)] = style
    return plans
