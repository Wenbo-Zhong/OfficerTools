"""Re-embed editable SFNT fonts, preserving measured PDF Unicode/glyph mappings."""
import hashlib
import io
import re
import struct
import uuid

from fontTools.ttLib import TTFont, TTLibError, newTable
from fontTools.ttLib.tables._c_m_a_p import CmapSubtable
from lxml import etree

from .pdf_shapes import font_name

REL_FONT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/font"


def _bare(name):
    return re.sub(r"^[A-Z]{6}\+", "", name)


def _name(font, number, default=""):
    table = font["name"]
    record = table.getName(number, 3, 1, 0x409) or next((n for n in table.names if n.nameID == number), None)
    return record.toUnicode() if record else default


def _eot(data):
    """Uncompressed EOT 2.1; PowerPoint's application/x-fontdata is not raw TTF.

    Header: https://www.w3.org/submissions/EOT/#Version21
    Office: MS-OI29500 2.1.32, Part 1 Section 15.2.13.
    """
    font = TTFont(io.BytesIO(data))
    os2 = font["OS/2"]
    panose = bytes(getattr(os2.panose, key) for key in
                   ("bFamilyType", "bSerifStyle", "bWeight", "bProportion", "bContrast",
                    "bStrokeVariation", "bArmStyle", "bLetterForm", "bMidline", "bXHeight"))
    header = struct.pack("<4I10sBBIHH", 0, len(data), 0x00020001, 0, panose, 1,
                         bool(os2.fsSelection & 1), os2.usWeightClass, os2.fsType, 0x504C)
    header += struct.pack("<11I", *[getattr(os2, "ulUnicodeRange"+str(n), 0) for n in range(1, 5)],
                          *[getattr(os2, "ulCodePageRange"+str(n), 0) for n in range(1, 3)],
                          font["head"].checkSumAdjustment, 0, 0, 0, 0)
    for number in (1, 2, 5, 4):
        value = _name(font, number).encode("utf-16le")
        header += struct.pack("<HH", 0, len(value))+value
    header += struct.pack("<HH", 0, 0)  # Padding5, empty RootString
    return struct.pack("<I", len(header)+len(data))+header[4:]+data


class PdfFonts:
    def __init__(self, document, indexes, enabled=True):
        self.records, self.mapping, self.rejected = {}, {}, {}
        self.geometry_sources, self.geometry_records, self.geometry_rejected = {}, {}, {}
        self.vertical_fonts = {}
        if not enabled:
            return
        candidates = {}
        for n in indexes:
            page = document[n]
            by_name = {}
            for item in page.get_fonts(full=True):
                by_name.setdefault(_bare(item[3]), set()).add(item[0])
            for trace in page.get_texttrace():
                alias = _bare(trace["font"])
                xrefs = by_name.get(alias, set())
                if len(xrefs) != 1:
                    self.rejected[alias] = "字体资源无法唯一匹配"
                    continue
                xref = next(iter(xrefs))
                candidate = candidates.setdefault(xref, {"glyphs": {}, "pages": set(), "aliases": set(), "ambiguous": False})
                candidate["pages"].add(n)
                candidate["aliases"].add(alias)
                for code, glyph, *_ in trace["chars"]:
                    if code in candidate["glyphs"] and candidate["glyphs"][code] != glyph:
                        candidate["ambiguous"] = True
                    candidate["glyphs"][code] = glyph
        for xref, candidate in candidates.items():
            name, extension, _, data = document.extract_font(xref)
            try:
                if not data or extension not in ("ttf", "otf"):
                    raise ValueError("源 PDF 未提供可嵌入的 TrueType/OpenType 字体")
                font = TTFont(io.BytesIO(data))
                os2 = font.get("OS/2")
                if os2 is None:
                    raise ValueError("缺少字体嵌入权限标记")
                permissions = os2.fsType
                if permissions & 0x0202 or (permissions & 0x0004 and not permissions & 0x0008):
                    raise ValueError("字体不允许可编辑嵌入")
                if permissions & 0x0100 and re.match(r"^[A-Z]{6}\+", name):
                    raise ValueError("字体禁止子集嵌入，PDF 仅提供子集")
                if candidate["ambiguous"]:
                    raise ValueError("同一字符对应多个字形，无法安全回贴")
                glyph_order = font.getGlyphOrder()
                glyphs = candidate["glyphs"]
                if any(code < 0 or code > 0x10FFFF or gid <= 0 or gid >= len(glyph_order)
                       for code, gid in glyphs.items()):
                    raise ValueError("缺字或无效的 Unicode/字形映射")
                # PDF subsets often contain only a symbol cmap. Reconstruct the
                # Unicode cmap from MuPDF's observed character/glyph pairs.
                unicode_map = dict(font.getBestCmap() or {}) if "cmap" in font else {}
                subset = not unicode_map or bool(re.match(r"^[A-Z]{6}\+", name))
                if "cmap" not in font:
                    font["cmap"] = newTable("cmap")
                    font["cmap"].tableVersion, font["cmap"].tables = 0, []
                for table in list(font["cmap"].tables):
                    if table.isUnicode():
                        font["cmap"].tables.remove(table)
                for format_, encoding in ((4, 1), (12, 10)):
                    table = CmapSubtable.newSubtable(format_)
                    table.platformID, table.platEncID, table.language = 3, encoding, 0
                    mapping = {**unicode_map, **{code: glyph_order[gid] for code, gid in glyphs.items()}}
                    table.cmap = {code: glyph for code, glyph in mapping.items() if format_ == 12 or code < 0xFFFF}
                    font["cmap"].tables.append(table)
                # Windows LOGFONT family names have 31 usable characters.
                family = _name(font, 1, font_name(name))[:18]+" PDF "+hashlib.sha256(data).hexdigest()[:8]
                subfamily = _name(font, 2, "Regular")
                postscript = re.sub(r"[^A-Za-z0-9-]", "", family+"-"+subfamily)
                # PDF subsets can omit the unique font identifier (name ID 3).
                # Windows then rejects the embedded face and substitutes glyphs.
                for number, value in ((1, family), (3, postscript), (4, family+" "+subfamily),
                                      (6, postscript), (16, family)):
                    for record in list(font["name"].names):
                        if record.nameID == number:
                            font["name"].setName(value, number, record.platformID, record.platEncID, record.langID)
                    font["name"].setName(value, number, 3, 1, 0x409)
                output = io.BytesIO()
                font.save(output)
                style = ("bold" if os2.fsSelection & 0x20 else "")+("Italic" if os2.fsSelection & 1 else "")
                style = style[:1].lower()+style[1:] if style else "regular"
                self.records[xref] = {"family": family, "data": output.getvalue(), "style": style,
                                      "subset": subset, "codes": tuple(glyphs)}
                for n in candidate["pages"]:
                    for alias in candidate["aliases"]:
                        self.mapping[n, alias] = family
            except (ValueError, TTLibError, KeyError, UnicodeError) as error:
                for alias in candidate["aliases"]:
                    self.rejected[alias] = str(error)

    def apply(self, n, blocks, geometry=None):
        for block in blocks:
            for line in block.get("lines", []):
                for span in line["spans"]:
                    if span.get("office_geometry_font") or span.get("office_vertical_glyphs"):
                        continue
                    family = self.mapping.get((n, _bare(span["font"])))
                    if family:
                        span["office_font"] = family
                        if geometry is not None:
                            if line.get("wmode"):
                                from .pdf_vertical import prepare_vertical
                                record = next(record for record in self.records.values() if record["family"] == family)
                                prepare_vertical(span, record, geometry, self.vertical_fonts)
                            else:
                                self._geometry(line, span, family, geometry)

    def _geometry(self, line, span, family, target):
        kind, axes = span.get("text_deformation"), span.get("font_axes")
        if span.get("office_geometry_font") or axes is None or kind not in (
                "剪切文字", "镜像文字", "非等比缩放文字"):
            return
        if target == "word" and (kind != "剪切文字" or abs(line["dir"][1]) > .001
                                 or line["dir"][0] < .999):
            return
        height, shear = axes
        if not 1 <= abs(height) <= 4000:
            return
        matrix = (span["size"]**2/height**2, 0, -shear/abs(height),
                  1 if height > 0 else -1, 0, 0)
        key = family, tuple(round(value, 8) for value in matrix)
        if key in self.geometry_rejected:
            return
        try:
            from .pdf_font_geometry import geometry_source, geometry_font
            if family not in self.geometry_sources:
                record = next(record for record in self.records.values() if record["family"] == family)
                self.geometry_sources[family] = geometry_source(record)
            if key not in self.geometry_records:
                if len(self.geometry_records) >= 256:
                    raise ValueError("文字变形字体超过 256 份，保留其余对象外观")
                derived = "OB Geometry "+hashlib.sha256(repr(key).encode()).hexdigest()[:12]
                record = next(record for record in self.records.values() if record["family"] == family)
                data = geometry_font(self.geometry_sources[family], matrix, derived)
                if sum(len(item["data"]) for item in self.geometry_records.values())+len(data) > 32*1024*1024:
                    raise ValueError("文字变形字体超过 32 MiB，保留其余对象外观")
                self.geometry_records[key] = dict(record, family=derived, data=data, subset=True)
            span["office_font"] = self.geometry_records[key]["family"]
            span["font_height"] = span["size"] = abs(height)
            span.pop("text_scale", None)
            span.pop("text_deformation", None)
            span["office_geometry_font"] = True
        except (ValueError, TTLibError, KeyError, UnicodeError, OverflowError, struct.error) as error:
            self.geometry_rejected[key] = str(error)

    def report(self):
        parts = ["已嵌入 {} 份源 PDF 字体。".format(len(self.records))] if self.records else []
        if self.rejected:
            parts.append("{} 种字体需替代（{}），请校对。".format(len(self.rejected), "；".join(sorted(set(self.rejected.values())))))
        if self.geometry_records:
            parts.append("已嵌入 {} 份文字变形字体，按源 PDF 字符位置保留可编辑内容。".format(len(self.geometry_records)))
        if self.geometry_rejected:
            parts.append("部分文字变形保留原外观（{}）。".format("；".join(sorted(set(self.geometry_rejected.values())))))
        return "".join(parts)

    def word(self, document):
        from docx.opc.constants import RELATIONSHIP_TYPE as RT
        from docx.opc.packuri import PackURI
        from docx.opc.part import Part
        from docx.oxml.ns import qn
        table_part = document.part.part_related_by(RT.FONT_TABLE)
        root = etree.fromstring(table_part.blob)
        for index, record in enumerate((*self.records.values(), *self.geometry_records.values())):
            identifier = uuid.uuid4()
            key = identifier.bytes[::-1]
            data = bytearray(record["data"])
            for i in range(32):
                data[i] ^= key[i % 16]
            part = Part(PackURI("/word/fonts/pdf{}.odttf".format(index)),
                        "application/vnd.openxmlformats-officedocument.obfuscatedFont",
                        bytes(data), document.part.package)
            relation = table_part.relate_to(part, REL_FONT)
            font = etree.SubElement(root, qn("w:font"))
            font.set(qn("w:name"), record["family"])
            tag = {"regular": "Regular", "bold": "Bold", "italic": "Italic", "boldItalic": "BoldItalic"}[record["style"]]
            embed = etree.SubElement(font, qn("w:embed"+tag))
            embed.set(qn("r:id"), relation)
            embed.set(qn("w:fontKey"), "{"+str(identifier).upper()+"}")
            embed.set(qn("w:subsetted"), "true" if record["subset"] else "false")
        table_part._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)

    def powerpoint(self, presentation):
        from pptx.opc.package import Part
        from pptx.opc.packuri import PackURI
        from pptx.oxml.xmlchemy import OxmlElement
        from pptx.oxml.ns import qn
        if not self.records:
            return
        root = OxmlElement("p:embeddedFontLst")
        for index, record in enumerate((*self.records.values(), *self.geometry_records.values())):
            part = Part(PackURI("/ppt/fonts/pdf{}.fntdata".format(index)), "application/x-fontdata",
                        presentation.part.package, _eot(record["data"]))
            entry = OxmlElement("p:embeddedFont")
            font = OxmlElement("p:font")
            font.set("typeface", record["family"])
            entry.append(font)
            style = OxmlElement("p:"+record["style"])
            style.set(qn("r:id"), presentation.part.relate_to(part, REL_FONT))
            entry.append(style)
            root.append(entry)
        presentation.part._element.insert_element_before(root, "p:custShowLst", "p:photoAlbum",
                                                        "p:custDataLst", "p:kinsoku", "p:defaultTextStyle", "p:extLst")
        presentation.part._element.set("embedTrueTypeFonts", "1")
        presentation.part._element.set("saveSubsetFonts", "1" if any(r["subset"] for r in self.records.values()) else "0")
