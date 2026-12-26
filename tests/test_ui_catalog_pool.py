import tkinter as tk
import unittest
from unittest.mock import patch

from officertools.catalog import TOOLS
from officertools.ui import App


class CatalogPoolTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        self.errors = []
        self.root.report_callback_exception = lambda *exc: self.errors.append(exc)
        with patch("officertools.ui.app.load_state", return_value={"favorites": [], "recent": []}):
            self.app = App(self.root)
        self.root.update()

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def check_view(self, tools):
        page = self.app.cards
        self.assertEqual([slot.tool.id for slot in page._slots], [t.id for t in tools])
        self.assertEqual([slot.index for slot in page._slots], list(range(len(tools))))
        top = self.app.canvas.canvasy(0)
        bottom = top + self.app.canvas.winfo_height()
        required = {s for s in page._slots if s.y < bottom and s.y+s.h > top}
        self.assertTrue(required)
        self.assertTrue(required <= page._visible)
        for slot in required:
            self.assertTrue(slot.winfo_ismapped())
            self.assertEqual(slot.name.cget("text"), tools[slot.index].name)
            self.assertEqual(slot.summary.cget("text"), tools[slot.index].summary)
            self.assertGreaterEqual(slot.surface.winfo_height(), slot.surface.winfo_reqheight())
            self.assertEqual(slot.mark.cget("text"), "★" if slot.tool.id in self.app.state["favorites"] else "☆")
        return min(required, key=lambda s: s.index)

    def test_visible_controls_are_reused_and_callbacks_follow_the_current_tool(self):
        page = self.app.cards
        self.check_view(TOOLS)
        pool = {slot.surface for slot in page._visible}
        self.assertLess(len(pool), len(TOOLS))
        for fraction in (0.5, 1, 0.1, 0.8, 0, 1):
            self.app.canvas.yview_moveto(fraction)
            self.root.update()
            current = self.check_view(TOOLS)
            self.assertEqual({slot.surface for slot in page._visible}, pool)
            with patch.object(self.app, "open_tool") as opened:
                current.name.event_generate("<Button-1>")
                opened.assert_called_once_with(TOOLS[current.index])
        selected = current.tool
        with patch("officertools.ui.app.save_state"):
            current.mark.event_generate("<Button-1>")
            self.root.update()
            self.assertEqual(current.mark.cget("text"), "★")
            self.app.pick_bucket("收藏")
            self.root.update()
            only = self.check_view([selected])
            only.mark.event_generate("<Button-1>")
            self.root.update()
            self.assertFalse(page._visible)
            self.assertEqual(self.app.canvas.yview()[0], 0)

    def test_search_coalesces_and_restores_catalog_after_resizing_and_recoloring(self):
        catalog = self.app.cards
        first = catalog._slots[0].surface
        with patch.object(self.app, "refresh", wraps=self.app.refresh) as refreshed:
            for query in ("p", "pd", "pdf", "PDF 合并"):
                self.app.query.set(query)
            self.root.update()
            self.assertEqual(refreshed.call_count, 1)
        self.check_view([t for t in TOOLS if t.name == "PDF 合并"])
        self.app.apply_theme("dark" if self.app.theme == "light" else "light")
        self.root.geometry(self.app._geo(920, 600))
        self.root.update()
        self.app.query.set("")
        self.root.update()
        self.assertIs(self.app.cards, catalog)
        self.assertIs(catalog._slots[0].surface, first)
        self.assertEqual(self.app._cols, 2)
        self.check_view(TOOLS)
        self.app.canvas.yview_moveto(1)
        self.root.update()
        self.check_view(TOOLS)

    def test_keyboard_crosses_viewport_in_both_directions(self):
        page = self.app.cards
        self.app.canvas.yview_moveto(0.5)
        self.root.update()
        last = max(page._visible, key=lambda slot: slot.index)
        index = last.index
        last.mark.focus_force()
        last.mark.event_generate("<Tab>")
        self.root.update()
        self.assertIs(self.root.focus_get(), page._slots[index+1].surface)
        self.check_view(TOOLS)
        page._slots[index+1].surface.event_generate("<Shift-Tab>")
        self.root.update()
        self.assertIs(self.root.focus_get(), page._slots[index].mark)
