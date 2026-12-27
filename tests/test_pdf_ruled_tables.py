"""Exercise native PowerPoint tables and retain unsupported drawing objects."""
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import fitz
from pptx import Presentation

from officertools.engine.common import Job
from officertools.engine.dispatch import run


CASES = ("grid", "merged", "rectangles", "blank", "compound", "two", "chinese")
UNSAFE = ("dashed", "interrupted", "mixed-width", "translucent", "diagonal", "extra",
          "rotated", "two-lines", "fill", "crossing", "missing", "decorative",
          "protruding", "stroke-color", "picture", "glyph-spacing", "wide-stroke")


def draw(page, kind, dy=0, edited=False):
    xs = [24, 144, 264, 384]
    ys = [dy+y for y in (42, 88, 134, 180)]
    pen = (0, 0, 0) if kind != "compound" else (35/255, 69/255, 103/255)
    merged = kind == "merged"
    lines = [((xs[1] if merged and j == 2 else xs[0], y), (xs[-1], y)) for j, y in enumerate(ys)]
    lines.extend(((x, ys[1] if merged and i == 1 else ys[0]), (x, ys[-1])) for i, x in enumerate(xs))
    if kind == "rectangles":
        for a, b in zip(xs, xs[1:]):
            for c, d in zip(ys, ys[1:]):
                page.draw_rect((a, c, b, d), color=pen)
    elif kind == "compound":
        shape = page.new_shape()
        for a, b in lines:
            shape.draw_line(a, b)
        shape.finish(color=pen, closePath=False)
        shape.commit()
    else:
        for i, (a, b) in enumerate(lines):
            if i == 1 and kind == "missing":
                continue
            if i == 1 and kind == "protruding":
                b = (400, b[1])
            if i == 1 and kind == "interrupted":
                b = (b[0]-1, b[1])
            page.draw_line(a, b, color=(1, 0, 0) if i == 1 and kind == "stroke-color" else pen,
                           width=2 if kind == "mixed-width" and i == 0 else 1,
                           dashes="[3 2] 0" if kind == "dashed" else None,
                           stroke_opacity=.5 if kind == "translucent" else 1)
    if kind == "diagonal":
        page.draw_line((24, 42), (144, 88))
    if kind == "extra":
        page.draw_line((42, 75), (82, 75))
    if kind == "wide-stroke":
        # Centreline outside, ink inside, before the text but after the grid.
        page.draw_line((10, 32), (10, 182), color=(1, 0, 0), width=120)
    if kind == "fill":
        page.draw_rect((30, 45, 140, 82), fill=(1, 1, 0), color=None)
    if kind == "picture":
        pix = fitz.Pixmap(fitz.csRGB, (0, 0, 10, 10), False)
        pix.clear_with(147)
        page.insert_image((80, 58, 115, 83), pixmap=pix)
    if kind == "two-lines":
        page.insert_text((32, 80), "second", fontsize=9)
    if kind == "crossing":
        page.insert_text((120, 78), "outside the cell", fontsize=11)
    if kind == "decorative":
        return
    if kind == "chinese":
        from fontTools.subset import Subsetter
        from fontTools.ttLib import TTFont

        font = TTFont(io.BytesIO(fitz.Font("cjk").buffer), recalcTimestamp=False)
        subset = Subsetter()
        subset.populate(text="项目数量单价")
        subset.subset(font)
        output = io.BytesIO()
        font.save(output)
        page.insert_font(fontname="Original", fontbuffer=output.getvalue())
    for r, row in enumerate((("Name", "Qty", "Unit"), ("00123", "=1+1", "EUR"), ("June", "125", "USD"))):
        for c, label in enumerate(row):
            if (merged and (r, c) in ((0, 1), (2, 0))) or (kind == "blank" and (r, c) == (2, 1)):
                continue
            if edited and (r, c) == (1, 1):
                label = "9001"
            chinese = kind == "chinese" and r == 0
            if chinese:
                label = ("项目", "数量", "单价")[c]
            page.insert_text((xs[c]+8, ys[r]+21), label, fontsize=12,
                             fontname="Original" if chinese else "helv",
                             rotate=90 if kind == "rotated" and (r, c) == (2, 2) else 0,
                             color=(0, 0, .8) if r == 0 else (0, 0, 0))
            if kind == "glyph-spacing" and (r, c) == (0, 0):
                stream = page.get_contents()[-1]
                page.parent.update_stream(stream, page.parent.xref_stream(stream).replace(b"BT", b"BT 2 Tc"))


def fixture(path, cases=CASES, edited=False):
    with fitz.open() as doc:
        for kind in cases:
            page = doc.new_page(width=420, height=420)
            page.insert_text((24, 25), "Price list", fontsize=14)
            draw(page, kind, edited=edited)
            if kind == "two":
                draw(page, "merged", dy=182, edited=edited)
            page.draw_line((20, 390), (400, 390), color=(0, .5, 0))
        doc.save(path, no_new_id=True)


class RuledTablesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.pdf = self.root/"tables.pdf"

    def export(self, mode="editable", **opts):
        job = Job("pdf-to-ppt", {"file": str(self.pdf), "ppt-mode": mode, **opts}, self.root)
        result = run(job)
        return Presentation(result.files[0]), result.message

    def test_native_grid_has_cell_text_merges_and_no_duplicate_objects(self):
        fixture(self.pdf)
        deck, message = self.export(**{"ppt-tables": "1"})
        self.assertIn("已转换 8 个可编辑表格", message)
        self.assertEqual(len(deck.slides), len(CASES))
        for kind, slide in zip(CASES, deck.slides):
            with self.subTest(kind=kind):
                tables = [s.table for s in slide.shapes if s.has_table]
                self.assertEqual(len(tables), 2 if kind == "two" else 1)
                self.assertEqual(len(slide.shapes), len(tables)+2)
                self.assertEqual([s.text for s in slide.shapes if s.has_text_frame and s.text], ["Price list"])
                for i, table in enumerate(tables):
                    self.assertEqual((len(table.rows), len(table.columns)), (3, 3))
                    self.assertEqual(table.cell(1, 0).text, "00123")
                    self.assertEqual(table.cell(1, 1).text, "=1+1")
                    self.assertEqual(table.cell(0, 0).text, "项目" if kind == "chinese" else "Name")
                    self.assertEqual(table.cell(2, 1).text, "" if kind == "blank" else "125")
                    merged = kind == "merged" or i == 1
                    self.assertEqual(table.cell(0, 0).span_width, 2 if merged else 1)
                    self.assertEqual(table.cell(1, 0).span_height, 2 if merged else 1)
                    self.assertEqual(table.cell(2, 0).is_spanned, merged)

    def test_ambiguous_ink_keeps_identical_objects(self):
        fixture(self.pdf, UNSAFE)
        original, _ = self.export()
        requested, message = self.export(**{"ppt-tables": "1"})
        self.assertIn("已转换 0 个可编辑表格", message)
        self.assertEqual(len(requested.slides), len(UNSAFE))
        for kind, old, new in zip(UNSAFE, original.slides, requested.slides):
            self.assertEqual(old.shapes._spTree.xml, new.shapes._spTree.xml, kind)

    def test_default_visual_and_failed_replacements_keep_originals(self):
        fixture(self.pdf, ["merged"])
        original, message = self.export()
        self.assertNotIn("个可编辑表格", message)
        self.assertFalse(any(s.has_table for s in original.slides[0].shapes))
        with patch("officertools.engine.pdf_ppt_table.add_ppt_table", return_value=None):
            declined, _ = self.export(**{"ppt-tables": "1"})
        self.assertEqual(original.slides[0].shapes._spTree.xml, declined.slides[0].shapes._spTree.xml)
        visual, _ = self.export("visual", **{"ppt-tables": "1"})
        self.assertEqual(len(visual.slides[0].shapes), 1)
        self.assertFalse(visual.slides[0].shapes[0].has_table)

    def test_table_option_is_independent_and_requires_editable_mode(self):
        from tkinter import ttk
        from test_original_alignment_ui import OriginalAlignmentUiTests
        from test_pdf_edit_ui import widgets

        ui = OriginalAlignmentUiTests()
        ui.setUp()
        self.addCleanup(ui.tearDown)
        fixture(self.pdf, ["merged", "wide-stroke"])
        host = ui.tool("pdf-to-ppt")
        checkbox, = (c for c in widgets(host.win) if isinstance(c, ttk.Checkbutton)
                     and str(c.cget("variable")) == str(host.vars["ppt-tables"]))
        self.assertTrue(checkbox.instate(["disabled"]))
        self.assertEqual(host.vars["ppt-tables"].get(), "0")
        host.vars["ppt-mode"].set("editable")
        self.assertFalse(checkbox.instate(["disabled"]))
        checkbox.invoke()
        self.assertEqual(host.vars["extended-edit"].get(), "0")
        self.assertEqual(host.vars["ppt-tables"].get(), "1")
        host.vars["file"].set(str(self.pdf))
        ui.execute(host)
        self.assertIn("已转换 1 个可编辑表格", host.log.get("1.0", "end"))
        saved = Presentation(host.outdir() / "tables.pptx")
        self.assertEqual([sum(s.has_table for s in slide.shapes) for slide in saved.slides], [1, 0])
        host.win.destroy()
