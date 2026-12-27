"""Copy-on-write checks for scans wrapped in PDF Form XObjects."""
import io
from pathlib import Path
import tempfile
import unittest

import fitz
from PIL import Image

from officertools.engine.common import Job, find_tool
from officertools.engine.dispatch import run
from officertools.engine.pdf.scan_repair import selection_image


def nested_scan(path, fault=None):
    image = Image.new("RGB", (201, 149), "white")
    image.paste("red", (60, 52, 71, 60))
    image.paste("blue", (30, 22, 42, 106))
    data = io.BytesIO()
    image.save(data, "PNG")
    with fitz.open() as doc, fitz.open() as inner:
        page = inner.new_page(width=201, height=149)
        page.insert_image(page.rect, stream=data.getvalue())
        page.insert_text((20, 130), "Keep inner text")
        for n in range(2):
            page = doc.new_page(width=201, height=149)
            page.show_pdf_page(page.rect, inner, 0)
            page.insert_text((170, 130), str(n))
        # Both pages point to exactly the same outer wrapper and resources.
        resources = doc.xref_get_key(doc[0].xref, "Resources")[1]
        doc.xref_set_key(doc[1].xref, "Resources", resources)
        outer, bottom = (x[0] for x in doc[0].get_xobjects())
        if fault == "bbox":
            doc.xref_set_key(outer, "BBox", "[0 0 65 149]")
        elif fault == "clip":
            doc.update_stream(bottom, b"0 0 65 149 re W n\n"+doc.xref_stream(bottom))
        elif fault == "group":
            doc.xref_set_key(bottom, "Group", "<</S/Transparency /I true>>")
        elif fault == "duplicate":
            doc.update_stream(outer, doc.xref_stream(outer)+b"\n"+doc.xref_stream(outer))
        elif fault == "offset":
            doc.xref_set_key(outer, "Matrix", "[1 0 0 1 20 0]")
        elif fault == "rotate":
            doc[1].set_rotation(90)
        elif fault == "hidden":
            layer = doc.add_ocg("Hidden", on=False)
            doc[1].insert_text((22, 90), "Invisible overlay", oc=layer)
            doc.set_toc([[1, "Second", 2]])
        elif fault in ("a4", "unit"):
            for ref in (outer, bottom):
                doc.xref_set_key(ref, "BBox", "[0 0 595.28 841.89]")
            for page in doc:
                doc.xref_set_key(page.xref, "MediaBox", "[0 0 595.28 841.89]")
            if fault == "unit":
                doc.xref_set_key(doc[0].xref, "UserUnit", "2")
            content = doc.xref_stream(bottom)
            assert b"201 0 0 149" in content
            doc.update_stream(bottom, content.replace(b"201 0 0 149", b"595.28 0 0 841.89"))
        doc.save(path, deflate=True, garbage=3)
    return image


class NestedRepairTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root/"嵌套扫描.pdf"
        self.opts = {"file": str(self.src), "match": "scan-repair", "repair-color": "red",
                     "ranges": "1", "repair-rect": "1,1,199,147"}

    def job(self, **opts):
        return Job("pdf-remove-watermark", {**self.opts, **opts}, self.root/"out")

    def test_fractional_page_boxes_compare_in_pdf_coordinates(self):
        original = nested_scan(self.src, "a4")
        _, image = selection_image(self.job())
        self.assertEqual(image.tobytes(), original.tobytes())

    @unittest.skipUnless(find_tool(["ffmpeg"]), "FFmpeg unavailable")
    def test_catalog_keeps_bookmarks_and_hidden_text_hidden_on_another_page(self):
        nested_scan(self.src, "hidden")
        result = run(self.job(preview="0"))
        with fitz.open(self.src) as a, fitz.open(result.files[0]) as b:
            self.assertEqual(len(a.get_ocgs()), 1)
            self.assertEqual(len(b.get_ocgs()), 1)
            self.assertNotIn("Invisible", a[1].get_text())
            self.assertEqual(a[1].get_text(), b[1].get_text())
            self.assertEqual(a[1].get_pixmap().samples, b[1].get_pixmap().samples)
            self.assertEqual(a.get_toc(), [[1, "Second", 2]])
            self.assertEqual(a.get_toc(), b.get_toc())

    def test_clip_in_scope_is_rejected_even_for_a_direct_image(self):
        with fitz.open() as doc:
            page = doc.new_page(width=201, height=149)
            sample = io.BytesIO()
            Image.new("RGB", (201, 149), "white").save(sample, "PNG")
            page.insert_image(page.rect, stream=sample.getvalue())
            ref, = page.get_contents()
            doc.update_stream(ref, b"q 0 0 40 90 re W n\n"+doc.xref_stream(ref)+b"\nQ")
            doc.save(self.src)
        with self.assertRaisesRegex(ValueError, "裁剪"):
            selection_image(self.job())
        with self.assertRaisesRegex(ValueError, "裁剪"):
            run(self.job(preview="0"))
        self.assertFalse(list((self.root/"out").glob("*.pdf")))

    @unittest.skipUnless(find_tool(["ffmpeg"]), "FFmpeg unavailable")
    def test_direct_image_retains_an_unrelated_vector_form(self):
        with fitz.open() as doc, fitz.open() as drawing:
            overlay = drawing.new_page(width=201, height=149)
            overlay.draw_rect((10, 10, 30, 30), color=None, fill=(0, 0, 1))
            page = doc.new_page(width=201, height=149)
            image = Image.new("RGB", (201, 149), "white")
            image.paste("red", (60, 52, 71, 60))
            buf = io.BytesIO()
            image.save(buf, "PNG")
            page.insert_image(page.rect, stream=buf.getvalue())
            page.show_pdf_page(page.rect, drawing, 0)
            doc.save(self.src)
        result = run(self.job(preview="0"))
        with fitz.open(result.files[0]) as doc:
            self.assertEqual(len(doc[0].get_drawings()), 1)
            pix = doc[0].get_pixmap()
            self.assertEqual(pix.pixel(20, 20), (0, 0, 255))
            self.assertGreater(min(pix.pixel(65, 56)), 230)

    @unittest.skipUnless(find_tool(["ffmpeg"]), "FFmpeg unavailable")
    def test_preview_and_repair_preserve_other_shared_forms_and_text(self):
        source = nested_scan(self.src)
        initial = self.src.read_bytes()
        page, image = selection_image(self.job())
        self.assertEqual(page, 1)
        self.assertEqual(image.tobytes(), source.tobytes())
        preview = run(self.job())
        self.assertEqual([p.suffix for p in preview.files], [".png", ".png"])
        with Image.open(preview.files[1]) as mask:
            self.assertEqual(mask.histogram()[255], 88)
            self.assertEqual(mask.getbbox(), (60, 52, 71, 60))
        self.assertFalse(list((self.root/"out").glob("*.pdf")))
        result = run(self.job(preview="0"))
        self.assertEqual(self.src.read_bytes(), initial)
        with fitz.open(self.src) as a, fitz.open(result.files[0]) as b:
            self.assertEqual(a[0].get_xobjects(), a[1].get_xobjects())
            self.assertEqual(len(b[0].get_xobjects()), 2)
            self.assertEqual(len(b[1].get_xobjects()), 2)
            self.assertFalse({x[0] for x in b[0].get_xobjects()} & {x[0] for x in b[1].get_xobjects()})
            self.assertEqual(b[1].get_pixmap().samples, a[1].get_pixmap().samples)
            for index in range(2):
                self.assertEqual(b[index].get_text(), a[index].get_text())
                self.assertIn("Keep inner text", b[index].get_text())
            fixed = Image.frombytes("RGB", source.size, b[0].get_pixmap().samples)
            self.assertGreater(min(fixed.getpixel((65, 56))), 230)
            fixed.paste("red", (60, 52, 71, 60))
            self.assertEqual(fixed.tobytes(), a[0].get_pixmap().samples)

    def test_reject_ambiguous_placement_and_nontrivial_graphics_states(self):
        for fault in ("bbox", "clip", "group", "duplicate", "offset", "unit"):
            with self.subTest(fault=fault):
                nested_scan(self.src, fault)
                with self.assertRaises(ValueError):
                    selection_image(self.job())
                with self.assertRaisesRegex(ValueError, "第 1 页"):
                    run(self.job(preview="0"))
                self.assertFalse(list((self.root/"out").glob("*.pdf")))

    @unittest.skipUnless(find_tool(["ffmpeg"]), "FFmpeg unavailable")
    def test_invalid_second_page_never_publishes_the_first(self):
        nested_scan(self.src, "rotate")
        original = self.src.read_bytes()
        with self.assertRaisesRegex(ValueError, "第 2 页"):
            run(self.job(preview="0", ranges="1-2"))
        self.assertFalse(list((self.root/"out").glob("*.pdf")))
        self.assertEqual(self.src.read_bytes(), original)
