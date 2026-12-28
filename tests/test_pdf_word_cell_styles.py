"""Synthetic flow-layout tables. No Office files or installed fonts required."""
from pathlib import Path
import tempfile
import unittest

import fitz
from docx import Document
from docx.oxml.ns import qn

from officertools.engine.common import Job
from officertools.engine.dispatch import run


CASES = ("header", "merged", "boxes", "rich", "chinese", "blank")
UNSAFE = ("partial", "late", "hidden", "transparent", "duplicate", "stroke", "split", "clip",
          "font", "indirect")
NARROW = (8, 9, 10, 32, 35, 36)
XS = (24, 154, 274, 424)
YS = (24, 66, 118, 170)
DARK = 0x234567
LIGHT = 0xFADCAF
BODY = 0x102040
EDIT = 0xA1E2B2


def rgb(value):
    return tuple(((value >> shift) & 255)/255 for shift in (16, 8, 0))


def grid(kind, edited=False):
    merged = kind in ("merged", "split")
    values = (("Item", "Qty", "Unit"), ("00123", "=1+1", "EUR"), ("June", "125", "USD"))
    for r in range(3):
        for c in range(3):
            if merged and (r, c) in ((0, 1), (2, 0)):
                continue
            r1 = r+1+int(merged and (r, c) == (1, 0))
            c1 = c+1+int(merged and (r, c) == (0, 0))
            text = values[r][c]
            fill = DARK if r == 0 else LIGHT if (r, c) in ((1, 0), (1, 1)) else None
            if (r, c) == (1, 1) and edited:
                fill, text = EDIT, "9001"
            if (r, c) == (1, 2):
                if kind == "rich":
                    text = "EURnet\nTotal"
                if kind == "chinese":
                    text = "单价"
            if kind == "blank" and (r, c) == (1, 0):
                text = ""
            yield r, c, (XS[c], YS[r], XS[c1], YS[r1]), text, fill


def draw(page, kind, edited=False):
    cells = list(grid(kind, edited))
    first = (24, 24, 424, 66)
    if kind == "hidden":
        page.insert_text((35, 46), "Item", fontname="hebo", fontsize=12)
    if kind == "boxes":
        for _, _, box, _, fill in cells:
            page.draw_rect(box, color=rgb(BODY), fill=rgb(fill) if fill else None)
    else:
        if kind == "clip":
            page.draw_rect(first, fill=rgb(DARK), color=None)
            xref = page.get_contents()[-1]
            stream = page.parent.xref_stream(xref)
            page.parent.update_stream(xref, b"q 24 640 50 60 re W n\n"+stream+b"\nQ")
        else:
            if kind == "duplicate":
                page.draw_rect(first, fill=rgb(LIGHT), color=None)
            page.draw_rect((24, 24, 154, 66) if kind == "split" else
                           (24, 24, 423.9, 66) if kind == "partial" else first,
                           fill=rgb(DARK), color=None, fill_opacity=.5 if kind == "transparent" else 1)
        for r, _, box, _, fill in cells:
            if r and fill:
                page.draw_rect(box, fill=rgb(fill), color=None)
        merged = kind in ("merged", "split")
        for i, y in enumerate(YS):
            page.draw_line((XS[int(merged and i == 2)], y), (XS[-1], y), color=rgb(BODY))
        for i, x in enumerate(XS):
            page.draw_line((x, YS[int(merged and i == 1)]), (x, YS[-1]), color=rgb(BODY),
                           width=2 if kind == "stroke" and i == 1 else 1)
        if kind == "late":
            page.draw_rect(first, color=None, fill=rgb(LIGHT))
    for r, c, box, text, _ in cells:
        if not text or kind == "hidden" and (r, c) == (0, 0):
            continue
        x, y = box[0]+11, box[1]+22
        if text == "EURnet\nTotal":
            page.insert_text((x, y), "EUR", fontname="heit", color=rgb(BODY), fontsize=12)
            x2 = x+fitz.get_text_length("EUR", fontname="heit", fontsize=12)
            page.insert_text((x2, y), "net", color=rgb(0xA80029), fontsize=12)
            page.insert_text((x, y+18), "Total", fontname="hebo", color=rgb(BODY), fontsize=10)
        else:
            page.insert_text((x, y), text, fontname="china-s" if text == "单价" else "hebo" if not r else "helv",
                             color=rgb(BODY if r else 0xFFFFFF), fontsize=12)
    if kind == "font":
        page.parent.xref_set_key(page.get_fonts()[0][0], "BaseFont", "/Bad#01Font")
    if kind == "indirect":
        xref = page.get_contents()[-1]
        stream = page.parent.xref_stream(xref)
        page.parent.update_stream(xref, stream+b"\n/Span <</MCID 1 0 R>> BDC EMC\n")


def narrow_table(page, width):
    xs = (24, 144, 144+width, 244+width)
    page.draw_rect((24, 24, xs[-1], 54), color=None, fill=rgb(LIGHT))
    for y in (24, 54, 84, 114):
        page.draw_line((24, y), (xs[-1], y))
    for x in xs:
        page.draw_line((x, 24), (x, 114))
    for r in range(3):
        for c, label in enumerate((f"Sale{r}", "X" if width < 32 else "RULE", "EUR")):
            page.insert_text((xs[c]+(1 if c == 1 else 12), 41+30*r), label, fontsize=10)


def fixture(path, cases=CASES, edited=False):
    with fitz.open() as doc:
        for kind in cases:
            if kind in NARROW:
                narrow_table(doc.new_page(width=400, height=320), kind)
            else:
                draw(doc.new_page(width=480, height=720), kind, edited)
        doc.save(path, no_new_id=True)


class WordCellStylesTests(unittest.TestCase):
    def export(self, cases):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        src = root/"tables.pdf"
        fixture(src, cases)
        before = src.read_bytes()
        result = run(Job("pdf-to-word", {"file": str(src)}, root/"out"))
        self.assertEqual(before, src.read_bytes())
        return Document(result.files[0]), result.message

    def test_native_widths_merges_and_exact_run_text(self):
        doc, message = self.export(CASES)
        self.assertIn(f"已保留 {len(CASES)} 个可编辑表格", message)
        self.assertEqual(len(doc.tables), len(CASES))
        for kind, table in zip(CASES, doc.tables):
            self.assertFalse(table.autofit)
            borders = table._tbl.tblPr.find(qn("w:tblBorders"))
            self.assertEqual(len(borders), 6)
            for edge in borders:
                self.assertEqual(edge.get(qn("w:color")), "102040")
                self.assertEqual(edge.get(qn("w:sz")), "8")
            for r, c, box, value, fill in grid(kind):
                cell = table.cell(r, c)
                self.assertEqual(cell.text, value, (kind, r, c))
                self.assertEqual(cell.width.pt, box[2]-box[0])
                shade = cell._tc.tcPr.find(qn("w:shd"))
                self.assertEqual(shade.get(qn("w:fill")) if shade is not None else None,
                                 f"{fill:06X}" if fill else None)
                if not r:
                    run = cell.paragraphs[0].runs[0]
                    self.assertTrue(run.bold)
                    self.assertEqual(str(run.font.color.rgb), "FFFFFF")
                    self.assertEqual(run.font.size.pt, 12)
        merged = doc.tables[CASES.index("merged")]
        self.assertIs(merged.cell(0, 0)._tc, merged.cell(0, 1)._tc)
        self.assertIs(merged.cell(1, 0)._tc, merged.cell(2, 0)._tc)
        runs = doc.tables[CASES.index("rich")].cell(1, 2).paragraphs[0].runs
        self.assertEqual([r.text for r in runs], ["EUR", "net", "\n", "Total"])
        self.assertTrue(runs[0].italic)
        self.assertEqual(str(runs[1].font.color.rgb), "A80029")
        self.assertTrue(runs[-1].bold)
        self.assertEqual(runs[-1].font.size.pt, 10)

    def test_repeating_table_labels_never_become_page_headers(self):
        doc, _ = self.export(("header", "header"))
        self.assertEqual(len(doc.tables), 2)
        for section in doc.sections:
            self.assertFalse(any(p.text for p in section.header.paragraphs))

    def test_narrow_column_keeps_full_width_for_text(self):
        doc, message = self.export(NARROW)
        self.assertIn(f"已保留 {len(NARROW)} 个可编辑表格", message)
        self.assertEqual(len(doc.tables), len(NARROW))
        for width, table in zip(NARROW, doc.tables):
            margins = table._tbl.tblPr.find(qn("w:tblCellMar"))
            self.assertEqual([m.get(qn("w:w")) for m in margins], ["0"] * 4)
            for row in table.rows:
                cell = row.cells[1]
                self.assertEqual(cell.width.pt, width)
                self.assertEqual(cell.text, "X" if width < 32 else "RULE")

    def test_ambiguous_grid_preserves_existing_plain_table(self):
        doc, message = self.export(UNSAFE)
        self.assertNotIn("个可编辑表格的底色", message)
        self.assertEqual(len(doc.tables), len(UNSAFE))
        for table in doc.tables:
            self.assertNotIn("w:shd", table._tbl.xml)
            self.assertNotIn("w:tblBorders", table._tbl.xml)
            self.assertEqual(table.cell(1, 1).text, "=1+1")
