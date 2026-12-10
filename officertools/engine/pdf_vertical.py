"""Place genuine PDF vertical glyphs with their embedded Unicode/glyph map.

MuPDF stext-device's wmode=1 quads store the transformed font X axis
in ul-ll, the vertical advance in ur-ul and the glyph baseline in lr.
Use these measured values instead of guessing punctuation or Latin offsets.
"""
import math

import fitz


def prepare_vertical(span, record, target, font_cache):
    if span.get("office_vertical_glyphs") or not span.get("chars"):
        return
    family = record["family"]
    if family not in font_cache:
        font_cache[family] = fitz.Font(fontbuffer=record["data"])
    font = font_cache[family]
    chars, directions, heights = [], [], []
    for char in span["chars"]:
        if "pdf_glyph_origin" not in char or "pdf_quad" not in char:
            return
        quad = fitz.Quad(char["pdf_quad"])
        across = quad.ul-quad.ll
        height = abs(across)
        advance = font.glyph_advance(ord(char["c"]), wmode=1)
        if not .01 < height <= 4000 or not math.isfinite(advance) or advance <= .001:
            return
        direction = across/height
        down = (quad.ur-quad.ul)/advance
        if (abs(height-span["size"]) > .02 or abs(abs(down)-height) > .02
                or abs(across.x*down.x+across.y*down.y) > .02*height
                or across.x*down.y-across.y*down.x <= 0):
            # Sheared/reflected/nonuniform vertical fonts need a separate
            # transformed font; keep their actual appearance for now.
            return
        if target == "word" and (direction.x < .999 or abs(direction.y) > .001):
            return
        origin = fitz.Point(char["pdf_glyph_origin"])
        horizontal = across*font.glyph_advance(ord(char["c"]))
        upper = origin-down*span["ascender"]
        lower = origin-down*span["descender"]
        measured = fitz.Quad(upper, upper+horizontal, lower, lower+horizontal)
        chars.append(dict(char, pdf_origin=char["origin"], pdf_vertical_quad=char["pdf_quad"],
                          origin=tuple(origin), pdf_quad=tuple(tuple(p) for p in measured),
                          bbox=tuple(measured.rect)))
        directions.append(tuple(direction))
        heights.append(height)
    if any(math.dist(directions[0], direction) > .001 for direction in directions):
        return
    if target == "word" and any(
            abs(after["origin"][1]-before["origin"][1]-heights[0]) > .02
            for before, after in zip(chars, chars[1:])):
        # A single Writer textbox preserves source reading order. Restrict it
        # to measured one-em advances; irregular/negative advances stay visual.
        return
    bounds = fitz.Rect(chars[0]["bbox"])
    for char in chars[1:]:
        bounds |= fitz.Rect(char["bbox"])
    span["chars"], span["origin"], span["bbox"] = chars, chars[0]["origin"], tuple(bounds)
    span["office_glyph_direction"] = directions[0]
    span["office_vertical_glyphs"] = True
    span["size"] = span["font_height"] = heights[0]
    span.pop("text_deformation", None)


def word_vertical_box(span, baseline=.8, padding=.5):
    chars, height = span["chars"], span["font_height"]
    left = min(char["origin"][0] for char in chars)
    right = max(char["bbox"][2] for char in chars)
    top = chars[0]["origin"][1]-height*baseline
    bottom = chars[-1]["origin"][1]+max(height*(1-baseline), -span["descender"]*height)
    return left, top, max(1, right-left)+padding, bottom-top, 0


def word_text_order(ordered, text_boxes):
    """Preserve source reading order in Writer's grouped vertical text.

    Writer paints grouped text boxes in reverse child order. Reversing only
    disjoint text members restores PDF reading order without changing their
    coordinates or the graphics' order. Overlapping boxes keep their child order.
    """
    elements = [element for _, element in sorted(ordered, key=lambda item: item[0])]
    if any(first.intersects(second) for index, (_, first) in enumerate(text_boxes)
           for _, second in text_boxes[index+1:]):
        return elements
    text = {element for element, _ in text_boxes}
    positions = [index for index, element in enumerate(elements) if element in text]
    replacements = [elements[index] for index in reversed(positions)]
    for index, element in zip(positions, replacements):
        elements[index] = element
    return elements
