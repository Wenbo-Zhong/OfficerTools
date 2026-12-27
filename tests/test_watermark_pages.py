"""Page-local scan repair and preservation of unrelated document state."""
import io
import gc
from pathlib import Path
import tempfile
import tkinter as tk
from types import SimpleNamespace
import unittest

import fitz
from PIL import Image

from officertools.engine.common import Job
from officertools.engine.dispatch import run


def make_document(path, *, forms=False):
    """Four placements of a common asset, plus a text-only page."""
    data = io.BytesIO()
    image = Image.new("RGB", (240, 160), "white")
    image.paste("red", (30, 20, 42, 28))
    image.paste("red", (170, 120, 188, 130))
    image.paste("black", (45, 16, 49, 40))
    image.save(data, "PNG")
    with fitz.open() as doc, fitz.open() as inner:
        layer = doc.add_ocg("Hidden", on=False)
        src = inner.new_page(width=240, height=160)
        src.insert_image(src.rect, stream=data.getvalue())
        xref = 0
        for n, angle in enumerate((0, 90, 180, 270)):
            page = doc.new_page(width=240, height=160)
            if forms:
                page.show_pdf_page(page.rect, inner, 0)
            else:
                xref = page.insert_image(page.rect, xref=xref, stream=None if xref else data.getvalue())
            page.insert_text((55, 90), f"Visible page {n+1}")
            page.set_rotation(angle)
        page = doc.new_page(width=240, height=160)
        page.insert_text((45, 40), "Hidden text", oc=layer)
        page.insert_text((45, 110), "Reference")
        page.insert_link({"kind": fitz.LINK_GOTO, "from": fitz.Rect(45, 99, 144, 119),
                          "page": 0, "to": fitz.Point(0, 0)})
        doc.set_toc([[1, "First", 1], [1, "References", 5]])
        doc.save(path, deflate=True)
    return image


# First red box on pages 1, 3 and second on pages 2, 4 in displayed pixels.
BOXES = {1: (30, 20, 12, 8), 2: (30, 170, 10, 18), 3: (198, 132, 12, 8), 4: (120, 52, 10, 18)}


def selection(numbers):
    return ";".join(str(n)+":"+",".join(map(str, BOXES[n])) for n in numbers)


def verify_preserved(before, after):
    assert len(before) == len(after) == 5
    assert after.get_toc() == before.get_toc() == [[1, "First", 1], [1, "References", 5]]
    assert len(before.get_ocgs()) == len(after.get_ocgs()) == 1
    assert "Hidden" not in after[4].get_text()
    assert after[4].get_links()[0]["page"] == 0
    for a, b in zip(before, after, strict=True):
        assert a.rotation == b.rotation and a.rect == b.rect and a.get_text() == b.get_text()
    assert before[4].get_pixmap().samples == after[4].get_pixmap().samples


def verify_repair(before, after, selected):
    verify_preserved(before, after)
    for n in range(1, 5):
        original, fixed = [d[n-1].get_pixmap() for d in (before, after)]
        if n not in selected:
            assert original.samples == fixed.samples
            continue
        x, y, w, h = BOXES[n]
        rgb = Image.frombytes("RGB", (fixed.width, fixed.height), fixed.samples)
        assert original.pixel(x+w//2, y+h//2) == (255, 0, 0)
        assert min(rgb.getpixel((x+w//2, y+h//2))) > 230
        rgb.paste("red", (x, y, x+w, y+h))
        assert rgb.tobytes() == original.samples


class RepairPageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root/"扫描.pdf"
        self.out = self.root/"out"

    def process(self, **opts):
        return run(Job("pdf-remove-watermark", {"file": str(self.source), "match": "scan-repair",
                       "repair-color": "red", **opts}, self.out))

    def test_removing_an_independent_image_does_not_drop_layers_or_navigation(self):
        for forms in (False, True):
            with self.subTest(forms=forms):
                make_document(self.source, forms=forms)
                initial = self.source.read_bytes()
                options = {"match": "stream-md5", "sample-pdf": str(self.source),
                           "sample-index": "1", "ranges": "1"}
                report = self.process(**options)
                self.assertIn("找到 1 个", report.message)
                self.assertEqual([p.suffix for p in report.files], [".txt"])
                result = self.process(preview="0", **options)
                self.assertIn("已移除 1 个", result.message)
                with fitz.open(self.source) as a, fitz.open(result.files[0]) as b:
                    verify_preserved(a, b)
                    self.assertEqual(b[0].get_pixmap().pixel(35, 24), (255, 255, 255))
                    for n in range(1, 5):
                        self.assertEqual(b[n].get_pixmap().samples, a[n].get_pixmap().samples)
                self.assertEqual(initial, self.source.read_bytes())

    def test_display_pixel_rectangles_for_orthogonal_rotations_and_shared_forms(self):
        for forms in (False, True):
            with self.subTest(forms=forms):
                make_document(self.source, forms=forms)
                initial = self.source.read_bytes()
                opts = {"repair-rect": selection((1, 2, 3, 4))}
                preview = self.process(**opts)
                self.assertEqual([p.suffix for p in preview.files], [".png"]*8)
                for n, mask in enumerate(preview.files[1::2], 1):
                    x, y, w, h = BOXES[n]
                    with Image.open(mask) as image:
                        self.assertEqual(image.size, (160, 240) if n%2 == 0 else (240, 160))
                        self.assertEqual(image.getbbox(), (x, y, x+w, y+h))
                        self.assertEqual(image.histogram()[255], w*h)
                result = self.process(preview="0", **opts)
                with fitz.open(self.source) as a, fitz.open(result.files[0]) as b:
                    verify_repair(a, b, BOXES)
                self.assertEqual(initial, self.source.read_bytes())

    def test_no_implicit_application_on_unmarked_pages(self):
        make_document(self.source)
        result = self.process(preview="0", ranges="1-5", **{"repair-rect": selection((2, 4))})
        with fitz.open(self.source) as a, fitz.open(result.files[0]) as b:
            verify_repair(a, b, (2, 4))

    def test_reject_invalid_scope_and_leave_no_partial_pdf(self):
        make_document(self.source)
        before = self.source.read_bytes()
        for value in ("0:1,1,2,2", "1:30,20,12,8;1:170,120,18,10", "1:30,20,12,8;170,120,18,10",
                      "6:1,1,2,2", "1:30,20,12,8;2:170,120,18,10", "1:0,1,5,1", "1:1,1,2,0"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.process(preview="0", **{"repair-rect": value})
        with self.assertRaisesRegex(ValueError, "范围"):
            self.process(preview="0", ranges="2-4", **{"repair-rect": selection((1, 2))})
        with self.assertRaisesRegex(ValueError, "蒙版"):
            self.process(preview="0", **{"repair-rect": selection((1,)), "repair-mask": "mask.png"})
        with self.assertRaisesRegex(ValueError, "第 2 页"):
            self.process(preview="0", ranges="2", **{"repair-rect": "30,20,12,8"})
        self.assertEqual(before, self.source.read_bytes())
        self.assertFalse(list(self.out.glob("*.pdf")))

    def test_picker_keeps_display_orientation_cancel_page_change_clear_and_reopen(self):
        from officertools.ui.watermark_picker import RepairPicker
        make_document(self.source)
        gc.collect()
        root = tk.Tk()
        root.geometry("480x280")
        root.update()
        self.addCleanup(root.destroy)
        values = {"file": str(self.source), "ranges": "1-5", "repair-rect": "", "repair-mask": "",
                  "match": "exact", "preview": "0", "repair-color": "red"}
        variables = {k: tk.StringVar(root, v) for k, v in values.items()}
        host = SimpleNamespace(win=root, app=SimpleNamespace(px=int), vars=variables,
                               tool=SimpleNamespace(id="pdf-remove-watermark"), outdir=lambda: self.out,
                               values=lambda: {k: v.get() for k, v in variables.items()})

        def drag(picker, n):
            self.assertTrue(picker.canvas.winfo_ismapped())
            x, y, w, h = BOXES[n]
            picker.canvas.event_generate("<Button-1>", x=x+w, y=y+h)
            picker.canvas.event_generate("<ButtonRelease-1>", x=x, y=y)
            self.assertEqual(picker.boxes[n-1], BOXES[n])

        picker = RepairPicker(host)
        root.update()
        self.assertTrue(picker.by_page.get())
        self.assertTrue(picker.scope.instate(["disabled"]))
        drag(picker, 1)
        picker.window.destroy()
        self.assertTrue(picker.source.doc.is_closed)
        self.assertEqual(host.values(), values)
        picker = RepairPicker(host)
        picker.next.invoke()
        root.update()
        self.assertEqual(picker.display, (160, 240))
        drag(picker, 2)
        picker.show(3)
        root.update()
        drag(picker, 4)
        picker.show(4)
        self.assertIsNone(picker.size)
        picker.previous.invoke()
        self.assertEqual(picker.rect, "120,52,10,18")
        picker.clear.invoke()
        self.assertEqual(picker.boxes, {1: BOXES[2]})
        picker.apply.invoke()
        self.assertTrue(picker.source.doc.is_closed)
        self.assertEqual(host.values()["repair-rect"], selection((2,)))
        self.assertEqual(host.values()["preview"], "1")
        self.assertEqual(host.values()["match"], "scan-repair")
        picker = RepairPicker(host)
        root.update()
        self.assertEqual(picker.index, 1)
        self.assertEqual(picker.boxes, {1: BOXES[2]})
        self.assertTrue(picker.canvas.find_withtag("selection"))
        picker.window.destroy()
