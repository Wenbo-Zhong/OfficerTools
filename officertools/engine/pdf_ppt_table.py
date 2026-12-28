"""Write a checked, uniformly ruled PDF grid as one native PowerPoint table."""
import math

from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.exc import PythonPptxError
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Pt

from .pdf_shapes import font_name


def _edges(points, scale, offset):
    # Round edges, then take differences so a large table cannot accumulate
    # a positional error from independently rounded row and column sizes.
    edges = [round((offset + value * scale) * Pt(1)) for value in points]
    if len(edges) < 2 or any(b <= a for a, b in zip(edges, edges[1:])):
        raise ValueError("Invalid table boundaries")
    return edges


def _check_grid(rows, columns, cells):
    occupied = set()
    starts = set()
    for top, left, bottom, right, _ in cells:
        if not (0 <= top < bottom <= rows and 0 <= left < right <= columns):
            raise ValueError("Invalid cell span")
        starts.add(top)
        for row in range(top, bottom):
            for col in range(left, right):
                if (row, col) in occupied:
                    raise ValueError("Overlapping cells")
                occupied.add((row, col))
    # Impress can drop the remaining rows and move the whole table to the
    # slide origin if an entire row is made up of vertical continuations.
    if len(starts) != rows or len(occupied) != rows * columns:
        raise ValueError("Missing cell or redundant row boundary")


def _format_cell(cell, color, width):
    cell.margin_left = cell.margin_right = cell.margin_top = cell.margin_bottom = 0
    cell.vertical_anchor = MSO_ANCHOR.TOP
    props = cell._tc.get_or_add_tcPr()
    # python-pptx has no high-level API for individual cell borders.
    for side in ("L", "R", "T", "B"):
        edge = OxmlElement("a:ln" + side)
        edge.set("w", str(width))
        fill = OxmlElement("a:solidFill")
        rgb = OxmlElement("a:srgbClr")
        rgb.set("val", color)
        fill.append(rgb)
        edge.append(fill)
        props.append(edge)
    cell.fill.background()
    text = cell.text_frame
    text.word_wrap = False
    text.auto_size = MSO_AUTO_SIZE.NONE
    paragraph = text.paragraphs[0]
    paragraph.alignment = PP_ALIGN.LEFT
    paragraph.space_before = paragraph.space_after = Pt(0)
    # Even empty cells have a paragraph. A default 18 pt line can enlarge a
    # tightly spaced row during import, moving all subsequent horizontal rules.
    paragraph.font.size = Pt(1)


def _put_run(paragraph, span, scale):
    text, size = span["text"], span["size"]
    if (not text or any(ord(ch) < 32 or ch in "\u0085\u2028\u2029" for ch in text)
            or span.get("appearance_preserved")
            or span.get("alpha", 255) != 255 or not 0 <= span["color"] <= 0xFFFFFF
            or span.get("text_deformation") or span.get("office_vertical_glyphs")
            or span.get("office_geometry_font") or not 1 <= size * scale <= 4000):
        raise ValueError("The cell requires positioned text")
    run = paragraph.add_run()
    run.text = text
    font = run.font
    font.name = span.get("office_font") or font_name(span["font"])
    font.size = Pt(size * scale)
    font.bold = bool(span["flags"] & 16)
    font.italic = bool(span["flags"] & 2)
    font.color.rgb = RGBColor.from_string(f'{span["color"]:06X}')
    props = run._r.get_or_add_rPr()
    props.set("kern", "400000")
    for name in ("ea", "cs"):
        family = OxmlElement("a:" + name)
        family.set("typeface", font.name)
        props.append(family)


def _put_text(cell, content, left, top, right, bottom, scale):
    lines = [[content]] if isinstance(content, dict) else content
    previous_y = None
    for line in lines:
        x, y = line[0]["origin"]
        size = line[0]["size"]
        inset = y - top - size
        if not (left <= x < right and inset >= 0 and y + .25 * size <= bottom):
            raise ValueError("The cell is too small for its baseline")
        if previous_y is None:
            # As in span_box, preserve the first baseline one em below the
            # inset. Do not apply exact paragraph spacing to this first line.
            cell.margin_left = Pt((x - left) * scale)
            cell.margin_top = Pt(inset * scale)
            paragraph = cell.text_frame.paragraphs[0]
        else:
            paragraph = cell.text_frame.add_paragraph()
            paragraph.alignment = PP_ALIGN.LEFT
            paragraph.space_before = paragraph.space_after = Pt(0)
            paragraph.line_spacing = Pt((y - previous_y) * scale)
        paragraph.font.size = Pt(size * scale)
        for span in line:
            _put_run(paragraph, span, scale)
        previous_y = y


def add_ppt_table(slide, xs, ys, cells, color, width, scale, ox, oy, *, backgrounds=None):
    """Return a GraphicFrame, or leave the original slide intact on refusal.

    Each anchor is (row, column, exclusive bottom, exclusive right, content).
    Content is None, one span, or a list of lines each containing spans.
    The caller checks PDF paint order, glyph layout and grid-line coverage.
    """
    frame = None
    try:
        line_width = round(width * scale * Pt(1))
        if not (0 <= color <= 0xFFFFFF and scale > 0 and math.isfinite(scale)
                and 1 <= line_width <= Pt(1584)):
            return None
        line_color = f"{color:06X}"
        x, y = _edges(xs, scale, ox), _edges(ys, scale, oy)
        rows, columns = len(y) - 1, len(x) - 1
        cells = list(cells)
        _check_grid(rows, columns, cells)
        frame = slide.shapes.add_table(rows, columns, x[0], y[0], x[-1] - x[0], y[-1] - y[0])
        table = frame.table
        # Remove the default themed header, background and banded rows.
        table._tbl.tblPr.clear()
        for i, column in enumerate(table.columns):
            column.width = x[i+1] - x[i]
        for i, row in enumerate(table.rows):
            row.height = y[i+1] - y[i]
        for top, left, bottom, right, _ in cells:
            if bottom > top+1 or right > left+1:
                table.cell(top, left).merge(table.cell(bottom-1, right-1))
        for cell in table.iter_cells():
            _format_cell(cell, line_color, line_width)
        for top, left, bottom, right, span in cells:
            if backgrounds and (top, left) in backgrounds:
                fill = table.cell(top, left).fill
                fill.solid()
                fill.fore_color.rgb = RGBColor.from_string(f"{backgrounds[top, left]:06X}")
            if span is not None:
                _put_text(table.cell(top, left), span, xs[left], ys[top], xs[right], ys[bottom], scale)
        return frame
    except (ValueError, TypeError, KeyError, IndexError, OverflowError, AttributeError,
            RuntimeError, PythonPptxError):
        if frame is not None:
            element = frame._element
            element.getparent().remove(element)
        return None
