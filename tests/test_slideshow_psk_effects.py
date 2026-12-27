"""Keep the distinct original slide effects after a many-to-one PSK import."""
import gc
import json
from pathlib import Path
import tempfile
import time
import tkinter as tk
import unittest
from unittest.mock import patch

from officertools.engine.slideshow_project import load_project, save_project
from officertools.engine.slideshow_psk import import_project, read_project
from officertools.slideshow_export_ui import ExportDialog
from test_slideshow_psk import fixture


class OriginalEffectTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "样板.psk"
        fixture(self.source)
        self.project = read_project(self.source)
        self.imported = self.root / "导入"
        self.values = import_project(self.project, self.imported,
                                     {name: "fade" for name in self.project.effects}, "3", ".4")

    def moved_project(self):
        first, second = self.values["files"].split("|")
        self.values["files"] = f"{second}|{first}|{second}"
        save_project(self.imported / "另存.json", self.values)
        self.imported.rename(self.root / "搬移")
        return load_project(self.root / "搬移" / "另存.json")

    def dialog(self, values, template=None):
        from officertools import ui
        from officertools.catalog import BY_ID
        gc.collect()
        root = tk.Tk()
        root.withdraw()
        def cleanup():
            root.destroy()
            gc.collect()
        self.addCleanup(cleanup)
        with patch("officertools.ui.app.load_state", return_value={"favorites": [], "recent": []}):
            app = ui.App(root)
        host = ui.ToolWindow(app, BY_ID["slideshow"])
        host.win.withdraw()
        host.restore_slideshow_project(values)
        dialog = ExportDialog(host, template or self.source)
        dialog.window.withdraw()
        return dialog

    def test_reordered_duplicates_roundtrip_distinct_names_through_real_export_button(self):
        values = self.moved_project()
        dialog = self.dialog(values)
        self.assertEqual(len(dialog.mapping), 2)
        self.assertEqual([v.get() for v in dialog.mapping.values()], dialog.choices[::-1])
        target = self.root / "往返.psk"
        with patch("officertools.slideshow_export_ui.filedialog.asksaveasfilename", return_value=str(target)):
            dialog.export_button.invoke()
        deadline = time.monotonic() + 10
        while dialog.busy and time.monotonic() < deadline:
            dialog.host.win.update()
            time.sleep(.01)
        self.assertFalse(dialog.busy)
        actual = read_project(target)
        first, second = self.project.effects
        self.assertEqual([item["effect"] for item in actual.images], [second, first, second])
        self.assertEqual(dialog.host.values()["slide-settings"], values["slide-settings"])

    def test_another_template_never_inherits_mapping_by_position_or_name(self):
        other = self.root / "不同的样板.psk"
        fixture(other, {"extra.txt": b"different"})
        dialog = self.dialog(self.moved_project(), other)
        self.assertEqual([v.get() for v in dialog.mapping.values()], [""])

    def test_timing_edit_preserves_identity_and_serializes_repeated_file_once(self):
        dialog = self.dialog(self.moved_project())
        host = dialog.host
        dialog.window.destroy()
        host.slideshow_settings()
        editor = host.slideshow_editor
        editor.vars["interval"].set("4")
        editor.apply(True)
        records = json.loads(host.values()["slide-settings"])
        self.assertEqual(len(records), 2)
        self.assertEqual([item["interval"] for item in records], ["4", "4"])
        editor.close()
        again = ExportDialog(host, self.source)
        self.assertEqual([v.get() for v in again.mapping.values()], again.choices[::-1])

    def test_changed_transition_must_be_chosen_even_when_other_slide_was_restored(self):
        records = json.loads(self.values["slide-settings"])
        records[0]["transition"] = "cut"
        self.values["slide-settings"] = json.dumps(records)
        dialog = self.dialog(self.values)
        self.assertEqual([var.get() for var in dialog.mapping.values()], ["", dialog.choices[1]])
        with patch("officertools.slideshow_export_ui.messagebox.showerror") as error:
            dialog.export_button.invoke()
            error.assert_called_once()

    def test_metadata_is_optional_and_does_not_leak_into_legacy_slide_fields(self):
        path = self.imported / "project.json"
        data = json.loads(path.read_bytes())
        self.assertEqual(data["version"], 6)
        self.assertTrue(all(set(item) == {"file", "transition"} for item in data["slides"]))
        origins = data.pop("psk-origins")
        self.assertEqual(set(origins), set(data["files"]))
        path.write_text(json.dumps(data), "utf-8")
        self.assertTrue(all(set(item) == {"file", "transition"} for item in
                            json.loads(load_project(path)["slide-settings"])))
        for invalid in ([], {"outside.png": next(iter(origins.values()))},
                        {data["files"][0]: self.project.digest + ":0:fade"},
                        {data["files"][0]: self.project.digest + ":1:???"},
                        {data["files"][0]: 2}):
            with self.subTest(invalid=invalid):
                path.write_text(json.dumps(dict(data, **{"psk-origins": invalid})), "utf-8")
                with self.assertRaises(ValueError):
                    load_project(path)
