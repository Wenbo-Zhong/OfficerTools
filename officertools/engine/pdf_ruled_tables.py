"""Promote verified ruling and text to native PowerPoint tables."""
from bisect import bisect_right
import math

import fitz

from .pdf_layout import detected_tables, positioned_spans, table_cells
from .pdf_shapes import path_commands, rgb


def _borders(r0, c0, r1, c1):
    for r in (r0, r1):
        for c in range(c0, c1):
            yield "h", r, c
    for c in (c0, c1):
        for r in range(r0, r1):
            yield "v", c, r


def _axis_index(axis, value):
    index = min(range(len(axis)), key=lambda i: abs(axis[i]-value))
    # MuPDF can snap gaps, extend short edges or combine nearly parallel
    # rules. Never remove an original stroke based solely on that guess.
    if abs(axis[index]-value) > .02:
        raise ValueError("Grid vertex is not on an original ruling")
    return index


def _edges(path, xs, ys):
    start = last = None
    for op, points in path_commands(path):
        if op == "z" and start is not None:
            point = start
        elif op in ("m", "l"):
            point = (_axis_index(ys, points[0].y), _axis_index(xs, points[0].x))
        else:
            raise ValueError("Nonlinear table edge")
        if op == "m":
            start = point
        elif last is None:
            raise ValueError("Missing initial point")
        elif point != last:
            (r0, c0), (r1, c1) = sorted((last, point))
            if r0 == r1:
                for col in range(c0, c1):
                    yield "h", r0, col
            elif c0 == c1:
                for row in range(r0, r1):
                    yield "v", c0, row
            else:
                raise ValueError("Diagonal grid stroke")
        last = point


def _touches(box, other):
    # Rect.intersects treats a horizontal or vertical line as empty.
    x0, y0, x1, y1 = other
    return x1 >= box.x0 and x0 <= box.x1 and y1 >= box.y0 and y0 <= box.y1


def _verified(table, blocks, paths, images, paint_bounds):
    if not 2 <= table.col_count <= 64 or not 2 <= table.row_count <= 256:
        return None
    xs, ys, cells = table_cells(table)
    rows, cols = len(ys)-1, len(xs)-1
    if ((rows, cols) != (table.row_count, table.col_count) or rows*cols > 1024
            or any(b-a < 8 for axis in (xs, ys) for a, b in zip(axis, axis[1:]))):
        return None
    box = fitz.Rect(table.bbox)
    if any(_touches(box, image["bbox"]) for image in images):
        return None
    # Every slot must be owned by exactly one rectangular anchor, including
    # the covered slots in both directions of a merged heading.
    slots, required = {}, set()
    for index, (r0, c0, r1, c1, _) in enumerate(cells):
        if not (0 <= r0 < r1 <= rows and 0 <= c0 < c1 <= cols):
            return None
        required.update(_borders(r0, c0, r1, c1))
        for row in range(r0, r1):
            for col in range(c0, c1):
                if (row, col) in slots:
                    return None
                slots[row, col] = index
    if len(slots) != rows*cols:
        return None

    selected, actual, pen = [], set(), None
    for path in paths:
        if not _touches(box, path["rect"]):
            # A stroke's centreline can lie outside the table even while a
            # broad cap or join covers a label. Moving that label below the
            # stroke would hide text. Use MuPDF's conservative ink bounds.
            if path.get("color") is not None:
                seq = path["seqno"]
                if not 0 <= seq < len(paint_bounds) or _touches(box, paint_bounds[seq][1]):
                    return None
            continue
        if (path["type"] != "s" or not path.get("color") or path.get("fill") is not None
                or path.get("stroke_opacity") != 1 or path.get("dashes") != "[] 0"
                or any(path.get("lineCap", ())) or not .25 <= path["width"] <= 4):
            return None
        style = (int(rgb(path["color"]), 16), path["width"])
        if pen is not None and style != pen:
            return None
        pen = style
        edges = set(_edges(path, xs, ys))
        if not edges or not edges.issubset(required):
            return None
        actual.update(edges)
        selected.append(path)
    if actual != required or not selected:
        return None

    labels = {}
    for block in blocks:
        for line in block.get("lines", []):
            for span in line["spans"]:
                if not _touches(box, span["bbox"]):
                    continue
                if (tuple(line["dir"]) != (1., 0.) or line.get("wmode") or span.get("appearance_preserved")
                        or span.get("text_deformation") or span.get("office_geometry_font")
                        or span.get("office_vertical_glyphs") or span.get("alpha", 255) != 255
                        or not span["text"].strip() or not all(map(math.isfinite, span["bbox"]))):
                    return None
                x, y = span["origin"]
                key = bisect_right(ys, y)-1, bisect_right(xs, x)-1
                index = slots.get(key)
                if index is None or index in labels:
                    return None
                r0, c0, r1, c1, value = cells[index]
                rect = fitz.Rect(xs[c0], ys[r0], xs[c1], ys[r1])
                if value.strip() != span["text"].strip() or not rect.contains(fitz.Rect(span["bbox"])):
                    return None
                # The normal text path preserves custom spacing with separate
                # glyphs. A single table run would discard those positions.
                runs = list(positioned_spans(dict(line, spans=[span]), exact_glyphs=True))
                if len(runs) != 1 or runs[0] is not span:
                    return None
                labels[index] = span
    if (any(value.strip() and i not in labels for i, (*_, value) in enumerate(cells))
            or len(labels) < 2 or len(labels)*2 < len(cells)):
        return None
    entries = [(*cell[:4], labels.get(i)) for i, cell in enumerate(cells)]
    return (xs, ys, entries, *pen), selected, labels.values()


def promote_tables(slide, page, blocks, paths, images, scale, ox, oy, checkpoint):
    """Remove original objects only after an entire replacement succeeds."""
    from .pdf_ppt_table import add_ppt_table

    if (not paths or len(paths) > 4096 or sum(len(p.get("items", ())) for p in paths) > 8192
            or len(blocks) > 4096):
        return blocks, paths, []
    try:
        tables = detected_tables(page, "lines")
    except (RuntimeError, ValueError, IndexError, KeyError, ZeroDivisionError, OverflowError):
        return blocks, paths, []
    if len(tables) > 32:
        return blocks, paths, []
    paint_bounds = page.get_bboxlog()
    strokes, text, replacements = set(), set(), []
    for table in tables:
        checkpoint()
        if any(other is not table and _touches(fitz.Rect(table.bbox), other.bbox) for other in tables):
            continue
        try:
            plan = _verified(table, blocks, paths, images, paint_bounds)
        except (ValueError, TypeError, IndexError, KeyError, RuntimeError, ZeroDivisionError, OverflowError):
            continue
        if not plan:
            continue
        args, lines, spans = plan
        if any(id(s) in strokes for s in lines) or any(id(s) in text for s in spans):
            continue
        shape = add_ppt_table(slide, *args, scale, ox, oy)
        if shape is None:
            continue
        strokes.update(map(id, lines))
        text.update(map(id, spans))
        replacements.append((min(s["seqno"] for s in lines), shape._element))
    if not replacements:
        return blocks, paths, []
    for block in blocks:
        for line in block.get("lines", []):
            line["spans"] = [s for s in line["spans"] if id(s) not in text]
    return blocks, [p for p in paths if id(p) not in strokes], replacements
