"""Recover text deformation from MuPDF's measured character quadrilaterals.

Rawdict's size is the geometric mean of the two transformed font axes. Treating
it as the font height stretches wide text vertically and clips narrow text.
The XML view of the same TextPage retains the original (possibly sheared or
reflected) quads, which rawdict's axis-aligned boxes cannot express.
"""
import math
import re
import xml.etree.ElementTree as ET

import fitz


_INVALID_XML = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F\uD800-\uDFFF\uFFFE\uFFFF]")


class OfficeText:
    """Mark unmappable PDF characters at the XML boundary without guessing glyphs."""

    def __init__(self):
        self.replaced = False

    def __call__(self, text):
        clean, count = _INVALID_XML.subn("\uFFFD", text)
        self.replaced |= bool(count)
        return clean

    def report(self):
        return "部分字符无法写入 Office，已用替代符号（�）标记，请对照原 PDF 校对。" if self.replaced else ""


def text_blocks(page):
    # Preserving images also asks MuPDF to rasterize shadings. Unbounded radial
    # shadings can overflow the raster dimensions on x86 even for a text-only
    # extraction. Image paints are handled separately by the layer exporter.
    flags = fitz.TEXTFLAGS_DICT & ~fitz.TEXT_MEDIABOX_CLIP & ~fitz.TEXT_PRESERVE_IMAGES
    text_page = page.get_textpage(flags=flags, clip=fitz.INFINITE_RECT())
    blocks = text_page.extractRAWDICT()["blocks"]
    for block in blocks:
        for line in block.get("lines", []):
            for span in line["spans"]:
                span["text"] = "".join(char["c"] for char in span["chars"])
    try:
        _geometry(text_page, blocks)
    except (ET.ParseError, ValueError, TypeError, KeyError):
        # The original Unicode is kept even if malformed XML/control characters
        # prevent a reliable geometry match. Preserve the actual PDF appearance.
        for block in blocks:
            for line in block.get("lines", []):
                for span in line["spans"]:
                    span["text_deformation"] = "无法确认文字几何"
    return blocks


def _geometry(text_page, blocks):
    measured = iter(ET.fromstring(text_page.extractXML()).iter("char"))
    for block in blocks:
        for line in block.get("lines", []):
            dx, dy = line["dir"]
            for span in line["spans"]:
                axes = []
                for char in span["chars"]:
                    value = next(measured, None)
                    if (value is None or value.get("c") != char["c"]
                            or math.dist(char["origin"], (float(value.get("x", "nan")),
                                                          float(value.get("y", "nan")))) > .01):
                        raise ValueError("PDF 字符几何与文字顺序不一致")
                    coords = tuple(map(float, value.get("quad", "").split()))
                    quad = fitz.Quad(tuple(zip(coords[::2], coords[1::2])))
                    char["pdf_quad"] = tuple(tuple(point) for point in quad)
                    if line.get("wmode"):
                        # MuPDF's vertical structured-text origin is the pen
                        # before advancement; quad.lr is the actual glyph
                        # baseline, also used by texttrace and native painting.
                        char["pdf_glyph_origin"] = tuple(quad.lr)
                    metrics = span["ascender"]-span["descender"]
                    if metrics <= 0:
                        continue
                    vertical = (quad.ll-quad.ul)/metrics
                    axes.append((dx*vertical.y-dy*vertical.x,
                                 dx*vertical.x+dy*vertical.y))
                if line.get("wmode"):
                    span["text_deformation"] = "竖排字体"
                elif not axes or any(not math.isfinite(value) for pair in axes for value in pair):
                    span["text_deformation"] = "无效文字变换"
                else:
                    height, shear = axes[0]
                    if abs(height) > .01 and all(math.dist(axes[0], axis) <= .02 for axis in axes[1:]):
                        span["font_axes"] = (height, shear)
                    if height <= .01:
                        span["text_deformation"] = "镜像文字"
                    elif abs(shear) > .01 or any(math.dist(axes[0], axis) > .02 for axis in axes[1:]):
                        span["text_deformation"] = "剪切文字"
                    else:
                        # Preserve unscaled text values verbatim: half-point
                        # Word font sizes must not round 24.0 down from 23.99999.
                        if abs(height-span["size"]) > .01:
                            span["font_height"] = height
                            span["text_scale"] = (span["size"]/height)**2
                            span["text_deformation"] = "非等比缩放文字"
    if next(measured, None) is not None:
        raise ValueError("PDF 字符几何与文字数量不一致")


def requires_appearance(blocks, word=False):
    for block in blocks:
        for line in block.get("lines", []):
            for span in line["spans"]:
                if _INVALID_XML.search(span.get("text", "")):
                    return True
                kind = span.get("text_deformation")
                if kind and not (word and kind == "非等比缩放文字"
                                 and 1 <= round(span["text_scale"]*100) <= 600):
                    return True
    return False
