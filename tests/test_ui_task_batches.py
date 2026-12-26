"""Verify Tk responsiveness without machine-dependent timing thresholds."""
from pathlib import Path
import time
import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from officertools.engine.common import Result
from officertools.ui import App, theme


class TaskBatchTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        self.root.withdraw()
        with patch("officertools.ui.app.load_state", return_value={"favorites": [], "recent": []}):
            self.app = App(self.root, initial="pdf-merge")
        self.host = next(iter(self.app.tool_windows))
        self.host.win.withdraw()
        self.host.worker = SimpleNamespace(is_alive=lambda: False)
        self.root.update()

    def drain(self):
        deadline = time.monotonic() + 5
        while self.host._poll_id is not None:
            self.assertLess(time.monotonic(), deadline)
            self.root.update()
            time.sleep(.002)
        self.assertTrue(self.host.events.empty())

    def test_progress_gives_tk_time_for_cancel_and_preserves_all_messages(self):
        host = self.host
        host.active_job = object()
        expected = []
        for i in range(1200):
            text = "处理第 {} 张".format(i)
            host.events.put(("progress", (i / 12, text)))
            expected.append(text)
        host.events.put(("notice", "保留消息"))
        host.events.put(("error", "已停止"))
        expected.extend(["保留消息", "已停止"])
        observed = []

        def cancel():
            observed.append(not host.events.empty())
            host.cancel_event.set()

        self.root.after(0, cancel)
        with patch.object(host, "write", wraps=host.write) as writes:
            host.poll_task()
            self.assertFalse(host.events.empty())
            self.drain()
            self.assertLess(writes.call_count, 20)
        self.assertEqual(observed, [True])
        self.assertTrue(host.cancel_event.is_set())
        self.assertIsNone(host.active_job)
        self.assertAlmostEqual(float(host.progress["value"]), 1199 / 12)
        self.assertEqual(host.log.get("1.0", "end-1c"), "\n".join(expected) + "\n")

    def test_pause_and_completed_files_keep_order_and_finish_state(self):
        host = self.host
        files = [Path("合成") / f"{i}.pdf" for i in range(1500)]
        for event in [("progress", (0, "开始")), ("toggle-pause", None), ("progress", (25, "")),
                      ("notice", "继续"), ("result", Result("完成", files))]:
            host.events.put(event)
        with patch.object(host, "toggle_pause", side_effect=lambda: host.write("暂停")), \
                patch.object(host, "write", wraps=host.write) as writes:
            host.poll_task()
            self.drain()
            self.assertLessEqual(writes.call_count, 4)
        self.assertEqual(host.log.get("1.0", "end-1c"), "开始\n暂停\n继续\n完成\n" +
                         "".join(str(p) + "\n" for p in files))
        self.assertEqual(float(host.progress["value"]), 100)

    def test_restart_waits_for_last_batch_and_destroy_cancels_timer(self):
        host = self.host
        host.active_job = old = object()
        for _ in range(500):
            host.events.put(("progress", (1, "")))
        host.events.put(("error", "结束"))
        host.poll_task()
        timer = host._poll_id
        self.assertIn(timer, self.root.tk.call("after", "info"))
        host.execute()
        self.assertIs(host.active_job, old)
        host.win.destroy()
        self.assertNotIn(timer, self.root.tk.call("after", "info"))
        self.assertTrue(host.cancel_event.is_set())

    def queue(self, paths):
        value = self.host.vars["files"]
        value.set("|".join(paths))
        self.host.manage_queue(value)
        dialog = next(c for c in self.host.win.winfo_children() if isinstance(c, tk.Toplevel))
        dialog.withdraw()
        children = [w for frame in dialog.winfo_children() for w in frame.winfo_children()]
        tree = next(w for w in children if isinstance(w, ttk.Treeview))
        buttons = {w.cget("text"): w for w in children if isinstance(w, ttk.Button)}
        return value, dialog, tree, buttons

    def test_queue_reorders_by_id_across_gaps_and_duplicate_paths(self):
        paths = ["甲 {1}.pdf", "乙.pdf", "乙.pdf", "丙.pdf", "丁.pdf", "戊.pdf"]
        value, _, tree, buttons = self.queue(paths)
        a, b, c, d, e, f = tree.get_children()
        tree.selection_set(a, b, d)
        buttons["上移"].invoke()
        self.assertEqual(tree.get_children(), (a, b, c, d, e, f))
        tree.selection_set(b, c, e)
        buttons["下移"].invoke()
        self.assertEqual(tree.get_children(), (a, d, b, c, f, e))
        self.assertEqual(tree.selection(), (b, c, e))
        buttons["下移"].invoke()
        self.assertEqual(tree.get_children(), (a, d, b, c, f, e))
        buttons["上移"].invoke()
        self.assertEqual(tree.get_children(), (a, b, c, d, e, f))
        buttons["上移"].invoke()
        tree.selection_set(b)
        buttons["移除"].invoke()
        self.assertEqual(tree.get_children(), (c, a, e, d, f))
        self.assertEqual(value.get(), "|".join(paths))
        buttons["完成"].invoke()
        self.assertEqual(value.get(), "|".join(paths[i] for i in (2, 0, 4, 3, 5)))

    def test_open_queue_keeps_selection_and_contrast_across_themes(self):
        _, _, tree, _ = self.queue(["一.pdf", "二.pdf"])
        first = tree.get_children()[0]
        tree.selection_set(first)
        style = ttk.Style(tree)
        for mode in ("dark", "light"):
            self.app.apply_theme(mode)
            self.assertEqual(tree.selection(), (first,))
            self.assertEqual(style.lookup(tree["style"], "background"), theme.CARD)
            self.assertEqual(style.lookup(tree["style"], "foreground"), theme.INK)
            self.assertEqual(style.lookup(tree["style"], "background", ("selected",)), theme.ACCENT)
            self.assertEqual(style.lookup(tree["style"], "foreground", ("selected",)), theme.ON_ACCENT)
            self.assertEqual(style.lookup("Treeview.Heading", "background", ("active",)), theme.BUTTON_HOVER)

    def test_queue_empty_clear_and_cancel(self):
        value, dialog, tree, buttons = self.queue(["一.pdf", "二.pdf"])
        buttons["清空"].invoke()
        self.assertFalse(tree.get_children())
        dialog.destroy()
        self.assertEqual(value.get(), "一.pdf|二.pdf")
        value, _, tree, buttons = self.queue([])
        for label in ("上移", "下移", "移除", "清空", "完成"):
            buttons[label].invoke()
        self.assertEqual(value.get(), "")
