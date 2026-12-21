"""PDF path boolean operations in point coordinates, without rasterization."""
import math
import re

import fitz
import pyclipper

SCALE = 1000
TOLERANCE = .04


def contours(commands):
    """Flatten only paths that require boolean or dash operations."""
    result, points = [], []

    def finish(closed=False):
        nonlocal points
        if len(points) > 1:
            if closed and points[-1] == points[0]:
                points.pop()
            result.append((points, closed))
        points = []

    def bezier(a, b, c, d, depth=0):
        baseline = d-a
        length = abs(baseline)
        distance = max(abs(baseline.x*(p.y-a.y)-baseline.y*(p.x-a.x))/length
                       if length else abs(p-a) for p in (b, c))
        if distance <= TOLERANCE or depth >= 16:
            points.append(d)
            return
        ab, bc, cd = (a+b)/2, (b+c)/2, (c+d)/2
        abc, bcd = (ab+bc)/2, (bc+cd)/2
        mid = (abc+bcd)/2
        bezier(a, ab, abc, mid, depth+1)
        bezier(mid, bcd, cd, d, depth+1)

    for kind, values in commands:
        if kind == "m":
            finish()
            points = [values[0]]
        elif kind == "l":
            points.extend(values)
        elif kind == "c":
            bezier(points[-1], *values)
        elif kind == "z":
            finish(True)
    finish()
    return result


def integers(points):
    return [(round(p.x*SCALE), round(p.y*SCALE)) for p in points]


def filled(commands, even_odd=False):
    paths = [integers(points) for points, _ in contours(commands) if len(points) >= 3]
    return pyclipper.SimplifyPolygons(paths, pyclipper.PFT_EVENODD if even_odd else pyclipper.PFT_NONZERO)


def intersect(subject, clips):
    for clip in clips:
        if not subject or not clip:
            return []
        operation = pyclipper.Pyclipper()
        operation.AddPaths(subject, pyclipper.PT_SUBJECT, True)
        operation.AddPaths(clip, pyclipper.PT_CLIP, True)
        subject = operation.Execute(pyclipper.CT_INTERSECTION, pyclipper.PFT_NONZERO, pyclipper.PFT_NONZERO)
    return subject


def contained(subject, boundary):
    """Check painted polygons, including holes and stroke outlines."""
    if not subject:
        return True
    if not boundary:
        return False
    operation = pyclipper.Pyclipper()
    operation.AddPaths(subject, pyclipper.PT_SUBJECT, True)
    operation.AddPaths(boundary, pyclipper.PT_CLIP, True)
    return not operation.Execute(pyclipper.CT_DIFFERENCE, pyclipper.PFT_NONZERO, pyclipper.PFT_NONZERO)


def dash_pattern(value):
    numbers = re.findall(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)", value or "[] 0")
    if not numbers:
        return [], 0
    pattern = [float(n) for n in numbers[:-1]]
    if len(pattern) % 2:
        pattern *= 2
    return pattern, float(numbers[-1])


def dashed(points, closed, pattern, phase):
    """PDF resets the dash phase at each subpath, not each line segment."""
    if not pattern or sum(pattern) <= 0:
        return [(points, closed)]
    phase %= sum(pattern)
    index = 0
    while phase > 0 and phase >= pattern[index]:
        phase -= pattern[index]
        index = (index+1) % len(pattern)
    remaining, segments, current = pattern[index]-phase, [], []
    walk = points+[points[0]] if closed else points
    for start, end in zip(walk, walk[1:]):
        length = abs(end-start)
        if not length:
            continue
        distance = 0
        while distance < length-1e-9:
            step = min(remaining, length-distance)
            a, b = start+(end-start)*(distance/length), start+(end-start)*((distance+step)/length)
            if index % 2 == 0:
                if not current:
                    current.append(a)
                current.append(b)
            distance += step
            remaining -= step
            if remaining < 1e-9:
                if current and index % 2 == 0:
                    segments.append((current, False))
                    current = []
                index = (index+1) % len(pattern)
                remaining = pattern[index]
    if current:
        segments.append((current, False))
    elif index % 2 == 0 and remaining == 0 and walk:
        segments.append(([walk[-1], walk[-1]], False))
    # A closed path's first/last dash is joined across the seam.
    if closed and len(segments) > 1 and segments[0][0][0] == segments[-1][0][-1]:
        segments[0] = (segments[-1][0][:-1]+segments[0][0], False)
        segments.pop()
    return segments


def stroked(commands, path):
    width = path.get("width") or 0
    if width <= 0:
        raise ValueError("Device hairline cannot be converted to a point-width outline")
    pattern, phase = dash_pattern(path.get("dashes"))
    if int(path.get("lineJoin") or 0) == 2:
        return _beveled(commands, path, pattern, phase)
    offset = pyclipper.PyclipperOffset(10, TOLERANCE*SCALE)
    join = (pyclipper.JT_MITER, pyclipper.JT_ROUND, pyclipper.JT_SQUARE)[min(2, int(path.get("lineJoin") or 0))]
    cap = (pyclipper.ET_OPENBUTT, pyclipper.ET_OPENROUND, pyclipper.ET_OPENSQUARE)[min(2, max(path.get("lineCap") or (0,)))]
    for points, closed in contours(commands):
        for segment, loop in dashed(points, closed, pattern, phase):
            values = integers(segment)
            if len(values) >= 2:
                offset.AddPath(values, join, pyclipper.ET_CLOSEDLINE if loop else cap)
    return offset.Execute(width*SCALE/2)


def _beveled(commands, path, pattern, phase):
    """Clipper's square join extends beyond a PDF bevel; construct real bevels."""
    polygons = []
    half = path["width"]/2
    cap = max(path.get("lineCap") or (0,))
    def add(points):
        values = integers(points)
        if not pyclipper.Orientation(values):
            values.reverse()
        polygons.append(values)
    for points, closed in contours(commands):
        for points, closed in dashed(points, closed, pattern, phase):
            walk = points+[points[0]] if closed else points
            directions = []
            for a, b in zip(walk, walk[1:]):
                if abs(b-a) > 1e-8:
                    directions.append((a, b, (b-a)/abs(b-a)))
            if not directions and points and cap == 1:
                count = max(16, math.ceil(math.pi/math.acos(max(-1, 1-TOLERANCE/max(TOLERANCE, half)))))
                add([points[0]+fitz.Point(math.cos(i*2*math.pi/count), math.sin(i*2*math.pi/count))*half
                     for i in range(count)])
            for i, (a, b, direction) in enumerate(directions):
                normal = fitz.Point(-direction.y, direction.x)*half
                start = a-direction*half if not closed and i == 0 and cap == 2 else a
                end = b+direction*half if not closed and i == len(directions)-1 and cap == 2 else b
                add([start+normal, end+normal, end-normal, start-normal])
            pairs = list(zip(directions, directions[1:]))
            if closed and directions:
                pairs.append((directions[-1], directions[0]))
            for (_, p, incoming), (_, _, outgoing) in pairs:
                before, after = fitz.Point(-incoming.y, incoming.x)*half, fitz.Point(-outgoing.y, outgoing.x)*half
                for sign in (-1, 1):
                    add([p, p+before*sign, p+after*sign])
            if not closed and cap == 1 and directions:
                count = max(16, math.ceil(math.pi/math.acos(max(-1, 1-TOLERANCE/max(TOLERANCE, half)))))
                for center in (directions[0][0], directions[-1][1]):
                    add([center+fitz.Point(math.cos(i*2*math.pi/count), math.sin(i*2*math.pi/count))*half
                         for i in range(count)])
    return pyclipper.SimplifyPolygons(polygons, pyclipper.PFT_NONZERO)


def polygon_path(polygons, source, color, opacity):
    commands, points = [], []
    for polygon in polygons:
        values = [fitz.Point(x/SCALE, y/SCALE) for x, y in polygon]
        if len(values) < 3:
            continue
        commands.extend([("m", values[:1]), *[("l", [p]) for p in values[1:]], ("z", [])])
        points.extend(values)
    if not points:
        return None
    return {**source, "commands": commands,
            "rect": fitz.Rect(min(p.x for p in points), min(p.y for p in points),
                              max(p.x for p in points), max(p.y for p in points)),
            "type": "f", "fill": color, "fill_opacity": opacity, "color": None,
            "even_odd": False, "dashes": "[] 0"}


def converted(path, commands, clips):
    result = []
    if path.get("fill") is not None:
        item = polygon_path(intersect(filled(commands, path.get("even_odd", False)), clips),
                            path, path["fill"], path.get("fill_opacity", 1))
        if item:
            result.append(item)
    if path.get("color") is not None:
        item = polygon_path(intersect(stroked(commands, path), clips),
                            path, path["color"], path.get("stroke_opacity", 1))
        if item:
            result.append(item)
    return result
