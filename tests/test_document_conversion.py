import io
import tempfile
import unittest
import zipfile
import struct
from pathlib import Path
from unittest.mock import patch

import fitz
from docx import Document
from openpyxl import load_workbook
from PIL import Image
from pptx import Presentation

from officertools.engine.chm import chapters_to_pdf, browser_executable
from officertools.engine.common import Job
from officertools.engine.dispatch import run
from officertools.engine.office import _soffice, convert_office_file


class DocumentConversionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.pdf = self.root/"source.pdf"
        self.image = self.root/"red.png"
        Image.new("RGB", (40, 30), "red").save(self.image)
        with fitz.open() as doc:
            page = doc.new_page(width=300, height=400)
            page.insert_text((20, 25), "Report title", fontsize=14, color=(0, 0, 1))
            for y in (40, 80, 120, 160):
                page.draw_line((20, y), (280, y))
            for x in (20, 280):
                page.draw_line((x, 40), (x, 160))
            page.draw_line((150, 80), (150, 160))
            for x, y, text in ((25, 65, "Merged"), (25, 105, "00123"), (160, 105, "=1+1"),
                               (25, 145, "Bottom"), (160, 145, "23")):
                page.insert_text((x, y), text)
            page.insert_image(fitz.Rect(40, 200, 120, 260), filename=str(self.image))
            doc.save(self.pdf)

    def tearDown(self):
        self.temp.cleanup()

    def tool(self, tool, **opts):
        opts.setdefault("file", str(self.pdf))
        return run(Job(tool, opts, self.root/tool))

    def test_word_merged_cells_and_positioned_editable_objects(self):
        flow = self.tool("pdf-to-word").files[0]
        doc = Document(flow)
        self.assertEqual(doc.tables[0].cell(0, 0)._tc, doc.tables[0].cell(0, 1)._tc)
        self.assertEqual(doc.tables[0].cell(1, 0).text, "00123")
        positioned = self.tool("pdf-to-word", **{"word-mode": "positioned"}).files[0]
        with zipfile.ZipFile(positioned) as archive:
            xml = archive.read("word/document.xml")
            self.assertIn(b"w:txbxContent", xml)
            self.assertIn(b"wp:anchor", xml)
            self.assertIn(b"Report title", xml)
            self.assertIn(b"0000FF", xml)

    def test_word_image_rotation_follows_pdf_image_matrix(self):
        from officertools.engine.pdf_layout import positioned_image
        image = Image.new("RGB", (40, 20), "red")
        image.paste("blue", (20, 0, 40, 20))
        stream = io.BytesIO()
        image.save(stream, "PNG")
        block = {"bbox": (10, 20, 30, 60), "transform": (0, 40, -20, 0, 30, 20),
                 "image": stream.getvalue()}
        with Image.open(io.BytesIO(positioned_image(block))) as rotated:
            self.assertEqual(rotated.getpixel((20, 15))[:3], (255, 0, 0))
            self.assertEqual(rotated.getpixel((20, 70))[:3], (0, 0, 255))

    def test_visual_html_has_selectable_svg_text_and_vector_backdrop(self):
        output = self.tool("pdf-to-html", **{"html-mode": "visual"}).files[0].read_text("utf-8")
        self.assertIn("data:image/svg+xml;base64", output)
        self.assertIn("<svg", output)
        self.assertIn("<text", output)
        self.assertIn("Report title", output)
        self.assertIn("fill:transparent", output)

    def test_excel_preserves_merges_strings_and_prose_without_formulas(self):
        dest = self.tool("pdf-to-excel").files[0]
        book = load_workbook(dest)
        sheet = book.active
        self.assertIn("A1:B1", str(sheet.merged_cells))
        self.assertEqual(sheet["A2"].value, "00123")
        self.assertEqual(sheet["B2"].value, "=1+1")
        self.assertEqual(sheet["B2"].data_type, "s")
        self.assertTrue(any(cell.value == "Report title" for row in sheet for cell in row))
        book.close()

    def test_ppt_visual_and_editable_text_with_graphics(self):
        visual = Presentation(self.tool("pdf-to-ppt").files[0])
        self.assertEqual(len(visual.slides[0].shapes), 1)
        editable = Presentation(self.tool("pdf-to-ppt", **{"ppt-mode": "editable"}).files[0])
        texts = [shape.text for shape in editable.slides[0].shapes if shape.has_text_frame]
        self.assertIn("Report title", texts)
        self.assertIn("=1+1", texts)
        with fitz.open(self.pdf) as original:
            from officertools.engine.pdf_layout import graphics_image
            with fitz.open(stream=graphics_image(original[0], 72), filetype="png") as graphics:
                pix = graphics[0].get_pixmap()
                self.assertEqual(pix.pixel(80, 230), (255, 0, 0))
                self.assertEqual(pix.pixel(35, 21), (255, 255, 255))

    def test_editable_paths_curves_alpha_and_layering_roundtrip(self):
        with fitz.open() as doc:
            page = doc.new_page(width=300, height=400)
            page.draw_rect((20, 20, 100, 100), color=None, fill=(1, 0, 0))
            page.insert_text((30, 50), "Behind", fontsize=14)
            page.draw_rect((25, 25, 95, 70), color=None, fill=(0, 0, 1))
            shape = page.new_shape()
            shape.draw_bezier((120, 40), (150, 10), (180, 90), (230, 40))
            shape.finish(color=(0, .5, 0), width=2, closePath=False)
            shape.commit()
            page.draw_rect((20, 120, 80, 180), color=None, fill=(1, 0, 0), fill_opacity=.5)
            doc.save(self.pdf)
        for tool, option in (("pdf-to-word", {"word-mode": "positioned"}), ("pdf-to-ppt", {"ppt-mode": "editable"})):
            result = self.tool(tool, **option)
            with zipfile.ZipFile(result.files[0]) as archive:
                if tool == "pdf-to-word":
                    xml = archive.read("word/document.xml")
                    self.assertIn(b"a:custGeom", xml)
                    self.assertIn(b'<a:alpha val="50000"', xml)
                    self.assertIn(b"w:vanish", xml)
                else:
                    xml = archive.read("ppt/slides/slide1.xml")
                    self.assertIn(b"a:cubicBezTo", xml)
                    self.assertIn(b'val="50000"', xml)
                self.assertFalse(any(name.startswith(("word/media/", "ppt/media/")) for name in archive.namelist()))
            if _soffice():
                pdf = run(Job("office-convert", {"files": str(result.files[0]), "fmt": "pdf"}, self.root/(tool+"-vector"))).files[0]
                with fitz.open(pdf) as converted:
                    self.assertTrue(converted[0].get_drawings())
                    pix = converted[0].get_pixmap()
                    self.assertGreater(pix.pixel(40, 40)[2], 230, tool)
                    self.assertLess(pix.pixel(40, 40)[0], 20, tool)
                    self.assertTrue(100 < pix.pixel(40, 140)[1] < 160, tool)

    def test_mixed_columns_restart_after_full_width_heading(self):
        from officertools.engine.pdf.export import _reading_sections
        elements = [(box, "block", name) for box, name in (
            ((20, 20, 170, 75), "left1"), ((220, 20, 380, 75), "right1"),
            ((20, 90, 380, 110), "heading"),
            ((20, 130, 170, 210), "left2"), ((220, 130, 380, 210), "right2"))]
        groups = _reading_sections(elements, 400, 500)
        self.assertEqual([len(group) for group in groups], [2, 1, 2])
        self.assertEqual([item[2] for group in groups for column in group for item in column],
                         ["left1", "right1", "heading", "left2", "right2"])

    def test_three_columns_and_full_width_heading_in_actual_word_output(self):
        with fitz.open() as doc:
            page = doc.new_page(width=600, height=700)
            page.insert_text((20, 35), "A full width heading for three independent columns", fontsize=20)
            for x, label in ((20, "Left"), (220, "Middle"), (420, "Right")):
                page.insert_textbox(fitz.Rect(x, 70, x+150, 400), "\n".join(label+" line "+str(i) for i in range(8)), fontsize=11)
            doc.save(self.pdf)
        result = self.tool("pdf-to-word")
        output = Document(result.files[0])
        self.assertTrue(any(section._sectPr.xpath("./w:cols")[0].get(
            "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}num") == "3" for section in output.sections))
        text = "\n".join(p.text for p in output.paragraphs)
        self.assertLess(text.index("Left line 7"), text.index("Middle line 0"))
        self.assertLess(text.index("Middle line 7"), text.index("Right line 0"))

    def test_borderless_grid_has_contiguous_rows_and_keeps_heading_outside(self):
        with fitz.open() as doc:
            page = doc.new_page(width=400, height=500)
            page.insert_text((20, 30), "Table example", fontsize=16)
            for y, values in ((80, ("Item", "Count", "Cost")), (110, ("00123", "2", "12.50")),
                              (140, ("00456", "3", "20.00")), (170, ("00789", "4", "31.00"))):
                for x, value in zip((20, 150, 270), values):
                    page.insert_text((x, y), value)
            doc.save(self.pdf)
        word = Document(self.tool("pdf-to-word").files[0])
        self.assertEqual(len(word.tables), 1)
        self.assertEqual(len(word.tables[0].rows), 4)
        self.assertEqual(word.tables[0].cell(1, 0).text, "00123")
        self.assertIn("Table example", [p.text for p in word.paragraphs])
        book = load_workbook(self.tool("pdf-to-excel").files[0])
        try:
            sheet = book.active
            self.assertEqual(sheet["A1"].value, "Item")
            self.assertEqual(sheet["A2"].value, "00123")
            self.assertEqual(sheet["C4"].value, "31.00")
            self.assertEqual(sheet["C4"].border.bottom.style, None)
            self.assertTrue(any(cell.value == "Table example" for row in sheet for cell in row))
        finally:
            book.close()

    def test_pdf_font_subset_embeds_unicode_in_word_and_eot_in_ppt(self):
        from fontTools.ttLib import TTFont
        from lxml import etree
        font = fitz.Font("cjk")
        text = "字体子集中文排版"
        with fitz.open() as doc:
            page = doc.new_page(width=400, height=500)
            page.insert_font(fontname="PdfSource", fontbuffer=font.buffer)
            page.insert_text((20, 80), text, fontname="PdfSource", fontsize=24)
            doc.subset_fonts()
            doc.save(self.pdf)
        for tool, option in (("pdf-to-word", {"word-mode": "positioned"}), ("pdf-to-ppt", {"ppt-mode": "editable"})):
            result = self.tool(tool, **option)
            self.assertIn("已嵌入 1", result.message)
            with zipfile.ZipFile(result.files[0]) as archive:
                if tool == "pdf-to-word":
                    root = etree.fromstring(archive.read("word/fontTable.xml"))
                    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
                    key = root.xpath("//w:embedRegular/@w:fontKey", namespaces=ns)[0]
                    import uuid
                    mask = uuid.UUID(key).bytes[::-1]
                    data = bytearray(archive.read("word/fonts/pdf0.odttf"))
                    for i in range(32):
                        data[i] ^= mask[i % 16]
                else:
                    eot = archive.read("ppt/fonts/pdf0.fntdata")
                    size, font_size, version = struct.unpack_from("<3I", eot)
                    self.assertEqual(size, len(eot))
                    self.assertEqual(version, 0x20001)
                    self.assertEqual(struct.unpack_from("<H", eot, 34)[0], 0x504C)
                    data = eot[-font_size:]
                embedded = TTFont(io.BytesIO(data))
                unique_id = embedded["name"].getName(3, 3, 1, 0x409)
                self.assertIsNotNone(unique_id)
                self.assertEqual(unique_id.toUnicode(), embedded["name"].getDebugName(6))
                self.assertTrue(set(map(ord, text)).issubset(embedded.getBestCmap()))
            converted = run(Job("office-convert", {"files": str(result.files[0]), "fmt": "pdf"}, self.root/(tool+"-font"))).files[0]
            with fitz.open(converted) as output:
                self.assertIn(text, output[0].get_text().replace(" ", ""))
                self.assertTrue(any("PDF" in font[3] for font in output[0].get_fonts()))

    def test_preview_only_font_is_not_embedded_in_editable_document(self):
        import reportlab
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from reportlab.pdfgen.canvas import Canvas
        source = Path(reportlab.__file__).parent/"fonts/Vera.ttf"
        pdfmetrics.registerFont(TTFont("VeraPreview", str(source)))
        canvas = Canvas(str(self.pdf), pagesize=(300, 400))
        canvas.setFont("VeraPreview", 16); canvas.drawString(20, 200, "Preview only"); canvas.save()
        result = self.tool("pdf-to-word", **{"word-mode": "positioned"})
        self.assertIn("不允许可编辑嵌入", result.message)
        with zipfile.ZipFile(result.files[0]) as archive:
            self.assertFalse(any(name.startswith("word/fonts/") for name in archive.namelist()))

    def test_clipped_path_is_editable_and_does_not_bleed(self):
        from officertools.engine.pdf_shapes import editable_paths
        with fitz.open() as document:
            page = document.new_page(width=300, height=400)
            page.draw_rect((20, 20, 250, 180), color=None, fill=(1, 0, 0))
            stream = page.get_contents()[0]
            document.update_stream(stream, b"q 0 0 150 400 re W n\n"+document.xref_stream(stream)+b"\nQ")
            paths = editable_paths(page)
            self.assertEqual(len(paths), 1)
            self.assertEqual(paths[0]["rect"].x1, 150)
            document.save(self.pdf)
        result = self.tool("pdf-to-ppt", **{"ppt-mode": "editable", "dpi": "96"})
        slide = Presentation(result.files[0]).slides[0]
        self.assertEqual(len(slide.shapes), 1)
        self.assertFalse(slide.shapes[0].shape_type == 13)
        converted = run(Job("office-convert", {"files": str(result.files[0]), "fmt": "pdf"}, self.root/"clip-roundtrip")).files[0]
        with fitz.open(converted) as image:
            pix = image[0].get_pixmap()
            self.assertEqual(pix.pixel(80, 80), (255, 0, 0))
            self.assertEqual(pix.pixel(180, 80), (255, 255, 255))

    def test_even_odd_holes_complex_clip_stroke_and_dash_phase(self):
        with fitz.open() as doc:
            page = doc.new_page(width=300, height=400)
            stream = doc.get_new_xref()
            doc.update_object(stream, "<<>>")
            doc.update_stream(stream, b"q 1 0 0 rg 20 280 160 100 re 50 310 60 40 re f* Q\n"
                              b"q 20 60 m 150 60 l 20 190 l h W n 0 0 1 RG 18 w 0 120 m 250 120 l S Q\n"
                              b"q 0 0 0 RG 4 w [12 8] 7 d 20 200 m 250 200 l S Q\n"
                              b"q 0 0 200 400 re W n 0 0 0 RG 10 w 1 J [0 20] 3 d 20 180 m 250 180 l S Q\n"
                              b"q 0 0 300 400 re W n 0 0 0 RG 20 w 2 j 220 60 m 220 100 l 260 100 l S Q")
            page.set_contents(stream)
            doc.save(self.pdf)
        for tool, option in (("pdf-to-word", {"word-mode": "positioned"}), ("pdf-to-ppt", {"ppt-mode": "editable"})):
            result = self.tool(tool, **option)
            with zipfile.ZipFile(result.files[0]) as archive:
                self.assertFalse(any(name.startswith(("word/media/", "ppt/media/")) for name in archive.namelist()), tool)
            converted = run(Job("office-convert", {"files": str(result.files[0]), "fmt": "pdf"}, self.root/(tool+"-holes"))).files[0]
            with fitz.open(self.pdf) as original, fitz.open(converted) as output:
                before, after = original[0].get_pixmap(), output[0].get_pixmap()
                for x, y in ((30, 30), (80, 70), (40, 280), (110, 280), (22, 200), (27, 200), (40, 200),
                              (37, 220), (47, 220), (197, 220), (205, 220), (213, 307), (220, 305), (240, 300)):
                    self.assertTrue(all(abs(a-b) <= 3 for a, b in zip(before.pixel(x, y), after.pixel(x, y))), (tool, x, y))

    def test_axial_shading_in_transformed_form_stays_editable(self):
        from reportlab.pdfgen.canvas import Canvas
        from reportlab.lib.colors import red, blue
        canvas = Canvas(str(self.pdf), pagesize=(100, 80))
        clip = canvas.beginPath(); clip.rect(0, 0, 100, 80)
        canvas.clipPath(clip, stroke=0, fill=0)
        canvas.linearGradient(0, 0, 100, 0, (red, blue), extend=True)
        canvas.save()
        with fitz.open(self.pdf) as source, fitz.open() as transformed:
            page = transformed.new_page(width=300, height=400)
            page.show_pdf_page(fitz.Rect(20, 120, 220, 200), source, 0, keep_proportion=False)
            transformed.save(self.root/"form.pdf")
        self.pdf = self.root/"form.pdf"
        for tool, option in (("pdf-to-word", {"word-mode": "positioned"}), ("pdf-to-ppt", {"ppt-mode": "editable"})):
            result = self.tool(tool, **option)
            with zipfile.ZipFile(result.files[0]) as archive:
                self.assertFalse(any(name.startswith(("word/media/", "ppt/media/")) for name in archive.namelist()))
                xml = archive.read("word/document.xml" if tool == "pdf-to-word" else "ppt/slides/slide1.xml")
                self.assertIn(b"a:gradFill", xml)
            converted = run(Job("office-convert", {"files": str(result.files[0]), "fmt": "pdf"}, self.root/(tool+"-shade"))).files[0]
            with fitz.open(self.pdf) as original, fitz.open(converted) as output:
                before, after = original[0].get_pixmap(), output[0].get_pixmap()
                for x, y in ((10, 150), (30, 150), (80, 150), (120, 150), (180, 150), (230, 150)):
                    self.assertTrue(all(abs(a-b) <= 3 for a, b in zip(before.pixel(x, y), after.pixel(x, y))), (tool, x, y, after.pixel(x, y)))

    def test_concentric_radial_shading_stays_editable_and_matches_colors(self):
        from reportlab.pdfgen.canvas import Canvas
        from reportlab.lib.colors import red, blue
        canvas = Canvas(str(self.pdf), pagesize=(300, 400))
        canvas.radialGradient(100, 250, 70, (red, blue), extend=True)
        canvas.save()
        result = self.tool("pdf-to-ppt", **{"ppt-mode": "editable"})
        with zipfile.ZipFile(result.files[0]) as archive:
            self.assertFalse(any(name.startswith("ppt/media/") for name in archive.namelist()))
        converted = run(Job("office-convert", {"files": str(result.files[0]), "fmt": "pdf"}, self.root/"radial")).files[0]
        with fitz.open(self.pdf) as original, fitz.open(converted) as output:
            before, after = original[0].get_pixmap(), output[0].get_pixmap()
            for x, y in ((100, 150), (120, 150), (140, 150), (160, 150), (200, 150)):
                self.assertTrue(all(abs(a-b) <= 5 for a, b in zip(before.pixel(x, y), after.pixel(x, y))), (x, y, after.pixel(x, y)))

    def test_nonlinear_axial_gradient_in_sheared_form_keeps_native_colors(self):
        from reportlab.pdfgen.canvas import Canvas
        from reportlab.lib.colors import red, blue
        from pypdf import PdfReader, PdfWriter
        from pypdf.generic import NameObject, NumberObject, FloatObject, ArrayObject
        canvas = Canvas(str(self.pdf), pagesize=(100, 80))
        canvas.linearGradient(0, 0, 100, 0, (red, blue), extend=True); canvas.save()
        reader = PdfReader(self.pdf)
        shading = next(iter(reader.pages[0]["/Resources"]["/Shading"].values())).get_object()
        shading["/Function"][NameObject("/N")] = NumberObject(2)
        writer = PdfWriter(); writer.add_page(reader.pages[0])
        source = self.root/"nonlinear.pdf"
        with source.open("wb") as stream:
            writer.write(stream)
        with fitz.open(source) as original, fitz.open() as transformed:
            page = transformed.new_page(width=300, height=400)
            page.show_pdf_page(fitz.Rect(20, 120, 220, 200), original, 0, keep_proportion=False)
            transformed.save(self.root/"transform.pdf")
        reader = PdfReader(self.root/"transform.pdf")
        form = next(iter(reader.pages[0]["/Resources"]["/XObject"].values())).get_object()
        form[NameObject("/Matrix")] = ArrayObject([FloatObject(value) for value in (1.6, .35, .5, 1, 20, 120)])
        writer = PdfWriter(); writer.add_page(reader.pages[0])
        with self.pdf.open("wb") as stream:
            writer.write(stream)
        for tool, option in (("pdf-to-word", {"word-mode": "positioned"}), ("pdf-to-ppt", {"ppt-mode": "editable"})):
            result = self.tool(tool, **option)
            with zipfile.ZipFile(result.files[0]) as archive:
                self.assertFalse(any(name.startswith(("word/media/", "ppt/media/")) for name in archive.namelist()))
                xml = archive.read("word/document.xml" if tool == "pdf-to-word" else "ppt/slides/slide1.xml")
                self.assertGreater(xml.count(b"<a:gs "), 100)
            converted = run(Job("office-convert", {"files": str(result.files[0]), "fmt": "pdf"},
                                self.root/(tool+"-sheared-gradient"))).files[0]
            with fitz.open(self.pdf) as original, fitz.open(converted) as output:
                before, after = original[0].get_pixmap(), output[0].get_pixmap()
                for x, y in ((10, 100), (50, 245), (80, 235), (120, 225), (170, 210)):
                    self.assertTrue(all(abs(a-b) <= 4 for a, b in zip(before.pixel(x, y), after.pixel(x, y))),
                                    (tool, x, y, before.pixel(x, y), after.pixel(x, y)))

    def test_eccentric_reversed_radial_shading_keeps_editable_rings(self):
        from reportlab.pdfgen.canvas import Canvas
        from reportlab.lib.colors import red, blue
        from pypdf import PdfReader, PdfWriter
        from pypdf.generic import NameObject, FloatObject, ArrayObject, BooleanObject
        for reverse, extend in ((False, True), (True, True), (True, False)):
            canvas = Canvas(str(self.pdf), pagesize=(300, 400))
            canvas.radialGradient(110, 240, 90, (red, blue), extend=extend)
            canvas.save()
            reader = PdfReader(self.pdf)
            shading = next(iter(reader.pages[0]["/Resources"]["/Shading"].values())).get_object()
            coords = (90, 250, 18, 120, 230, 100)
            if reverse:
                coords = coords[3:]+coords[:3]
            shading[NameObject("/Coords")] = ArrayObject([FloatObject(v) for v in coords])
            shading[NameObject("/Extend")] = ArrayObject([BooleanObject(extend), BooleanObject(extend)])
            writer = PdfWriter(); writer.add_page(reader.pages[0])
            with self.pdf.open("wb") as stream:
                writer.write(stream)
            for tool, option in (("pdf-to-word", {"word-mode": "positioned"}), ("pdf-to-ppt", {"ppt-mode": "editable"})):
                result = self.tool(tool, **option)
                with zipfile.ZipFile(result.files[0]) as archive:
                    self.assertFalse(any(name.startswith(("word/media/", "ppt/media/")) for name in archive.namelist()))
                converted = run(Job("office-convert", {"files": str(result.files[0]), "fmt": "pdf"},
                                    self.root/(tool+"-eccentric"))).files[0]
                with fitz.open(self.pdf) as original, fitz.open(converted) as output:
                    before, after = original[0].get_pixmap(), output[0].get_pixmap()
                    for x, y in ((10, 160), (90, 150), (120, 170), (155, 170), (190, 170), (260, 170)):
                        self.assertTrue(all(abs(a-b) <= 6 for a, b in zip(before.pixel(x, y), after.pixel(x, y))),
                                        (tool, reverse, extend, x, y, before.pixel(x, y), after.pixel(x, y)))

    def test_translucent_diagonal_gradient_retains_native_stops_and_clipped_hole(self):
        from reportlab.pdfgen.canvas import Canvas
        from reportlab.lib.colors import red, blue, green
        canvas = Canvas(str(self.pdf), pagesize=(300, 400))
        canvas.setFillColor(green); canvas.rect(0, 0, 300, 400, stroke=0, fill=1)
        canvas.saveState()
        clip = canvas.beginPath()
        clip.rect(20, 180, 230, 180); clip.rect(95, 235, 55, 50)
        canvas.clipPath(clip, stroke=0, fill=0, fillMode=0)
        canvas.setFillAlpha(.5)
        canvas.linearGradient(40, 330, 220, 210, (red, blue), extend=True)
        canvas.restoreState()
        canvas.save()
        for tool, option in (("pdf-to-word", {"word-mode": "positioned"}), ("pdf-to-ppt", {"ppt-mode": "editable"})):
            result = self.tool(tool, **option)
            with zipfile.ZipFile(result.files[0]) as archive:
                self.assertFalse(any(name.startswith(("word/media/", "ppt/media/")) for name in archive.namelist()))
                xml = archive.read("word/document.xml" if tool == "pdf-to-word" else "ppt/slides/slide1.xml")
                self.assertIn(b"a:gradFill", xml)
            converted = run(Job("office-convert", {"files": str(result.files[0]), "fmt": "pdf"},
                                self.root/(tool+"-transparent-gradient"))).files[0]
            with fitz.open(self.pdf) as original, fitz.open(converted) as output:
                before, after = original[0].get_pixmap(), output[0].get_pixmap()
                for x, y in ((10, 100), (30, 50), (70, 80), (120, 80), (120, 130),
                              (220, 190), (240, 210), (255, 150)):
                    self.assertTrue(all(abs(a-b) <= 4 for a, b in zip(before.pixel(x, y), after.pixel(x, y))),
                                    (tool, x, y, before.pixel(x, y), after.pixel(x, y)))

    def test_clipped_reused_images_keep_separate_objects_and_vector_layers(self):
        from reportlab.pdfgen.canvas import Canvas
        from reportlab.lib.utils import ImageReader
        photo = Image.new("RGB", (60, 40), "red")
        photo.paste("blue", (30, 0, 60, 40))
        stream = io.BytesIO(); photo.save(stream, "PNG")
        canvas = Canvas(str(self.pdf), pagesize=(300, 400))
        canvas.setFillColorRGB(.9, .9, .9); canvas.rect(0, 0, 300, 400, stroke=0, fill=1)
        canvas.drawString(20, 375, "Editable title")
        canvas.saveState()
        clip = canvas.beginPath(); clip.circle(100, 240, 60)
        canvas.clipPath(clip, stroke=0, fill=0)
        canvas.drawImage(ImageReader(stream), 20, 180, width=160, height=120)
        canvas.restoreState()
        canvas.saveState()
        clip = canvas.beginPath(); clip.rect(165, 70, 100, 120); clip.rect(205, 110, 20, 30)
        canvas.clipPath(clip, stroke=0, fill=0, fillMode=0)
        canvas.translate(190, 85); canvas.rotate(20)
        canvas.drawImage(ImageReader(stream), 0, 0, width=70, height=100)
        canvas.restoreState()
        canvas.setFillColorRGB(0, 1, 0); canvas.rect(145, 235, 30, 20, stroke=0, fill=1)
        canvas.save()
        for tool, option in (("pdf-to-word", {"word-mode": "positioned"}), ("pdf-to-ppt", {"ppt-mode": "editable"})):
            result = self.tool(tool, **option)
            self.assertNotIn("保留为背景", result.message)
            with zipfile.ZipFile(result.files[0]) as archive:
                media = [name for name in archive.namelist() if name.startswith(("word/media/", "ppt/media/"))]
                self.assertEqual(len(media), 2, tool)
                xml = archive.read("word/document.xml" if tool == "pdf-to-word" else "ppt/slides/slide1.xml")
                self.assertIn(b"a:custGeom", xml)
                self.assertIn(b"Editable title", xml)
            converted = run(Job("office-convert", {"files": str(result.files[0]), "fmt": "pdf"},
                                self.root/(tool+"-image-clip"))).files[0]
            with fitz.open(self.pdf) as original, fitz.open(converted) as output:
                before, after = original[0].get_pixmap(), output[0].get_pixmap()
                for x, y in ((25, 110), (70, 150), (120, 150), (150, 155), (170, 180),
                              (195, 300), (210, 280), (240, 280), (280, 300)):
                    self.assertTrue(all(abs(a-b) <= 4 for a, b in zip(before.pixel(x, y), after.pixel(x, y))),
                                    (tool, x, y, before.pixel(x, y), after.pixel(x, y)))

    def test_chm_chapters_keep_order_images_tables_unicode_and_long_text(self):
        chapter = self.root/"chapters"
        chapter.mkdir()
        Image.new("RGB", (60, 40), "red").save(chapter/"photo.png")
        (chapter/"toc.hhc").write_text('<ul><li><object><param name="Name" value="Chapter B">'
            '<param name="Local" value="b.htm"></object><li><object><param name="Name" value="Chapter A">'
            '<param name="Local" value="A.HTM"></object></ul>', encoding="utf-8")
        (chapter/"b.htm").write_bytes(('<meta charset="gb2312"><h1>中文标题</h1><img src="photo.png">'
            '<table border="1"><tr><td>Alpha</td><td>42</td></tr></table>').encode("gb18030"))
        (chapter/"a.htm").write_text('<h1>Final chapter</h1>'+"<p>Long text end marker "+("many words "*80)+" tail</p>", encoding="utf-8")
        destination = self.root/"chapters.pdf"
        chapters_to_pdf(Job("chm-to-pdf", {}, self.root), chapter, destination)
        with fitz.open(destination) as doc:
            self.assertEqual([row[1] for row in doc.get_toc()], ["Chapter B", "Chapter A"])
            self.assertIn("Alpha", doc[0].get_text())
            self.assertIn("中文标题", doc[0].get_text().replace(" ", ""))
            self.assertTrue(doc[0].get_images())
            self.assertIn("tail", "".join(p.get_text() for p in doc))

    def chm_links_fixture(self):
        root = self.root/"linked"; root.mkdir()
        (root/"a.htm").write_text('<h1 id="top">First</h1><a href="B.HTM#target">Other chapter</a>'
                                  '<a href="missing.htm#lost">Broken</a><a href="https://example.com">Web</a>')
        (root/"b.htm").write_text('<style>.grid{display:grid;grid-template-columns:1fr 1fr} '
                                  '#target{break-before:page}</style><h1>Second</h1><div class="grid"><b>Left</b><b>Right</b></div>'
                                  '<h2 id="target">Destination</h2><a href="a.htm#top">Return</a>'
                                  '<div id="dynamic"></div><script>document.getElementById("dynamic").textContent="Generated by script";</script>')
        return root

    def test_builtin_chm_cross_chapter_anchors_and_missing_destinations(self):
        root = self.chm_links_fixture()
        output = self.root/"links.pdf"
        report = chapters_to_pdf(Job("chm-to-pdf", {}, self.root), root, output)
        self.assertEqual(len(report["unresolved"]), 1)
        with fitz.open(output) as doc:
            links = doc[0].get_links()
            go = next(link for link in links if link["kind"] == fitz.LINK_GOTO)
            self.assertIn("Destination", doc[go["page"]].get_text())
            self.assertTrue(any(link.get("uri") == "https://example.com" for link in links))
            self.assertTrue(any(link.get("page") == 0 for page in doc for link in page.get_links()))

    @unittest.skipUnless(browser_executable(), "Chromium unavailable")
    def test_chromium_chm_modern_css_script_and_cross_chapter_links(self):
        root = self.chm_links_fixture()
        (root/"plain.txt").write_text("Plain chapter <verbatim>", encoding="utf-8")
        original = (root/"b.htm").read_bytes()
        for enabled in ("0", "1"):
            output = self.root/("browser-"+enabled+".pdf")
            report = chapters_to_pdf(Job("chm-to-pdf", {"chm-renderer": "chromium", "chm-scripts": enabled}, self.root), root, output)
            self.assertEqual((root/"b.htm").read_bytes(), original)
            self.assertEqual((root/"plain.txt").read_text(), "Plain chapter <verbatim>")
            self.assertFalse(list(root.glob(".officertools-*")))
            self.assertEqual(len(report["unresolved"]), 1)
            with fitz.open(output) as doc:
                text = "".join(page.get_text() for page in doc)
                self.assertNotIn("OfficeToolsAnchorProbe", text)
                self.assertIn("Plain chapter <verbatim>", text)
                self.assertEqual("Generated by script" in text, enabled == "1")
                link = next(link for link in doc[0].get_links() if link["kind"] == fitz.LINK_GOTO)
                self.assertIn("Destination", doc[link["page"]].get_text())
                grid = next(page for page in doc if page.search_for("Left"))
                left, right = grid.search_for("Left")[0], grid.search_for("Right")[0]
                self.assertAlmostEqual(left.y0, right.y0, delta=1)
                self.assertGreater(right.x0-left.x0, 150)

    def test_office_failure_does_not_accept_existing_output(self):
        destination = self.root/"already.pdf"
        destination.write_bytes(b"must remain")
        with patch("officertools.engine.office._soffice", return_value="/fake/soffice"), \
             patch("officertools.engine.office.run_cmd", return_value="Error: no export filter"):
            with self.assertRaisesRegex(RuntimeError, "无法转换"):
                convert_office_file(Job("office-convert", {}, self.root), self.pdf, "pdf", destination)
        self.assertEqual(destination.read_bytes(), b"must remain")

    @unittest.skipUnless(_soffice(), "LibreOffice component unavailable")
    def test_real_libreoffice_opens_docx_xlsx_pptx_and_converts_legacy_formats(self):
        for tool, opts, token in (
            ("pdf-to-word", {"word-mode": "positioned"}, "Report title"),
            ("pdf-to-excel", {}, "Merged"),
            ("pdf-to-ppt", {"ppt-mode": "editable"}, "Report title"),
        ):
            source = self.tool(tool, **opts).files[0]
            job = Job("office-convert", {"files": str(source), "fmt": "pdf"}, self.root/(tool+"-roundtrip"))
            converted = run(job).files[0]
            with fitz.open(converted) as doc:
                self.assertIn(token, "".join(p.get_text() for p in doc), tool)
                if tool == "pdf-to-word":
                    self.assertEqual(len(doc), 1)
                    self.assertTrue(doc[0].get_images())
        source = self.tool("pdf-to-word").files[0]
        result = run(Job("office-convert", {"files": str(source), "fmt": "doc"}, self.root/"legacy"))
        self.assertEqual(result.files[0].read_bytes()[:8], bytes.fromhex("D0CF11E0A1B11AE1"))
        back = run(Job("office-convert", {"files": str(result.files[0]), "fmt": "docx"}, self.root/"modern"))
        self.assertTrue(zipfile.is_zipfile(back.files[0]))
