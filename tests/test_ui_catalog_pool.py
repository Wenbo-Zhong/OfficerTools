import tkinter as tk
import unittest
from types import SimpleNamespace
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

    def drag(self, fraction, button=1, immediate=False):
        area = self.app.area
        bar = area.bar
        x = bar.winfo_width() // 2
        thumb = [y for y in range(bar.winfo_height()) if "thumb" in bar.identify(x, y)]
        self.assertTrue(thumb)
        y = thumb[len(thumb) // 2]
        # ttk::scrollbar::Jump uses the pointer fraction for button 2.
        start = bar.fraction(x, y) if button == 2 else area.canvas.yview()[0]
        area.wheel(SimpleNamespace(delta=-120))
        bar.event_generate(f"<ButtonPress-{button}>", x=x, y=y)
        self.assertIsNone(area._animation)
        self.assertTrue(area.dragging)
        y += round((fraction - start) / bar.delta(0, 1))
        bar.event_generate(f"<B{button}-Motion>", x=x, y=y)
        if immediate:
            bar.event_generate(f"<ButtonRelease-{button}>", x=x, y=y)
            self.assertTrue(self.app.motion.drawn)
            self.assertIsNotNone(self.app.motion.timer)
            self.assertFalse(area.dragging)
            self.assertAlmostEqual(area.canvas.yview()[0], fraction, delta=0.003)
            return
        self.root.update()
        self.assertAlmostEqual(area.canvas.yview()[0], fraction, delta=0.003)
        self.assertTrue(self.app.motion.drawn)
        self.check_moving_view()
        bar.event_generate(f"<ButtonRelease-{button}>", x=x, y=y)
        self.assertFalse(area.dragging)
        self.assertIsNotNone(self.app.motion.timer)

    def check_moving_view(self):
        page = self.app.cards
        top = self.app.canvas.canvasy(0)
        end = top + self.app.canvas.winfo_height()
        for slot in page._slots:
            if slot.y >= end or slot.y + slot.h <= top:
                continue
            self.assertTrue(slot.winfo_ismapped())
            if slot in self.app.motion.drawn:
                labels = [slot.itemcget(item, "text") for item in slot.find_all()
                          if slot.type(item) == "text"]
                self.assertEqual(labels[1:4], [slot.tool.name, slot.tool.summary, slot.tool.category])
            else:
                self.assertIn(slot, page._visible)
                self.assertEqual(slot.name.cget("text"), slot.tool.name)

    def test_fast_drag_keeps_every_card_visible_through_native_handoff(self):
        page = self.app.cards
        pool = {slot.surface for slot in page._visible}
        self.drag(0.7)
        settled = self.app.canvas.yview()
        motion = self.app.motion
        for _ in range(len(pool) + 1):
            if motion.timer is None:
                break
            self.app.canvas.after_cancel(motion.timer)
            with patch.object(page, "_show_card", wraps=page._show_card) as bind_card:
                motion._step()
                self.assertLessEqual(bind_card.call_count, 1)
            self.root.update_idletasks()
            self.check_moving_view()
        self.assertIsNone(motion.timer)
        self.assertFalse(motion.drawn)
        self.assertEqual(settled, self.app.canvas.yview())
        self.assertEqual({slot.surface for slot in page._visible}, pool)
        self.check_view(TOOLS)

    def test_fast_release_before_idle_and_then_theme_change(self):
        self.drag(0.65, immediate=True)
        self.root.update_idletasks()
        self.check_moving_view()
        self.app.apply_theme("dark" if self.app.theme == "light" else "light")
        self.root.update()
        self.assertFalse(self.app.motion.drawn)
        self.assertIsNone(self.app.motion.timer)
        self.check_view(TOOLS)

    def test_immediate_star_and_open_use_tool_at_drop_position(self):
        motion = self.app.motion
        with patch("officertools.ui.app.save_state"), patch.object(self.app, "open_tool") as opened:
            self.drag(0.65)
            slot = min(motion.drawn, key=lambda s: s.index)
            tool = slot.tool
            slot.event_generate("<Button-1>", x=slot.w-motion.left-motion.star_w//2,
                                y=motion.top+motion.star_h//2)
            self.root.update()
            self.assertEqual(self.app.state["favorites"], [tool.id])
            opened.assert_not_called()
            self.check_view(TOOLS)
            self.drag(0.2, 2)
            slot = max(motion.drawn, key=lambda s: s.index)
            tool = slot.tool
            slot.event_generate("<Button-1>", x=slot.w//2, y=slot.h//2)
            opened.assert_called_once_with(tool)
            self.root.update()
            self.check_view(TOOLS)

    def test_interrupted_drag_cancels_work_on_new_page_and_close(self):
        self.drag(0.7)
        previous = self.app.motion.timer
        self.app.pick_bucket("收藏")
        self.root.update()
        self.assertEqual(self.app.canvas.yview(), (0.0, 1.0))
        self.assertFalse(self.app.motion.drawn)
        self.assertNotIn(previous, self.root.tk.call("after", "info"))
        self.app.pick_bucket("全部")
        self.root.update()
        self.drag(0.65)
        previous = self.app.motion.timer
        self.app.canvas.destroy()
        self.assertNotIn(previous, self.root.tk.call("after", "info"))
