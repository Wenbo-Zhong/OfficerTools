"""Use the two real Tk controls and export through their worker threads."""
from tkinter import ttk
import unittest
import zipfile

from test_pdf_overlap_masks import CASES, REJECT, fixture


def widgets(parent):
    for child in parent.winfo_children():
        yield child
        yield from widgets(child)


class PdfEditUiTests(unittest.TestCase):
    def test_switch_modes_and_export_mixed_pages(self):
        from test_original_alignment_ui import OriginalAlignmentUiTests

        ui = OriginalAlignmentUiTests()
        ui.setUp()
        self.addCleanup(ui.tearDown)
        path = ui.folder / "蒙版.pdf"
        fixture(path, (CASES[2], REJECT[0]))
        for name, field, default, mode, suffix in (
                ("pdf-to-word", "word-mode", "flow", "positioned", "docx"),
                ("pdf-to-ppt", "ppt-mode", "visual", "editable", "pptx")):
            with self.subTest(tool=name):
                window = ui.tool(name)
                flag = window.vars["extended-edit"]
                control, = (w for w in widgets(window.win) if isinstance(w, ttk.Checkbutton)
                            and str(w.cget("variable")) == str(flag))
                self.assertEqual(window.vars[field].get(), default)
                self.assertTrue(control.instate(["disabled"]))
                control.invoke()
                self.assertEqual(flag.get(), "0")
                window.vars[field].set(mode)
                self.assertFalse(control.instate(["disabled"]))
                control.invoke()
                self.assertEqual(flag.get(), "1")
                window.vars[field].set(default)
                self.assertTrue(control.instate(["disabled"]))
                window.vars[field].set(mode)
                self.assertEqual(flag.get(), "1")
                window.vars["file"].set(str(path))
                ui.execute(window)
                message = window.log.get("1.0", "end")
                self.assertIn("蒙版合成后的可见区域已导出为 3 个可编辑图形", message)
                self.assertIn("软蒙版", message)
                with zipfile.ZipFile(window.outdir() / ("蒙版."+suffix)) as archive:
                    names = (["word/document.xml"] if suffix == "docx" else
                             ["ppt/slides/slide1.xml", "ppt/slides/slide2.xml"])
                    xml = b"".join(archive.read(n) for n in names)
                    self.assertEqual(xml.count(b"<a:custGeom"), 7)
                    self.assertEqual(xml.count(b"Editable title"), 2)
                    self.assertEqual(sum(n.startswith(("word/media/", "ppt/media/"))
                                         for n in archive.namelist()), 1)
                window.win.destroy()
