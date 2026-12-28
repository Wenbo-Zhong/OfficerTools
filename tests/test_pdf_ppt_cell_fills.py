"""Synthetic PDFs for native cell colors, rich text and conservative refusal."""
from pathlib import Path
import tempfile
import unittest

import fitz
from pptx import Presentation

from officertools.engine.common import Job
from officertools.engine.dispatch import run


CASES = ("header", "individual", "merged", "boxes", "merged-boxes", "runs", "lines")
UNSAFE = ("partial", "hole", "triangle", "transparent", "duplicate", "bisect-merge",
          "late", "over-text", "wrong-pen", "missing-edge", "band-stroke",
          "gap", "misaligned", "descending", "mixed-size")
XS = [24, 144, 264, 384]
YS = [42, 88, 134, 180]
INK = 0x234567
HEAD = 0xBDDDF8
BODY = 0xFAE0B5
EDIT = 0xA5E2C5


def rgb(color):
    return tuple(((color >> shift) & 0xFF) / 255 for shift in (16, 8, 0))


def grid(kind):
    merged = kind in ("merged", "merged-boxes", "bisect-merge")
    for row in range(3):
        for col in range(3):
            if merged and (row, col) in ((0, 1), (2, 0)):
                continue
            end_col = col+1 + int(merged and (row, col) == (0, 0))
            end_row = row+1 + int(merged and (row, col) == (1, 0))
            yield row, col, (XS[col], YS[row], XS[end_col], YS[end_row])


def colors(kind):
    if kind == "individual":
        return {(0, 0): 0, (0, 1): 0xFFFFFF, (1, 1): BODY, (2, 1): HEAD}
    if kind in ("boxes", "merged-boxes"):
        return {(r, c): HEAD if r == 0 else BODY if (r+c) % 2 == 0 else 0xDFEBDD
                for r, c, _ in grid(kind)}
    if kind == "merged":
        return {(0, 0): HEAD, (1, 0): HEAD, (1, 1): BODY}
    return {(0, 0): HEAD, (0, 1): HEAD, (0, 2): HEAD, (1, 1): BODY}


def draw(page, kind, edited):
    page.insert_text((24, 25), "Price list", fontsize=14)
    fills = colors(kind)
    if edited:
        fills[1, 1] = EDIT
    first = (24, 42, 144, 88)
    boxes = kind in ("boxes", "merged-boxes", "wrong-pen")
    if kind in ("header", "runs", "lines"):
        page.draw_rect((24, 42, 384, 88), color=None, fill=rgb(HEAD))
        page.draw_rect((144, 88, 264, 134), color=None, fill=rgb(fills[1, 1]))
    elif kind == "partial":
        page.draw_rect((24.1, 42, 144, 88), color=None, fill=rgb(HEAD))
    elif kind == "triangle":
        page.draw_polyline([(24, 42), (144, 42), (144, 88)], color=None, fill=rgb(HEAD))
    elif kind == "hole":
        shape = page.new_shape()
        shape.draw_rect(first)
        shape.draw_rect((35, 46, 84, 67))
        shape.finish(color=None, fill=rgb(HEAD), even_odd=True)
        shape.commit()
    elif kind == "transparent":
        page.draw_rect(first, color=None, fill=rgb(HEAD), fill_opacity=.6)
    elif kind in ("duplicate", "bisect-merge"):
        page.draw_rect(first, color=None, fill=rgb(HEAD))
        if kind == "duplicate":
            page.draw_rect(first, color=None, fill=rgb(BODY))
    elif kind == "band-stroke":
        page.draw_rect((24, 42, 384, 88), color=rgb(INK), fill=rgb(HEAD))
    elif kind in ("individual", "merged"):
        for r, c, box in grid(kind):
            if (r, c) in fills:
                page.draw_rect(box, color=None, fill=rgb(fills[r, c]))
    if boxes:
        for r, c, box in grid(kind):
            pen = 0 if kind == "wrong-pen" and (r, c) == (0, 0) else INK
            page.draw_rect(box, color=rgb(pen), fill=rgb(fills.get((r, c), HEAD)))
    else:
        merged = kind in ("merged", "bisect-merge")
        for i, y in enumerate(YS):
            if i != 1 or kind != "missing-edge":
                page.draw_line((XS[int(merged and i == 2)], y), (XS[-1], y), color=rgb(INK))
        for i, x in enumerate(XS):
            page.draw_line((x, YS[int(merged and i == 1)]), (x, YS[-1]), color=rgb(INK))
    if kind in ("late", "missing-edge"):
        page.draw_rect(first, color=None, fill=rgb(HEAD))
    for r, c, box in grid(kind):
        if kind == "individual" and (r, c) == (2, 1):
            continue
        text = (("Name", "Qty", "Unit"), ("00123", "=1+1", "EUR"), ("June", "125", "USD"))[r][c]
        if edited and (r, c) == (1, 1):
            text = "9001"
        x, y = box[0]+8, box[1]+19
        if kind == "descending" and (r, c) == (0, 0):
            page.insert_text((x, y+18), "Extra", fontsize=12)
        page.insert_text((x, y), text, fontsize=12,
                         color=rgb(0xFFFFFF if fills.get((r, c)) == 0 else 0x101820))
        if (r, c) != (0, 0):
            continue
        if kind in ("runs", "gap"):
            start = x + fitz.get_text_length(text, fontsize=12) + int(kind == "gap")
            page.insert_text((start, y), "ID", fontsize=12, color=rgb(0x9B1F33))
        if kind in ("lines", "misaligned", "mixed-size"):
            page.insert_text((x+int(kind == "misaligned"), y+18), "Extra",
                             fontsize=10 if kind == "mixed-size" else 12)
    if kind == "over-text":
        page.draw_rect(first, color=rgb(INK), fill=rgb(HEAD))
    page.draw_line((20, 390), (400, 390), color=(0, .5, 0))


def fixture(path, cases=CASES, edited=False):
    with fitz.open() as doc:
        for kind in cases:
            draw(doc.new_page(width=420, height=420), kind, edited)
        # Do not let a random trailer ID change this public fixture's digest.
        doc.save(path, no_new_id=True)


class NativeCellFillTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.pdf = self.root/"tables.pdf"

    def export(self, tables=True):
        job = Job("pdf-to-ppt", {"file": str(self.pdf), "ppt-mode": "editable",
                                 "ppt-tables": str(int(tables))}, self.root)
        result = run(job)
        return Presentation(result.files[0]), result.message

    def test_complete_backgrounds_follow_merged_anchors_and_keep_empty_cells(self):
        fixture(self.pdf)
        old, _ = self.export(False)
        self.assertFalse(any(shape.has_table for slide in old.slides for shape in slide.shapes))
        deck, message = self.export()
        self.assertIn("已转换 7 个可编辑表格", message)
        self.assertEqual(len(deck.slides), len(CASES))
        for slide, kind in zip(deck.slides, CASES):
            with self.subTest(kind=kind):
                table, = [s.table for s in slide.shapes if s.has_table]
                self.assertEqual(len(slide.shapes), 3)
                self.assertEqual([s.text for s in slide.shapes if s.has_text_frame and s.text], ["Price list"])
                self.assertEqual(table.cell(1, 1).text, "=1+1")
                self.assertEqual(table.cell(1, 0).text, "00123")
                merged = kind in ("merged", "merged-boxes")
                self.assertEqual(table.cell(0, 0).span_width, 2 if merged else 1)
                self.assertEqual(table.cell(1, 0).span_height, 2 if merged else 1)
                if kind == "individual":
                    self.assertEqual(table.cell(2, 1).text, "")
                for r, c, _ in grid(kind):
                    cell = table.cell(r, c)
                    color = colors(kind).get((r, c))
                    if color is not None:
                        self.assertEqual(str(cell.fill.fore_color.rgb), f"{color:06X}")
                    else:
                        self.assertIsNotNone(cell._tc.tcPr.find("{*}noFill"))
                    for side in ("L", "R", "T", "B"):
                        edge = cell._tc.tcPr.find("{*}ln" + side)
                        self.assertEqual(edge.get("w"), "12700")
                        self.assertEqual(edge.find(".//{*}srgbClr").get("val"), f"{INK:06X}")

    def test_contiguous_color_runs_and_aligned_paragraphs_preserve_exact_text(self):
        fixture(self.pdf, ("runs", "lines"))
        deck, _ = self.export()
        frames = [next(s.table for s in slide.shapes if s.has_table).cell(0, 0).text_frame
                  for slide in deck.slides]
        runs = frames[0].paragraphs[0].runs
        self.assertEqual([(r.text, str(r.font.color.rgb)) for r in runs], [("Name", "101820"), ("ID", "9B1F33")])
        lines = frames[1].paragraphs
        self.assertEqual([p.text for p in lines], ["Name", "Extra"])
        self.assertIsNone(lines[0].line_spacing)
        self.assertEqual(lines[1].line_spacing.pt, 18)

    def test_incomplete_or_obscured_fills_and_ambiguous_text_leave_drawing_tree_untouched(self):
        fixture(self.pdf, UNSAFE)
        old, _ = self.export(False)
        new, message = self.export()
        self.assertIn("已转换 0 个可编辑表格", message)
        self.assertEqual(len(new.slides), len(UNSAFE))
        for kind, default, checked in zip(UNSAFE, old.slides, new.slides):
            self.assertEqual(default.shapes._spTree.xml, checked.shapes._spTree.xml, kind)

    def test_shared_fill_check_requires_exact_complete_coverage(self):
        from officertools.engine.pdf_cell_fill import solid_cell_fill

        cells = [(0, 0, 1, 2, ""), (0, 2, 1, 3, "")]
        path = dict(type="f", fill=(0.,), fill_opacity=1, items=[("re", fitz.Rect(24, 42, 384, 88), 1)])

        def detect(**kwargs):
            return solid_cell_fill({**path, **kwargs}, XS, YS, cells)

        self.assertEqual(detect(), ((0, 1), 0))
        self.assertEqual(detect(fill=(1., 1., 1.)), ((0, 1), 0xFFFFFF))
        self.assertIsNone(detect(type="fs"))
        self.assertEqual(detect(type="fs", items=[("re", fitz.Rect(24, 42, 264, 88), 1)]), ((0,), 0))
        self.assertIsNone(detect(items=[("re", fitz.Rect(24, 42, 144, 88), 1)]))
        self.assertIsNone(detect(items=[("re", fitz.Rect(24.021, 42, 384, 88), 1)]))
        self.assertIsNone(detect(gradient={}))
        self.assertIsNone(detect(commands=[]))
        self.assertIsNone(detect(fill_opacity=.99))
        self.assertIsNone(solid_cell_fill(path, XS, YS, cells[:1]))
        self.assertIsNone(solid_cell_fill(path, XS, YS, cells + cells[:1]))
