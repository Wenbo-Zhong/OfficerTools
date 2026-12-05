"""Normalized polygon cuts; no rasterization or third-party geometry runtime."""
import math


EPS = 1e-8


def polygon(crop):
    if not crop:
        return ((0., 0.), (1., 0.), (1., 1.), (0., 1.))
    if len(crop) == 4 and isinstance(crop[0], (int, float)):
        x0, y0, x1, y1 = crop
        return ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
    return tuple(tuple(point) for point in crop)


def bounds(crop):
    points = polygon(crop)
    return (min(p[0] for p in points), min(p[1] for p in points),
            max(p[0] for p in points), max(p[1] for p in points))


def cross(a, b):
    return a[0]*b[1] - a[1]*b[0]


def subtract(a, b):
    return a[0]-b[0], a[1]-b[1]


def area(points):
    return abs(sum(cross(a, b) for a, b in zip(points, points[1:]+points[:1]))) / 2


def intersection(a, b, c, d):
    ab, cd = subtract(b, a), subtract(d, c)
    denominator = cross(ab, cd)
    if abs(denominator) < EPS:
        return None
    ac = subtract(c, a)
    t, u = cross(ac, cd)/denominator, cross(ac, ab)/denominator
    return t, u, (a[0]+t*ab[0], a[1]+t*ab[1])


def nearest(points, point):
    best = None
    for i, (a, b) in enumerate(zip(points, points[1:]+points[:1])):
        delta = subtract(b, a)
        length = delta[0]**2 + delta[1]**2
        t = max(0, min(1, sum(x*y for x, y in zip(subtract(point, a), delta))/length)) if length else 0
        projected = a[0]+t*delta[0], a[1]+t*delta[1]
        distance = math.dist(projected, point)
        candidate = distance, i+t, projected
        if best is None or candidate[0] < best[0]:
            best = candidate
    return best


def contains(points, point):
    if nearest(points, point)[0] < EPS:
        return True
    x, y = point
    inside = False
    for a, b in zip(points, points[1:]+points[:1]):
        if (a[1] > y) != (b[1] > y) and x < (b[0]-a[0])*(y-a[1])/(b[1]-a[1])+a[0]:
            inside = not inside
    return inside


def _clean(points):
    result = []
    for point in points:
        if not result or math.dist(point, result[-1]) > EPS:
            result.append(point)
    if len(result) > 1 and math.dist(result[0], result[-1]) < EPS:
        result.pop()
    return tuple(result)


def split(crop, path, straight=False):
    """Split a simple polygon along an interior path with two boundary ends."""
    points = polygon(crop)
    path = _clean(path)
    if len(path) < 2 or math.dist(path[0], path[-1]) < .01:
        raise ValueError("切线太短，请拖动一条穿过页面的线。")
    if straight:
        hits = []
        for a, b in zip(points, points[1:]+points[:1]):
            hit = intersection(path[0], path[-1], a, b)
            if hit and -EPS <= hit[1] <= 1+EPS and not any(math.dist(hit[2], item[2]) < EPS for item in hits):
                hits.append(hit)
        if len(hits) != 2:
            raise ValueError("直线需要与当前页面边界相交两次，请调整切线。")
        hits.sort()
        path = hits[0][2], hits[-1][2]
    start, end = nearest(points, path[0]), nearest(points, path[-1])
    if start[0] > .05 or end[0] > .05:
        raise ValueError("自由切线请从页面边界附近开始，在另一处边界结束。")
    path = _clean((start[2], *path[1:-1], end[2]))
    if len(path) < 2:
        raise ValueError("切线起点与终点不能相同。")
    # A free cut must stay inside and cannot fold over itself or follow an edge.
    for i, (a, b) in enumerate(zip(path, path[1:])):
        midpoint = (a[0]+b[0])/2, (a[1]+b[1])/2
        if not contains(points, midpoint) or nearest(points, midpoint)[0] < EPS:
            raise ValueError("切线中间部分须位于当前页面内部。")
        for c, d in zip(points, points[1:]+points[:1]):
            hit = intersection(a, b, c, d)
            if hit and EPS < hit[0] < 1-EPS and -EPS <= hit[1] <= 1+EPS:
                raise ValueError("自由切线只能在起点和终点接触页面边界。")
        if i and nearest(points, a)[0] < EPS:
            raise ValueError("自由切线中间不能接触页面边界。")
        for j in range(i-1):
            hit = intersection(a, b, path[j], path[j+1])
            if hit and -EPS <= hit[0] <= 1+EPS and -EPS <= hit[1] <= 1+EPS:
                raise ValueError("自由切线不能自相交。")
    if start[1] > end[1]:
        start, end, path = end, start, path[::-1]
    forward = [points[i % len(points)] for i in range(math.floor(start[1])+1, math.ceil(end[1]))]
    backward = [points[i % len(points)] for i in range(math.floor(end[1])+1, math.ceil(start[1]+len(points)))]
    pieces = (_clean((path[0], *forward, path[-1], *path[-2:0:-1])),
              _clean((*path, *backward)))
    if any(len(piece) < 3 or area(piece) < .0001 for piece in pieces):
        raise ValueError("切线产生的页面过小，请调整切线。")
    return pieces


def clip_pdf_page(doc, page, crop):
    """Wrap original PDF operators in a clipping path, preserving all vectors."""
    import fitz
    points = polygon(crop)
    rect = page.rect
    derotation, rotation = page.derotation_matrix, page.rotation
    # MuPDF's transformation matrix for a rotated page omits CropBox offsets.
    page.set_rotation(0)
    inverse = ~page.transformation_matrix
    page.set_rotation(rotation)
    mapped = [fitz.Point(x*rect.width, y*rect.height) * derotation * inverse for x, y in points]
    commands = ["q", "{:.8f} {:.8f} m".format(*mapped[0])]
    commands.extend("{:.8f} {:.8f} l".format(*point) for point in mapped[1:])
    commands.append("h W n")
    first, last = doc.get_new_xref(), doc.get_new_xref()
    for xref, data in ((first, "\n".join(commands).encode("ascii")), (last, b"\nQ\n")):
        doc.update_object(xref, "<<>>")
        doc.update_stream(xref, data)
    streams = [first, *page.get_contents(), last]
    doc.xref_set_key(page.xref, "Contents", "[{}]".format(" ".join("{} 0 R".format(x) for x in streams)))
    # Annotation rectangles do not obey the page content clip. Keep only whole
    # links inside the cut, so invisible page portions cannot remain clickable.
    for link in page.get_links():
        box = link["from"]
        corners = tuple((p.x/rect.width, p.y/rect.height) for p in (box.tl, box.tr, box.br, box.bl))
        inside = all(contains(points, corner) for corner in corners)
        crosses = any(hit and EPS < hit[0] < 1-EPS and EPS < hit[1] < 1-EPS
                      for a, b in zip(corners, corners[1:]+corners[:1])
                      for c, d in zip(points, points[1:]+points[:1])
                      for hit in [intersection(a, b, c, d)])
        if not inside or crosses:
            page.delete_link(link)
