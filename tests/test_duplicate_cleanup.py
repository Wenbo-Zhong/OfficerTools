import json
from pathlib import Path
import tempfile
import time
import tkinter as tk
import unittest
from unittest.mock import patch

from officertools.engine.common import Job
from officertools.engine.duplicate_cleanup import identity, quarantine, restore
from officertools.engine.files import duplicate_groups


class DuplicateCleanupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root/"source"
        self.source.mkdir()
        self.first, self.second = self.source/"first.wav", self.source/"second.wav"
        self.first.write_bytes(b"identical audio content")
        self.second.write_bytes(self.first.read_bytes())

    def tearDown(self):
        self.temp.cleanup()

    def test_scan_quarantine_and_restore_without_overwriting(self):
        groups = duplicate_groups(Job("dup-files", {"dir": str(self.source)}, self.root/"out"))
        self.assertEqual(groups, [[self.first, self.second]])
        record = quarantine(self.second, self.first, identity(self.second), self.root/"backup")
        self.assertFalse(self.second.exists())
        self.assertTrue(self.first.exists())
        self.second.write_bytes(b"new file")
        with self.assertRaises(FileExistsError):
            restore(record)
        self.assertEqual(self.second.read_bytes(), b"new file")
        self.second.unlink()
        self.assertEqual(restore(record), self.second.resolve())
        self.assertEqual(self.second.read_bytes(), self.first.read_bytes())
        self.assertEqual(json.loads(record.read_text())["state"], "restored")

    def test_change_after_scan_and_last_copy_are_rejected(self):
        stamp = identity(self.second)
        self.second.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "变化"):
            quarantine(self.second, self.first, stamp, self.root/"backup")
        with self.assertRaisesRegex(ValueError, "保留"):
            quarantine(self.first, self.first, identity(self.first), self.root/"backup")
        self.assertTrue(self.first.is_file())
        self.assertTrue(self.second.is_file())

    def test_manifest_named_input_does_not_overwrite_recovery_record(self):
        source = self.source/"manifest.json"
        source.write_bytes(self.first.read_bytes())
        record = quarantine(source, self.first, identity(source), self.root/"backup")
        self.assertEqual(json.loads(record.read_text())["original"], str(source.resolve()))
        restore(record)
        self.assertEqual(source.read_bytes(), self.first.read_bytes())

    def test_gui_groups_and_open_selected_entry(self):
        from officertools.duplicate_review import DuplicateReview
        root = tk.Tk()
        root.withdraw()
        try:
            panel = DuplicateReview(root, "dup-audio", {"dir": str(self.source)}, self.root/"out")
            deadline = time.monotonic()+3
            while not panel.groups and time.monotonic()<deadline:
                root.update()
                time.sleep(.01)
            self.assertEqual(len(panel.tree.get_children()), 2)
            panel.select_others()
            self.assertEqual(len(panel.selected()), 1)
            with patch("officertools.duplicate_review.open_folder") as opened:
                panel.open_selected()
                opened.assert_called_once_with(self.second)
            panel.window.destroy()
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
