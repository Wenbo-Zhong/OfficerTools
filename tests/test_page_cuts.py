import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import fitz

from officertools.engine.page_geometry import area, split
from officertools.pdf_workspace import PdfWorkspace, export_pdf


class PageCutTests(unittest.TestCase):
    def test_free_cut_partitions_area_and_rejects_invalid_strokes(self):
        path = ((0, .3), (.25, .4), (.55, .2), (.8, .6), (1, .7))
        pieces = split(None, path)
        self.assertAlmostEqual(sum(area(p) for p in pieces), 1)
        with self.assertRaisesRegex(ValueError, "边界"):
            split(None, ((.3, .3), (.7, .7)))
        with self.assertRaises(ValueError):
            split(None, ((0, .3), (.8, .8), (.2, .8), (.7, .2), (1, .3)))
        # A cut may be continued on one of the irregular pieces.
        again = split(pieces[0], ((.3, 0), (.3, .35)), straight=True)
        self.assertAlmostEqual(sum(area(p) for p in again), area(pieces[0]))

    def test_export_clips_vectors_and_links_in_rotated_cropped_coordinates(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, dest = root/"source.pdf", root/"cut.pdf"
            with fitz.open() as doc:
                page = doc.new_page(width=340, height=440)
                page.draw_rect(page.rect, fill=(1, 0, 0), color=None)
                page.insert_text((60, 90), "Editable source text")
                page.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(80, 110, 110, 130),
                                  "uri": "https://example.com"})
                page.set_cropbox(fitz.Rect(20, 20, 320, 420))
                page.set_rotation(90)
                doc.save(source)
            pieces = split(None, ((0, 0), (1, 1)), straight=True)
            export_pdf(source, "", tuple((0, p) for p in pieces), dest)
            with fitz.open(source) as original, fitz.open(dest) as doc:
                self.assertEqual(len(doc), 2)
                a, b = (p.get_pixmap() for p in doc)
                original_pix = original[0].get_pixmap()
                for x, y in ((10, 40), (340, 250), (100, 200), (280, 80)):
                    self.assertCountEqual([a.pixel(x, y), b.pixel(x, y)],
                                          [original_pix.pixel(x, y), (255, 255, 255)])
                self.assertTrue(doc[0].get_drawings())
                self.assertEqual(sum(len(p.get_links()) for p in doc), 1)
                self.assertTrue(any("Editable source text" in p.get_text() for p in doc))
                self.assertFalse(any(p.get_images() for p in doc))

    def test_gui_drag_free_cut_and_undo_redo(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp)/"source.pdf"
            with fitz.open() as doc:
                doc.new_page(width=300, height=400)
                doc.save(source)
            root = tk.Tk()
            root.withdraw()
            try:
                workspace = PdfWorkspace(root)
                with patch("officertools.pdf_workspace.filedialog.askopenfilename", return_value=str(source)):
                    workspace.open()
                root.update()
                workspace.mode.set("自由切线")
                x, y, w, h = workspace.bounds
                def event(px, py):
                    return SimpleNamespace(x=x+px*w, y=y+py*h)
                workspace.crop_begin(event(0, .3))
                for px, py in ((.2, .5), (.5, .25), (.8, .6)):
                    workspace.crop_move(event(px, py))
                workspace.crop_end(event(1, .7))
                self.assertEqual(len(workspace.pages), 2)
                self.assertAlmostEqual(sum(area(p[1]) for p in workspace.pages), 1)
                workspace.restore(workspace.undo, workspace.redo)
                self.assertEqual(len(workspace.pages), 1)
                workspace.restore(workspace.redo, workspace.undo)
                self.assertEqual(len(workspace.pages), 2)
                workspace.insert_blank()
                self.assertEqual(len(workspace.pages), 3)
            finally:
                root.destroy()
