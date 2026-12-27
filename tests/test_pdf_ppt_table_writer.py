"""Native PPT table serialization and all-or-nothing insertion."""
from io import BytesIO
import unittest
from unittest.mock import patch

from pptx import Presentation
from pptx.enum.text import MSO_ANCHOR
from pptx.util import Pt

from officertools.engine.pdf_ppt_table import add_ppt_table


def label(text, x, y, **kwargs):
    return dict(text=text, origin=(x, y), size=12, font="Helvetica", flags=0, color=0, **kwargs)


def anchors():
    return [
        (0, 0, 1, 2, {**label("标题", 28, 49), "flags": 18, "office_font": "Example CJK",
                      "color": 0x153CDE}),
        (0, 2, 1, 3, label("Code", 218, 49)),
        (1, 0, 3, 2, label("A & B", 30, 89)),
        (1, 2, 2, 3, None),
        (2, 2, 3, 3, label("00123", 220, 132)),
        (3, 0, 4, 1, label("=1+1", 28, 177)),
        (3, 1, 4, 2, None),
        (3, 2, 4, 3, label("€", 218, 177)),
    ]


class PowerPointTableWriterTests(unittest.TestCase):
    def setUp(self):
        self.deck = Presentation()
        self.slide = self.deck.slides.add_slide(self.deck.slide_layouts[6])
        self.options = dict(xs=(20, 100, 210, 315), ys=(30, 70, 112, 158, 207),
                            cells=anchors(), color=0x234567, width=1.5, scale=.75, ox=7, oy=4)

    def write(self, **changes):
        return add_ppt_table(self.slide, **{**self.options, **changes})

    def test_single_native_shape_roundtrips_geometry_merges_styles_and_literal_text(self):
        frame = self.write()
        self.assertTrue(frame.has_table)
        buf = BytesIO()
        self.deck.save(buf)
        reopened = Presentation(buf).slides[0]
        self.assertEqual(len(reopened.shapes), 1)
        frame = reopened.shapes[0]
        self.assertEqual((frame.left, frame.top, frame.width, frame.height),
                         tuple(map(Pt, (22, 26.5, 221.25, 132.75))))
        table = frame.table
        self.assertEqual([row.height for row in table.rows], list(map(Pt, (30, 31.5, 34.5, 36.75))))
        self.assertEqual([col.width for col in table.columns], list(map(Pt, (60, 82.5, 78.75))))
        self.assertEqual(table.cell(0, 0).span_width, 2)
        self.assertEqual((table.cell(1, 0).span_height, table.cell(1, 0).span_width), (2, 2))
        self.assertTrue(table.cell(2, 1).is_spanned)
        self.assertEqual([c.text for c in table.iter_cells() if c.text],
                         ["标题", "Code", "A & B", "00123", "=1+1", "€"])
        title = table.cell(0, 0)
        self.assertEqual(title.vertical_anchor, MSO_ANCHOR.TOP)
        self.assertEqual((title.margin_left, title.margin_top), (Pt(6), Pt(5.25)))
        self.assertFalse(title.text_frame.word_wrap)
        run = title.text_frame.paragraphs[0].runs[0]
        self.assertEqual((run.font.name, run.font.size), ("Example CJK", Pt(9)))
        self.assertTrue(run.font.bold and run.font.italic)
        self.assertEqual(str(run.font.color.rgb), "153CDE")
        self.assertEqual([run._r.rPr.find("{*}"+k).get("typeface") for k in ("latin", "ea", "cs")],
                         ["Example CJK"]*3)
        self.assertEqual(table.cell(0, 2).text_frame.paragraphs[0].runs[0].font.name, "Arial")
        self.assertFalse(table.first_row or table.horz_banding)
        for c in table.iter_cells():
            self.assertIsNotNone(c._tc.tcPr.find("{*}noFill"))
            for side in ("L", "R", "T", "B"):
                edge = c._tc.tcPr.find("{*}ln" + side)
                self.assertEqual(edge.get("w"), "14288")  # 1.125 pt = 14287.5 EMU
                self.assertEqual(edge.find("{*}solidFill/{*}srgbClr").get("val"), "234567")

    def test_round_edges_before_sizing_and_keep_black_lines(self):
        frame = self.write(color=0, scale=.423456, width=.75)
        self.assertEqual(frame.left + frame.width, round((7 + 315*.423456) * Pt(1)))
        self.assertEqual(frame.top + frame.height, round((4 + 207*.423456) * Pt(1)))
        border = frame.table.cell(1, 2)._tc.tcPr.find("{*}lnL")
        self.assertEqual(border.find(".//{*}srgbClr").get("val"), "000000")
        self.assertEqual(border.get("w"), str(round(.75 * .423456 * Pt(1))))

    def test_invalid_grids_and_unrepresentable_text_leave_prior_shapes_unchanged(self):
        self.slide.shapes.add_textbox(0, 0, Pt(60), Pt(40)).text = "Keep"
        original = self.slide.shapes._spTree.xml
        cells = anchors()
        ambiguous = cells[:2] + [(1, 0, 3, 3, None)] + cells[5:]
        for options in (dict(cells=cells[:-1]), dict(cells=cells+[cells[0]]), dict(cells=ambiguous),
                        dict(xs=(0, 9, 9, 100)), dict(width=0), dict(color=-1), dict(scale=float("nan"))):
            with self.subTest(options=options):
                self.assertIsNone(self.write(**options))
                self.assertEqual(self.slide.shapes._spTree.xml, original)
        for change in (dict(text="A\nB"), dict(text="A\tB"), dict(alpha=128), dict(appearance_preserved=True),
                       dict(origin=(220, 165)), dict(origin=(220, 206)), dict(text="invalid\x00value")):
            last = (*cells[-1][:4], {**cells[-1][4], **change})
            with self.subTest(change=change):
                self.assertIsNone(self.write(cells=cells[:-1]+[last]))
                self.assertEqual(self.slide.shapes._spTree.xml, original)
        with patch("officertools.engine.pdf_ppt_table._format_cell", side_effect=RuntimeError("write failure")):
            self.assertIsNone(self.write())
        self.assertEqual(self.slide.shapes._spTree.xml, original)
