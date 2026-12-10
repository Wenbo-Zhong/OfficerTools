"""Editable Office paths for PDF line, rectangle, quad and cubic operators."""
import re

import fitz


def font_name(name):
    name = re.sub(r"^[A-Z]{6}\+", "", name)
    base = re.sub(r"[-,](BoldItalic|BoldOblique|Bold|Italic|Oblique|Regular|Roman|Book)$", "", name)
    return {"Helvetica": "Arial", "Times": "Times New Roman", "Times-Roman": "Times New Roman",
            "Courier": "Courier New", "ArialMT": "Arial", "TimesNewRomanPSMT": "Times New Roman",
            "SimSun": "宋体", "SimHei": "黑体"}.get(base, base)


def path_commands(path):
    if "commands" in path:
        return path["commands"]
    commands, last = [], None
    for item in path["items"]:
        kind = item[0]
        if kind in ("l", "c"):
            if last != item[1]:
                commands.append(("m", [item[1]]))
            commands.append(("l" if kind == "l" else "c", list(item[2:])))
            last = item[-1]
        else:
            if kind == "re":
                rect = item[1]
                points = [rect.tl, rect.tr, rect.br, rect.bl]
                if item[2] < 0:
                    points.reverse()
            elif kind == "qu":
                quad = item[1]
                points = [quad.ul, quad.ur, quad.lr, quad.ll]
            else:
                raise ValueError("不支持的 PDF 路径：" + kind)
            commands.extend([("m", points[:1]), *[("l", [p]) for p in points[1:]], ("z", [])])
            last = None
    if path.get("closePath"):
        commands.append(("z", []))
    return commands


def editable_paths(page, image_clips=False, group_opacity=False):
    """Preserve supported geometry; reject appearances Office cannot represent."""
    from .pdf_path_geometry import filled, converted, dash_pattern
    paths = page.get_drawings(extended=True)
    multipliers = None
    if group_opacity:
        from .pdf_groups import path_opacities
        multipliers = path_opacities(page, paths)
        if multipliers is None:
            return None
    clips, result = [], []
    image_boxes = [fitz.Rect(box) for kind, box in page.get_bboxlog() if kind == "fill-image"]
    for index, path in enumerate(paths):
        level = path.get("level", 0)
        clips = [(depth, clip) for depth, clip in clips if depth < level]
        if path["type"] == "group":
            if (not group_opacity and path.get("opacity", 1) != 1
                    or path.get("blendmode", "Normal") != "Normal"):
                return None
        elif path["type"] == "clip":
            # Images crossing a complex clip still require their PDF appearance.
            if image_boxes and not image_clips and (len(path["items"]) != 1 or path["items"][0][0] != "re"
                                or any(not fitz.Rect(path["scissor"]).contains(box) for box in image_boxes)):
                return None
            clips.append((level, path))
        else:
            if multipliers is not None and index in multipliers:
                path = dict(path)
                for key in ("fill_opacity", "stroke_opacity"):
                    if path.get(key) is not None:
                        path[key] *= multipliers[index]
            if any(item[0] not in ("l", "c", "re", "qu") for item in path["items"]):
                return None
            active = [filled(path_commands(clip), clip.get("even_odd", False)) for _, clip in clips
                      if not (len(clip["items"]) == 1 and clip["items"][0][0] == "re"
                              and path.get("color") is None
                              and fitz.Rect(clip["scissor"]).contains(path["rect"]))]
            pattern, phase = dash_pattern(path.get("dashes"))
            if active or path.get("even_odd") or phase or any(value == 0 for value in pattern):
                try:
                    result.extend(converted(path, path_commands(path), active))
                except ValueError:
                    return None
            else:
                result.append(path)
    if any(kind == "fill-shade" for kind, _ in page.get_bboxlog()):
        from .pdf_shading import editable_shadings
        shadings = editable_shadings(page)
        if shadings is None:
            return None
        result.extend(shadings)
    return sorted(result, key=lambda path: path["seqno"])


def paint_order(page, blocks):
    """Attach draw sequence and measured glyph advances to PDF text/images."""
    origins, advances = {}, {}
    for trace in page.get_texttrace():
        for char in trace["chars"]:
            origin = tuple(round(value, 2) for value in char[2])
            origins[origin] = trace["seqno"]
            # Texttrace boxes have a one-em height, unlike the font-ascent
            # rectangles in rawdict. Their width is the glyph's own advance;
            # Tc/Tw/TJ spacing only moves the following glyph's origin.
            quad = fitz.recover_bbox_quad(tuple(trace["dir"]),
                                         {"size": trace["size"], "ascender": 1, "descender": 0}, char[3])
            advances[trace["seqno"], origin, char[0]] = abs(quad.ur-quad.ul)
    log = page.get_bboxlog()
    images = [(i, fitz.Rect(box)) for i, (kind, box) in enumerate(log) if kind == "fill-image"]
    for block in blocks:
        if block["type"] == 1:
            match = next(((i, box) for i, box in images if all(abs(a-b) < .1 for a, b in zip(box, block["bbox"]))), None)
            block["seqno"] = match[0] if match else 0
            block["painted_image"] = match is not None
            if match:
                images.remove(match)
        for line in block.get("lines", []):
            for span in line["spans"]:
                first = next(iter(span.get("chars", [])), {})
                origin = first.get("pdf_glyph_origin", span["origin"])
                span["seqno"] = origins.get(tuple(round(v, 2) for v in origin), len(log))
                for char in span.get("chars", []):
                    origin = char.get("pdf_glyph_origin", char["origin"])
                    key = span["seqno"], tuple(round(v, 2) for v in origin), ord(char["c"])
                    if key in advances:
                        char["pdf_advance"] = advances[key]


def rgb(color):
    if len(color) == 1:
        color = color * 3
    if len(color) == 4:
        c, m, y, k = color
        color = (1-min(1,c+k), 1-min(1,m+k), 1-min(1,y+k))
    return "".join("{:02X}".format(round(max(0, min(1, x))*255)) for x in color)


def fully_covered(rect, seqno, paths):
    """Detect text completely covered by later opaque PDF fills."""
    import pyclipper
    from .pdf_path_geometry import filled, integers
    polygons = []
    for path in paths or []:
        if path["seqno"] <= seqno or path.get("fill") is None or path.get("fill_opacity", 1) != 1:
            continue
        if any(alpha != 1 for alpha in path.get("gradient", {}).get("opacities", [])):
            continue
        commands = path_commands(path)
        if path.get("rotation"):
            center = (path["rect"].tl+path["rect"].br)/2
            rotation = fitz.Matrix(path["rotation"])
            commands = [(kind, [(p-center)*rotation+center for p in points]) for kind, points in commands]
        polygons.extend(filled(commands, path.get("even_odd", False)))
    if not polygons:
        return False
    operation = pyclipper.Pyclipper()
    operation.AddPath(integers([rect.tl, rect.tr, rect.br, rect.bl]), pyclipper.PT_SUBJECT, True)
    operation.AddPaths(polygons, pyclipper.PT_CLIP, True)
    return not operation.Execute(pyclipper.CT_DIFFERENCE, pyclipper.PFT_NONZERO, pyclipper.PFT_NONZERO)


def word_canvas(paragraph, rect):
    """Keep DrawingML paths, pictures and text in one ordered page group."""
    from docx.oxml import OxmlElement, parse_xml
    from docx.oxml.ns import nsdecls
    anchor = parse_xml(
        '<wp:anchor {} distT="0" distB="0" distL="0" distR="0" simplePos="0" relativeHeight="1" '
        'behindDoc="0" locked="0" layoutInCell="1" allowOverlap="1">'
        '<wp:simplePos x="0" y="0"/><wp:positionH relativeFrom="page"><wp:posOffset>0</wp:posOffset></wp:positionH>'
        '<wp:positionV relativeFrom="page"><wp:posOffset>0</wp:posOffset></wp:positionV>'
        '<wp:extent cx="{w}" cy="{h}"/><wp:wrapNone/><wp:docPr id="{id}" name="PDF page"/>'
        '<wp:cNvGraphicFramePr/><a:graphic><a:graphicData uri="http://schemas.microsoft.com/office/word/2010/wordprocessingGroup">'
        '<wpg:wgp xmlns:wpg="http://schemas.microsoft.com/office/word/2010/wordprocessingGroup">'
        '<wpg:cNvGrpSpPr/><wpg:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{w}" cy="{h}"/>'
        '<a:chOff x="0" y="0"/><a:chExt cx="{w}" cy="{h}"/></a:xfrm></wpg:grpSpPr>'
        '</wpg:wgp></a:graphicData></a:graphic></wp:anchor>'.format(
            nsdecls("wp", "a"), w=round(rect.width*12700), h=round(rect.height*12700), id=paragraph.part.next_id))
    drawing = OxmlElement("w:drawing")
    drawing.append(anchor)
    paragraph.add_run()._r.append(drawing)
    canvas = anchor.find(".//{http://schemas.microsoft.com/office/word/2010/wordprocessingGroup}wgp")
    # Word importers may normalize group bounds from their visible children.
    # An unpainted page rectangle fixes the coordinate system for sparse pages.
    bounds = word_shape(rect)
    bounds[1].append(parse_xml('<a:prstGeom {} prst="rect"><a:avLst/></a:prstGeom>'.format(nsdecls("a"))))
    bounds[1].append(OxmlElement("a:noFill"))
    line = OxmlElement("a:ln"); line.append(OxmlElement("a:noFill")); bounds[1].append(line)
    canvas.append(bounds)
    return canvas


def word_shape(box, angle=0):
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls
    return parse_xml(
        '<wps:wsp xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" {}>'
        '<wps:cNvSpPr/><wps:spPr><a:xfrm rot="{}"><a:off x="{}" y="{}"/>'
        '<a:ext cx="{}" cy="{}"/></a:xfrm></wps:spPr><wps:bodyPr/></wps:wsp>'.format(
            nsdecls("a"), round((angle % 360)*60000), round(box.x0*12700), round(box.y0*12700),
            round(max(.01, box.width)*12700), round(max(.01, box.height)*12700)))


def add_word_path(canvas, path):
    shape = word_shape(path["rect"], path.get("rotation", 0))
    _drawing_properties(shape[1], path, 1)
    canvas.append(shape)
    return shape


def add_ppt_path(slide, path, scale, ox, oy):
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Pt
    from pptx.oxml.ns import qn
    box = path["rect"]
    width, height = max(.01, box.width), max(.01, box.height)
    shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Pt(ox+box.x0*scale), Pt(oy+box.y0*scale),
                                   Pt(width*scale), Pt(height*scale))
    shape.rotation = path.get("rotation", 0)
    prop = shape._element.spPr
    _drawing_properties(prop, path, scale)
    style = shape._element.find(qn("p:style"))
    if style is not None:
        shape._element.remove(style)
    return shape


def _drawing_properties(prop, path, scale):
    from pptx.oxml.xmlchemy import OxmlElement
    from pptx.oxml.ns import qn
    from pptx.util import Pt
    box = path["rect"]
    width, height = max(.01, box.width), max(.01, box.height)
    preset = prop.find(qn("a:prstGeom"))
    if preset is not None:
        prop.remove(preset)
    geom = OxmlElement("a:custGeom")
    for tag in ("avLst", "gdLst", "ahLst", "cxnLst"):
        geom.append(OxmlElement("a:"+tag))
    rect = OxmlElement("a:rect")
    for key, value in (("l", "0"), ("t", "0"), ("r", "w"), ("b", "h")):
        rect.set(key, value)
    geom.append(rect)
    paths = OxmlElement("a:pathLst")
    element = OxmlElement("a:path")
    element.set("w", str(round(width*1000)))
    element.set("h", str(round(height*1000)))
    element.set("fill", "norm" if path.get("fill") is not None else "none")
    element.set("stroke", "1" if path.get("color") is not None else "0")
    for kind, points in path_commands(path):
        command = OxmlElement("a:"+{"m": "moveTo", "l": "lnTo", "c": "cubicBezTo", "z": "close"}[kind])
        for p in points:
            point = OxmlElement("a:pt")
            point.set("x", str(round((p.x-box.x0)*1000)))
            point.set("y", str(round((p.y-box.y0)*1000)))
            command.append(point)
        element.append(command)
    paths.append(element); geom.append(paths); prop.insert(1, geom)
    def paint(parent, color, opacity):
        fill = OxmlElement("a:solidFill" if color is not None else "a:noFill")
        if color is not None:
            value = OxmlElement("a:srgbClr"); value.set("val", rgb(color))
            alpha = OxmlElement("a:alpha"); alpha.set("val", str(round(opacity*100000)))
            value.append(alpha); fill.append(value)
        parent.append(fill)
    if "gradient" in path:
        fill = OxmlElement("a:gradFill")
        fill.set("rotWithShape", "1")
        stops = OxmlElement("a:gsLst")
        for index, (position, color) in enumerate(path["gradient"]["stops"]):
            stop = OxmlElement("a:gs")
            stop.set("pos", str(round(position*100000)))
            value = OxmlElement("a:srgbClr")
            value.set("val", rgb(color))
            alpha = OxmlElement("a:alpha")
            opacity = path["gradient"].get("opacities")
            opacity = opacity[index] if opacity is not None else path.get("fill_opacity", 1)
            alpha.set("val", str(round(opacity*100000)))
            value.append(alpha); stop.append(value); stops.append(stop)
        fill.append(stops)
        linear = OxmlElement("a:lin")
        linear.set("ang", str(round((path["gradient"].get("angle", 0) % 360)*60000)))
        linear.set("scaled", "0")
        fill.append(linear); prop.append(fill)
    else:
        paint(prop, path.get("fill"), path.get("fill_opacity") or 0)
    stroke = OxmlElement("a:ln")
    stroke.set("w", str(int(Pt((path.get("width") or 0)*scale))))
    stroke.set("cap", ("flat", "rnd", "sq")[min(2, max(path.get("lineCap") or (0,)))])
    paint(stroke, path.get("color"), path.get("stroke_opacity") or 0)
    dash = re.findall(r"[\d.]+", (path.get("dashes") or "").split("]")[0])
    if dash:
        pattern = [float(n) for n in dash]
        if len(pattern) % 2:
            pattern *= 2
        custom = OxmlElement("a:custDash")
        for i in range(0, len(pattern), 2):
            segment = OxmlElement("a:ds")
            for key, val in (("d", pattern[i]), ("sp", pattern[i+1])):
                segment.set(key, str(round(val/max(.01, path.get("width") or 1)*100000)))
            custom.append(segment)
        stroke.append(custom)
    stroke.append(OxmlElement("a:"+("miter", "round", "bevel")[min(2, int(path.get("lineJoin") or 0))]))
    prop.append(stroke)
