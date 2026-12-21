"""Exercise catalog navigation, search, theme and resizing on real Tk widgets."""
import tkinter as tk
import unittest
from unittest.mock import patch

from officertools.catalog import TOOLS
from officertools.ui import App, theme
from officertools.ui.surfaces import RoundedSurface


class CatalogUiTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.errors = []
        self.root.report_callback_exception = lambda *error: self.errors.append(error)
        with patch("officertools.ui.app.load_state", return_value={"favorites": [], "recent": []}):
            self.app = App(self.root)
        self.root.update()

    def tearDown(self):
        self.root.destroy()
        self.assertEqual(self.errors, [])

    def test_search_hint_never_becomes_query_and_keyboard_can_clear(self):
        entry = self.app.search_entry
        self.assertEqual(entry.get(), "")
        self.assertEqual(len(self.app.cards.winfo_children()), len(TOOLS))
        self.app.query.set("PDF 合并")
        self.root.update()
        self.assertEqual(entry.get(), "PDF 合并")
        self.assertEqual(len(self.app.cards.winfo_children()), 1)
        entry.focus_force()
        entry.event_generate("<Escape>")
        self.root.update()
        self.assertEqual(entry.get(), "")
        self.assertEqual(len(self.app.cards.winfo_children()), len(TOOLS))

    def test_keyboard_navigation_and_favorite_does_not_open_tool(self):
        navigation = self.app.nav_buttons["PDF"]
        navigation.focus_force()
        navigation.event_generate("<Return>")
        self.root.update()
        self.assertEqual(self.app.bucket, "PDF")
        surface = self.app.cards.winfo_children()[0].winfo_children()[0]
        self.assertIsInstance(surface, RoundedSurface)
        mark = surface.inner.winfo_children()[0].winfo_children()[-1]
        self.assertTrue(mark.cget("takefocus"))
        with patch("officertools.ui.app.save_state"), patch.object(self.app, "open_tool") as opened:
            mark.focus_force()
            mark.event_generate("<space>")
            self.root.update()
            self.assertEqual(len(self.app.state["favorites"]), 1)
            opened.assert_not_called()
        surface = self.app.cards.winfo_children()[0].winfo_children()[0]
        with patch.object(self.app, "open_tool") as opened:
            surface.focus_force()
            surface.event_generate("<Return>")
            self.root.update()
            opened.assert_called_once()

    def test_rounded_surfaces_recolor_and_wrap_at_compact_width(self):
        for appearance in ("dark", "light"):
            self.app.apply_theme(appearance)
            self.root.geometry(self.app._geo(920, 600))
            self.root.update()
            self.assertEqual(self.app._cols, 2)
            surface = self.app.cards.winfo_children()[0].winfo_children()[0]
            self.assertEqual(surface.itemcget(surface.shape, "fill"), theme.CARD)
            self.assertEqual(surface.inner.cget("bg"), theme.CARD)
            self.assertGreater(surface.winfo_height(), 150)
            self.assertGreater(surface.inner.winfo_width(), 100)
            self.assertLessEqual(surface.inner.winfo_width()+2*surface.inset, surface.winfo_width())
        self.root.geometry(self.app._geo(1180, 760))
        self.root.update()
        self.assertEqual(self.app._cols, 3)
