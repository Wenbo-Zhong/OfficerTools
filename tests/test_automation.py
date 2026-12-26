import json
from pathlib import Path
import queue
import tempfile
import tkinter as tk
import threading
import unittest
from unittest.mock import patch

from PIL import Image

from officertools.catalog import BY_ID
from officertools.engine.automation import AutomationQueue
from officertools.engine.common import Cancelled
from officertools.engine.dispatch import HANDLERS


class AutomationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root/"input"
        self.source.mkdir()
        self.input = self.source/"image.png"
        Image.new("RGB", (40, 30), "red").save(self.input)
        self.database = self.root/"queue.sqlite3"
        self.engine = AutomationQueue(self.database)

    def tearDown(self):
        self.temp.cleanup()

    def discover(self):
        self.engine.discover()
        self.engine.discover()

    def rule(self, tool="img-convert", options=None):
        return self.engine.add_rule("测试规则", tool, self.source, self.root/"output", "*.png", options or {"fmt": "png"})

    def test_stable_discovery_pause_and_reopen_deduplication(self):
        self.rule()
        self.engine.discover()
        self.assertEqual(self.engine.jobs(), [])
        self.engine.discover()
        self.engine.pause.set()
        self.assertFalse(self.engine.process_next())
        self.assertEqual(self.engine.jobs()[0]["status"], "queued")
        self.engine.pause.clear()
        self.assertTrue(self.engine.process_next())
        row = self.engine.jobs()[0]
        self.assertEqual(row["status"], "done", row["detail"])
        self.engine = AutomationQueue(self.database)
        self.discover()
        self.assertFalse(self.engine.process_next())
        output = Path(json.loads(row["outputs"])[0])
        output.unlink()
        self.discover()
        self.assertTrue(self.engine.process_next())
        self.assertTrue(output.is_file())
        Image.new("RGB", (40, 30), "blue").save(self.input)
        self.discover()
        self.assertTrue(self.engine.process_next())
        self.assertEqual(len(self.engine.jobs()), 2)
        self.assertTrue(all(row["status"] == "done" for row in self.engine.jobs()))

    def test_failed_retry_disable_and_cancel_recovery(self):
        rule = self.rule()
        self.discover()
        self.engine.enable(rule, False)
        self.assertFalse(self.engine.process_next())
        self.engine.enable(rule, True)
        with patch.dict(HANDLERS, {"img-convert": lambda job: (_ for _ in ()).throw(RuntimeError("临时失败"))}):
            self.engine.process_next()
        self.assertEqual(self.engine.jobs()[0]["status"], "failed")
        self.engine.retry()
        with patch.dict(HANDLERS, {"img-convert": lambda job: (_ for _ in ()).throw(Cancelled("停止"))}):
            self.engine.process_next()
        self.assertEqual(self.engine.jobs()[0]["status"], "queued")
        self.engine.process_next()
        self.assertEqual(self.engine.jobs()[0]["status"], "done")
        self.assertEqual([path for path in (self.root/"output").rglob(".automation-*") if path.is_dir()], [])

    def test_cross_tool_conversion_encrypted_zip_and_extract(self):
        self.rule()
        (self.root/"output").mkdir()
        (self.root/"archives").mkdir()
        self.engine.add_rule("压缩", "zip-batch", self.root/"output", self.root/"archives", "*.png", {"password": "secret"})
        self.engine.add_rule("解压", "unzip-batch", self.root/"archives", self.root/"extracted", "*.zip", {"password": "secret"})
        for _ in range(3):
            self.discover()
            self.assertTrue(self.engine.process_next())
        rows = self.engine.jobs()
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(row["status"] == "done" for row in rows), rows)
        images = list((self.root/"extracted").rglob("*.png"))
        self.assertEqual(len(images), 1)
        with Image.open(images[0]) as image:
            self.assertEqual(image.getpixel((5, 5)), (255, 0, 0))

    def test_second_process_cannot_start_same_queue(self):
        messages = []
        second = AutomationQueue(self.database, messages.append)
        with self.engine.lock():
            second.start(interval=.01)
            second.thread.join(timeout=2)
            self.assertFalse(second.thread.is_alive())
        self.assertTrue(any("另一个" in message for message in messages), messages)

    def test_grouped_merge_waits_for_quiet_and_preserves_natural_order(self):
        import fitz
        for number in (10, 2):
            with fitz.open() as doc:
                doc.new_page().insert_text((30, 30), "PAGE "+str(number))
                doc.save(self.source/("page{}.pdf".format(number)))
        self.engine.add_rule("合并", "pdf-merge", self.source, self.root/"merged", "*.pdf",
                             {"queue-group": "all", "queue-settle": "3"})
        with patch("officertools.engine.automation.time.monotonic", return_value=10):
            self.engine.discover()
        with patch("officertools.engine.automation.time.monotonic", return_value=12):
            self.engine.discover()
        self.assertEqual(self.engine.jobs(), [])
        with patch("officertools.engine.automation.time.monotonic", return_value=14):
            self.engine.discover()
        self.assertTrue(self.engine.process_next())
        row = self.engine.jobs()[0]
        self.assertEqual(row["status"], "done", row["detail"])
        output = Path(json.loads(row["outputs"])[0])
        with fitz.open(output) as doc:
            self.assertEqual(len(doc), 2)
            self.assertIn("PAGE 2", doc[0].get_text())
            self.assertIn("PAGE 10", doc[1].get_text())
        # The identical input-set revision survives reopening without remerge.
        self.engine = AutomationQueue(self.database)
        with patch("officertools.engine.automation.time.monotonic", return_value=20):
            self.engine.discover()
        with patch("officertools.engine.automation.time.monotonic", return_value=24):
            self.engine.discover()
        self.assertFalse(self.engine.process_next())

    def test_group_zip_keeps_subdirectories_and_duplicate_basenames(self):
        import zipfile
        for directory in ("a", "b"):
            (self.source/directory).mkdir()
            (self.source/directory/"same.txt").write_text(directory)
        self.engine.add_rule("打包", "zip-batch", self.source, self.root/"zipped", "*.txt",
                             {"queue-group": "all", "queue-settle": "1"})
        with patch("officertools.engine.automation.time.monotonic", return_value=0):
            self.engine.discover()
        with patch("officertools.engine.automation.time.monotonic", return_value=2):
            self.engine.discover()
        self.engine.process_next()
        row = self.engine.jobs()[0]
        self.assertEqual(row["status"], "done", row["detail"])
        with zipfile.ZipFile(json.loads(row["outputs"])[0]) as archive:
            self.assertEqual(set(archive.namelist()), {"a/same.txt", "b/same.txt"})
            self.assertEqual(archive.read("a/same.txt"), b"a")
            self.assertEqual(archive.read("b/same.txt"), b"b")

    def test_cooperative_pause_holds_running_job_until_resume(self):
        from officertools.engine.common import Job
        job = Job("test", {}, self.root)
        job.cooperative_pause = True
        job.pause.set()
        entered, passed = threading.Event(), threading.Event()
        def worker():
            entered.set()
            job.checkpoint()
            passed.set()
        thread = threading.Thread(target=worker)
        thread.start()
        self.assertTrue(entered.wait(1))
        self.assertFalse(passed.wait(.15))
        job.pause.clear()
        thread.join(1)
        self.assertTrue(passed.is_set())

    def test_gui_entry_can_start_pause_retry_and_show_outputs(self):
        from officertools.ui import App, ToolWindow
        self.rule()
        with patch("officertools.state.STATE_PATH", self.root/"state.json"):
            app = App(tk.Tk())
            app.root.withdraw()
            app.automation = self.engine
            app.automation_events = queue.Queue()
            try:
                window = ToolWindow(app, BY_ID["folder-automation"])
                app.root.update()
                panel = window.special
                self.assertEqual(len(panel.rules.get_children()), 1)
                with patch.object(self.engine, "start") as start:
                    panel.start()
                    start.assert_called_once()
                panel.pause()
                self.assertTrue(self.engine.pause.is_set())
                panel.engine.pause.clear()
                self.discover()
                self.engine.process_next()
                timer = panel.refresh_id
                panel.refresh()
                self.assertEqual(panel.refresh_id, timer)
                panel.jobs.selection_set(str(self.engine.jobs()[0]["id"]))
                with patch("officertools.automation_ui.open_folder") as opened:
                    panel.open_output()
                    opened.assert_called_once()
                window.win.destroy()
                self.assertNotIn(timer, app.root.tk.call("after", "info"))
            finally:
                app.root.destroy()


if __name__ == "__main__":
    unittest.main()
