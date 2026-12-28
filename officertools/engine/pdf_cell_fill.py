"""Check solid PDF table backgrounds independently of the Office format."""
import math

from .pdf_shapes import rgb


def solid_cell_fill(path, xs, ys, cells):
    """Return (anchor indices, RGB integer) or None for an unverified fill.

    Use the original rectangle operator, never just the paint's bounding box.
    A flat rectangle may cover several entire cells, including merged anchors.
    A combined fill/stroke must match a single cell's perimeter. Callers check
    brush order, border style, overlaps, and the surrounding table structure.
    """
    color = path.get("fill")
    items = path.get("items", ())
    if (path.get("type") not in ("f", "fs") or path.get("fill_opacity") != 1
            or "commands" in path or "gradient" in path or len(items) != 1 or items[0][0] != "re"
            or not color or len(color) not in (1, 3) or not all(0 <= v <= 1 for v in color)):
        return None
    rect = items[0][1]
    bounds = []
    for axis, value in zip((xs, ys, xs, ys), rect):
        if not axis or not math.isfinite(value):
            return None
        index = min(range(len(axis)), key=lambda i: abs(value - axis[i]))
        if abs(axis[index] - value) > .02:
            return None
        bounds.append(index)
    left, top, right, bottom = bounds
    if left >= right or top >= bottom:
        return None
    indices, covered = [], set()
    for index, (r0, c0, r1, c1, _) in enumerate(cells):
        if r0 >= bottom or r1 <= top or c0 >= right or c1 <= left:
            continue
        if not (top <= r0 < r1 <= bottom and left <= c0 < c1 <= right):
            return None
        if path["type"] == "fs" and indices:
            return None
        for row in range(r0, r1):
            for col in range(c0, c1):
                if (row, col) in covered:
                    return None
                covered.add((row, col))
        indices.append(index)
    if len(covered) != (bottom - top) * (right - left):
        return None
    return tuple(indices), int(rgb(color), 16)
