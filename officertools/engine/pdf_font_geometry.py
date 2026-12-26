"""Bake measured PDF font axes into editable TrueType glyphs."""
import io
import re

from fontTools.pens.recordingPen import DecomposingRecordingPen
from fontTools.pens.transformPen import TransformPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.subset import Subsetter
from fontTools.ttLib import TTFont


def geometry_source(record):
    font = TTFont(io.BytesIO(record["data"]))
    if "glyf" not in font:
        raise ValueError("文字变形需要 TrueType 轮廓")
    if font["OS/2"].fsType & 0x0100:
        raise ValueError("字体禁止子集嵌入，未生成变形字体")
    subset = Subsetter()
    subset.populate(unicodes=record["codes"])
    subset.subset(font)
    output = io.BytesIO()
    font.save(output)
    return output.getvalue()


def geometry_font(data, matrix, family):
    # Keep the source glyph set immutable while decomposing composite glyphs:
    # mutating it in place transforms a component twice when it is reused.
    original = TTFont(io.BytesIO(data))
    target = TTFont(io.BytesIO(data))
    glyph_set = original.getGlyphSet()
    for name in original.getGlyphOrder():
        if not original["glyf"][name].numberOfContours:
            continue
        source = DecomposingRecordingPen(glyph_set)
        glyph_set[name].draw(source)
        pen = TTGlyphPen(None)
        source.replay(TransformPen(pen, matrix))
        glyph = pen.glyph()
        glyph.recalcBounds(target["glyf"])
        target["glyf"][name] = glyph
    for name, (width, bearing) in original["hmtx"].metrics.items():
        old, new = original["glyf"][name], target["glyf"][name]
        # A glyph's drawing origin is xMin-LSB. Shearing changes xMin, so
        # scaling the old LSB alone shifts every glyph by a different amount.
        bearing = (new.xMin + round((bearing-old.xMin)*matrix[0])
                   if old.numberOfContours else round(bearing*matrix[0]))
        target["hmtx"].metrics[name] = (round(width*matrix[0]), bearing)
    for table in ("fpgm", "prep", "cvt ", "gasp", "VDMX"):
        if table in target:
            del target[table]
    postscript = re.sub(r"[^A-Za-z0-9-]", "", family)
    # Each transformed face needs a distinct ID, even with the same source font.
    for number, value in ((1, family), (3, postscript), (4, family), (6, postscript), (16, family)):
        for name in list(target["name"].names):
            if name.nameID == number:
                target["name"].setName(value, number, name.platformID, name.platEncID, name.langID)
        target["name"].setName(value, number, 3, 1, 0x409)
    output = io.BytesIO()
    target.save(output)
    return output.getvalue()
