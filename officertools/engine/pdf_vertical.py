"""Place genuine PDF vertical glyphs with their embedded Unicode/glyph map.

MuPDF stext-device's wmode=1 quads store the transformed font X axis
in ul-ll, the vertical advance in ur-ul and the glyph baseline in lr.
Use these measured values instead of guessing punctuation or Latin offsets.
"""
import math

import fitz


def prepare_vertical(span, record, target, font_cache, *, individual=False):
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
    if target == "word" and not individual and any(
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


def review_word_vertical(page, blocks, fonts):
    """Opt in to separate glyph placement only after an exact native replay.

    Work on copies. A failed check must leave the original text, geometry
    and appearance fallback untouched, including in isolated paint passes.
    """
    lines = [line for block in blocks for line in block.get("lines", ())]
    if not lines or not all(line.get("wmode") for line in lines):
        return
    spans = [span for line in lines for span in line["spans"]]
    if not 2 <= sum(len(s.get("chars", ())) for s in spans) <= 256:
        return
    try:
        log = page.get_bboxlog()
        if (not log or any(kind != "fill-text" for kind, _ in log)
                or page.first_annot or page.first_widget or page.get_drawings(extended=True)):
            return
        if all(span.get("office_vertical_glyphs") for span in spans):
            boxes = [fitz.Rect(log[span["seqno"]][1]) for span in spans]
            if not any(a.intersects(b) for i, a in enumerate(boxes) for b in boxes[i+1:]):
                return
        records = {record["family"]: record for record in fonts.records.values()}
        prepared = []
        for line in lines:
            fields = []
            for raw in line["spans"]:
                span = dict(raw)
                if span.get("office_vertical_glyphs"):
                    fields.append(span)
                    continue
                if span.get("text_deformation") != "竖排字体":
                    return
                record = records[span["office_font"]]
                prepare_vertical(span, record, "word", fonts.vertical_fonts, individual=True)
                if not span.get("office_vertical_glyphs"):
                    return
                chars = span["chars"]
                # Require a full point of clearance on both sides. Small
                # deviations and tighter lines did not reliably round-trip.
                if any(not span["size"]+2 <= round(b["origin"][1]-a["origin"][1], 4) <= 2*span["size"]
                       for a, b in zip(chars, chars[1:])):
                    return
                # Exact line spacing in grouped Word boxes does not preserve
                # arbitrary PDF advances. Keep the measured baseline per glyph.
                fields.extend(dict(span, text=ch["c"], chars=[ch], origin=ch["origin"],
                                   office_separate_glyph=True,
                                   bbox=ch["bbox"]) for ch in chars)
            prepared.append(fields)
        if not _independent_ink(page, [s for fields in prepared for s in fields], records):
            return
    except (ValueError, RuntimeError, TypeError, KeyError, IndexError, OverflowError):
        return
    for line, fields in zip(lines, prepared):
        for span in fields:
            span["office_independent_ink"] = True
        line["spans"] = fields


def _independent_ink(page, fields, records):
    """Verify every paint and the actual glyph bounds before reordering."""
    traces = page.get_texttrace()
    if (not traces or any(t["type"] != 0 or t["opacity"] != 1 or t.get("layer")
                          or t["wmode"] != 1 for t in traces)):
        return False
    source = [(t["seqno"], code, pos) for t in traces for code, _, pos, _ in t["chars"]]
    glyphs = [(i, s, c) for i, s in enumerate(fields) for c in s["chars"]]
    width, height = page.rect.width, page.rect.height
    if (len(source) != len(glyphs) or not 1 <= width <= 4096 or not 1 <= height <= 4096
            or width*height > 500000):
        return False
    with fitz.open() as replay:
        target = replay.new_page(width=width, height=height)
        names = {}
        for (seq, code, origin), (_, span, ch) in zip(source, glyphs):
            if (seq != span["seqno"] or code != ord(ch["c"]) or ch["c"].isspace()
                    or not ch["c"].isprintable() or abs(round(2*span["size"])-2*span["size"]) > .001
                    or math.dist(ch["origin"], origin) > .01 or span["color"] == 0xffffff
                    or not page.rect.contains(fitz.Rect(ch["bbox"]))):
                return False
            family = span["office_font"]
            if family not in names:
                names[family] = "Glyph{}".format(len(names))
                target.insert_font(fontname=names[family], fontbuffer=records[family]["data"])
            target.insert_text(ch["origin"], ch["c"], fontsize=span["size"],
                               fontname=names[family], color=fitz.sRGB_to_pdf(span["color"]))
        ink = target.get_bboxlog()
        if len(ink) != len(glyphs):
            return False
        # MuPDF expands each native glyph's ink bbox by one point. Keep
        # that clearance between boxes, including the new single-glyph ones.
        previous = []
        for (owner, _, _), (kind, box) in zip(glyphs, ink):
            rect = fitz.Rect(box)
            if (kind != "fill-text" or rect.is_empty or not page.rect.contains(rect)
                    or any(owner != other and rect.intersects(area) for other, area in previous)):
                return False
            previous.append((owner, rect))
        # Full RGBA, including originally blank areas. A clipped, hidden or
        # differently encoded glyph must never become a newly visible paint.
        matrix = fitz.Matrix(4, 4)
        return (page.get_pixmap(matrix=matrix, alpha=True).digest
                == target.get_pixmap(matrix=matrix, alpha=True).digest)


def word_vertical_box(span, baseline=.8, padding=.5):
    chars, height = span["chars"], span["font_height"]
    left = min(char["origin"][0] for char in chars)
    right = max(char["bbox"][2] for char in chars)
    top = chars[0]["origin"][1]-height*baseline
    bottom = chars[-1]["origin"][1]+max(height*(1-baseline), -span["descender"]*height)
    return left, top, max(1, right-left)+padding, bottom-top, 0


def word_text_order(ordered, text_boxes, *, independent_ink=False):
    """Preserve source reading order in Writer's grouped vertical text.

    Writer paints grouped text boxes in reverse child order. Reversing only
    disjoint text members restores PDF reading order without changing their
    coordinates or the graphics' order. Overlapping boxes keep their child order
    unless the native replay proved every glyph clear of the other boxes.
    """
    elements = [element for _, element in sorted(ordered, key=lambda item: item[0])]
    if not independent_ink and any(first.intersects(second) for index, (_, first) in enumerate(text_boxes)
                                   for _, second in text_boxes[index+1:]):
        return elements
    text = {element for element, _ in text_boxes}
    positions = [index for index, element in enumerate(elements) if element in text]
    replacements = [elements[index] for index in reversed(positions)]
    for index, element in zip(positions, replacements):
        elements[index] = element
    return elements
