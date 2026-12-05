"""Render an individual PDF image's clips without flattening other objects."""
import copy
import io
import re
import xml.etree.ElementTree as ET

import fitz
from PIL import Image, ImageChops

SVG = "{http://www.w3.org/2000/svg}"
XLINK = "{http://www.w3.org/1999/xlink}href"


def positioned_images(page, blocks, dpi=150):
    images = [block for block in blocks if block["type"] == 1 and block.get("painted_image")]
    if not images:
        return []
    root = ET.fromstring(page.get_svg_image(text_as_path=False))
    definitions = {node.get("id"): node for node in root.iter() if node.get("id")}
    leaves = []

    def walk(node, matrix, clips=()):
        if node.tag == SVG+"defs":
            return
        transform = node.get("transform", "")
        if transform:
            values = re.fullmatch(r"matrix\(([^)]+)\)", transform)
            if not values:
                raise ValueError("Unsupported image SVG transform")
            numbers = [float(value) for value in re.split(r"[\s,]+", values[1].strip())]
            matrix = fitz.Matrix(*numbers)*matrix
        reference = node.get("clip-path")
        if reference:
            match = re.fullmatch(r"url\(#([^)]+)\)", reference)
            if not match or match[1] not in definitions:
                raise ValueError("Missing image clip")
            clips = (*clips, (definitions[match[1]], matrix))
        source = node
        if node.tag == SVG+"use":
            source = definitions.get(node.get(XLINK, "").lstrip("#"))
        if source is not None and source.tag == SVG+"image":
            x, y = float(node.get("x", 0)), float(node.get("y", 0))
            width, height = float(source.get("width", 0)), float(source.get("height", 0))
            leaves.append((node, fitz.Rect(x, y, x+width, y+height)*matrix, clips))
        for child in node:
            walk(child, matrix, clips)

    try:
        walk(root, fitz.Matrix(1, 1))
        result = []
        for block in images:
            found = next((i for i, (_, box, _) in enumerate(leaves)
                          if all(abs(a-b) < .2 for a, b in zip(box, block["bbox"]))), None)
            if found is None:
                return None
            target, box, clips = leaves.pop(found)
            if not clips and not block.get("mask"):
                result.append(block)
                continue
            canvas = copy.deepcopy(root)
            selected = next(clone for original, clone in zip(root.iter(), canvas.iter()) if original is target)

            def prune(node):
                if node is selected or node.tag == SVG+"defs":
                    return True
                for child in list(node):
                    if not prune(child):
                        node.remove(child)
                return bool(len(node))

            prune(canvas)
            defs = next((node for node in canvas if node.tag == SVG+"defs"), None)
            if defs is None:
                defs = ET.Element(SVG+"defs")
                canvas.insert(0, defs)
            # MuPDF reuses previously painted images through <use>. Retain
            # those referenced resources inside defs, without repainting them.
            existing = {node.get("id") for node in defs.iter()}
            for name, image in definitions.items():
                if image.tag == SVG+"image" and name not in existing:
                    defs.append(copy.deepcopy(image))
            if selected.tag == SVG+"image":
                selected.attrib.pop("id", None)
            bounds = box & page.rect
            if bounds.is_empty:
                continue
            with fitz.open(stream=ET.tostring(canvas), filetype="svg") as svg:
                pixmap = svg[0].get_pixmap(dpi=dpi, alpha=True, clip=bounds)
            with Image.open(io.BytesIO(pixmap.tobytes("png"))) as painted:
                painted = painted.convert("RGBA")
            # MuPDF's SVG reader does not apply clipPath. Render each actual
            # clip geometry as a mask, including its fill rule and inherited
            # transform, then intersect it with the image's own alpha.
            for clip, matrix in clips:
                mask_svg = ET.Element(SVG+"svg", dict(root.attrib))
                group = ET.SubElement(mask_svg, SVG+"g", transform="matrix({})".format(
                    ",".join(map(str, (matrix.a, matrix.b, matrix.c, matrix.d, matrix.e, matrix.f)))))
                for child in clip:
                    shape = copy.deepcopy(child)
                    for node in shape.iter():
                        node.set("fill", "white"); node.set("stroke", "none")
                        if node.get("clip-rule"):
                            node.set("fill-rule", node.get("clip-rule"))
                    group.append(shape)
                with fitz.open(stream=ET.tostring(mask_svg), filetype="svg") as svg:
                    mask_pix = svg[0].get_pixmap(dpi=dpi, alpha=True, clip=bounds)
                with Image.open(io.BytesIO(mask_pix.tobytes("png"))) as mask:
                    painted.putalpha(ImageChops.multiply(painted.getchannel("A"), mask.getchannel("A")))
            stream = io.BytesIO()
            painted.save(stream, "PNG")
            scale = dpi/72
            result.append(dict(block, image=stream.getvalue(),
                               bbox=(pixmap.x/scale, pixmap.y/scale,
                                     (pixmap.x+pixmap.width)/scale, (pixmap.y+pixmap.height)/scale),
                               transform=(1, 0, 0, 1, 0, 0), clipped=True))
        return result
    except (ValueError, TypeError, IndexError, ET.ParseError):
        return None
