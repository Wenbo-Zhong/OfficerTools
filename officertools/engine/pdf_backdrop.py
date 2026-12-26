"""Actual backdrop colors for checked uniform, bounded PDF path regions."""
import math

import fitz
import pyclipper

from .pdf_path_geometry import filled, polygon_path
from .pdf_shapes import path_commands


def _distance(point, first, second):
    dx, dy = second[0]-first[0], second[1]-first[1]
    ratio = ((point[0]-first[0])*dx+(point[1]-first[1])*dy)/(dx*dx+dy*dy) if dx or dy else 0
    ratio = min(1, max(0, ratio))
    return math.hypot(point[0]-first[0]-ratio*dx, point[1]-first[1]-ratio*dy)


def _samples(polygons, text):
    """Two interior points in each filled component, outside holes and text.

    The caller has verified that every source paint has one RGB/Gray/CMYK color
    and that the geometry partitions every paint/clip boundary. Native
    samples determine that constant region's group/backdrop byte rounding;
    they never approximate gradients, images or other varying source colors.
    """
    all_points, attempts = [], 0
    edges = [(a, b) for contour in polygons for a, b in zip(contour, contour[1:]+contour[:1])]
    for outer in polygons:
        if not pyclipper.Orientation(outer):
            continue
        low, high = min(p[1] for p in outer), max(p[1] for p in outer)
        candidates = []
        for factor in (.5, .3, .7, .1, .9):
            y = low+(high-low)*factor
            crossings = sorted(a[0]+(b[0]-a[0])*(y-a[1])/(b[1]-a[1])
                               for a, b in edges if min(a[1], b[1]) <= y < max(a[1], b[1]))
            for left, right in zip(crossings[::2], crossings[1::2]):
                for portion in (.3, .7, .5):
                    attempts += 1
                    if attempts > 2048:
                        raise ValueError("背景区域候选点超过 2048 个，保留原合成")
                    x = left+(right-left)*portion
                    point = (math.floor(x/250)*250+125, math.floor(y/250)*250+125)
                    if pyclipper.PointInPolygon(point, outer) != 1:
                        continue
                    # .5 pt includes the .04 pt curve approximation and the
                    # corners of the native .25 pt sample, without edge AA.
                    if min(_distance(point, a, b) for a, b in edges) < 500:
                        continue
                    if any(bounds.contains(fitz.Point(point[0]/1000, point[1]/1000)) for bounds in text):
                        continue
                    if point not in candidates:
                        candidates.append(point)
                    if len(candidates) == 2:
                        break
                if len(candidates) == 2:
                    break
            if len(candidates) == 2:
                break
        if len(candidates) != 2:
            raise ValueError("背景区域无法取得两个离边界至少 0.5 磅的核验点")
        all_points.extend(candidates)
        if len(all_points) > 128:
            raise ValueError("背景区域核验点超过 128 个，保留原合成")
    if not all_points:
        raise ValueError("背景区域没有可核验的填充轮廓")
    return all_points


def native_region_colors(page, paths, checkpoint=None, *, verify_fill=False):
    """Use one display list and only 1x1 RGBA samples, never a page bitmap."""
    text = [fitz.Rect(box)+(-1, -1, 1, 1) for kind, box in page.get_bboxlog() if kind == "fill-text"]
    display = page.get_displaylist()
    colors, count = {}, 0
    for index, path in enumerate(paths):
        if checkpoint:
            checkpoint(message="核对第 {} / {} 个 PDF 背景区域".format(index+1, len(paths)))
        polygons = filled(path_commands(path))
        points = _samples(polygons, text)
        count += len(points)
        if count > 1024:
            raise ValueError("页面背景核验点超过 1024 个，保留原合成")
        values = []
        for x, y in points:
            clip = fitz.Rect((x-125)/1000, (y-125)/1000, (x+125)/1000, (y+125)/1000)
            pixmap = display.get_pixmap(matrix=fitz.Matrix(4, 4), clip=clip, alpha=True)
            if (pixmap.width, pixmap.height, pixmap.n) != (1, 1, 4):
                raise ValueError("背景核验未得到单个 RGBA 像素，保留原合成")
            values.append(pixmap.pixel(0, 0))
        if len(set(values)) != 1:
            raise ValueError("同一背景区域的原生颜色不一致，保留原合成")
        color = values[0]
        if verify_fill:
            # An isolated knockout paint blends with a transparent backdrop.
            # Keep the source opacity instead of quantizing it to a byte and
            # then quantizing again on Office export. Check premultiplied
            # components as well as alpha before accepting the source values.
            alpha = path["fill_opacity"] * 255
            expected = tuple(c * alpha for c in path["fill"]) + (alpha,)
            if not color[3] or any(abs(round(v)-s) > 2 for v, s in zip(expected, color)):
                raise ValueError("挖空组颜色或透明度与原生渲染不符，保留原合成")
            color = expected
        colors.setdefault(color, []).extend(polygons)
    result = []
    for (red, green, blue, alpha), polygons in colors.items():
        if not alpha:
            continue
        # Group partitioning can introduce boundaries where the actual source
        # color never changes. Cancel those shared edges before Office draws
        # them separately; otherwise opaque same-color neighbors gain AA gaps.
        clipper = pyclipper.Pyclipper()
        clipper.AddPaths(polygons, pyclipper.PT_SUBJECT, True)
        merged = clipper.Execute(pyclipper.CT_UNION, pyclipper.PFT_NONZERO, pyclipper.PFT_NONZERO)
        if sum(map(len, merged)) > 65536:
            raise ValueError("合并背景轮廓超过 65536 个顶点，保留原合成")
        result.append(polygon_path(merged, {"seqno": 0},
                                   (red/alpha, green/alpha, blue/alpha), alpha/255))
    return result
