"""Editable normal PDF groups, with genuine Office round-trip evidence."""
import unittest

import fitz
from pypdf.generic import BooleanObject, FloatObject, NameObject, NumberObject

import test_pdf_layers as fixtures
from test_pdf_layers import array, dictionary
from officertools.engine.pdf_layers import page_objects


class PdfGroupTests(unittest.TestCase):
    def setUp(self):
        self.source = fixtures.PdfLayerTests()
        self.source.setUp()

    def tearDown(self):
        self.source.tearDown()

    def group_page(self, *, isolated=True, external=1, internal=.5,
                   colorspace=None, knockout=False, blend="/Normal", transform=None, second=None,
                   outer_blend="/Normal"):
        source = self.source
        outer = source.writer._add_object(dictionary(ca=FloatObject(external), BM=NameObject(outer_blend)))
        inner = source.writer._add_object(dictionary(ca=FloatObject(internal), BM=NameObject(blend)))
        group = dictionary(S=NameObject("/Transparency"), I=BooleanObject(isolated),
                           K=BooleanObject(knockout))
        if colorspace:
            group[NameObject("/CS")] = NameObject(colorspace)
        states = dictionary(A=inner)
        second_state = b""
        if second is not None:
            states[NameObject("/B")] = dictionary(ca=FloatObject(second))
            second_state = b"/B gs "
        form = source.stream(b"/A gs 1 0 0 rg 20 180 120 100 re f " + second_state +
                             b"0 0 1 rg 80 220 120 100 re f",
                             dictionary(Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
                                        BBox=array([20, 180, 200, 320]), Group=group,
                                        Resources=dictionary(ExtGState=states)))
        matrix = b"" if transform is None else (" ".join(map(str, transform))+" cm ").encode()
        source.page(b"q "+matrix+b"/A gs /G Do Q",
                    {"ExtGState": dictionary(A=outer), "XObject": dictionary(G=form)})

    def test_normal_opaque_groups_keep_overlapping_individual_alpha_fills_editable(self):
        for isolated, internal, colorspace in (
                (True, 1, None), (True, .5, None), (False, .5, None),
                (True, .5, "/DeviceRGB"), (False, 1, "/DeviceRGB")):
            self.group_page(isolated=isolated, internal=internal, colorspace=colorspace)
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for index, page in enumerate(document):
                _, paths, images, report = page_objects(page)
                self.assertEqual(len(images), 0, index)
                self.assertEqual(report, {}, index)
                self.assertEqual(len(paths), 4, index)
                self.assertEqual([path["fill_opacity"] for path in paths[1:3]],
                                 [1, 1] if index in (0, 4) else [.5, .5])

        def check(tool, xml, archive):
            self.assertFalse(any(name.startswith(("word/media/", "ppt/media/"))
                                 for name in archive.namelist()))
            self.assertIn(b'<a:alpha val="50000"', xml)
        self.source.roundtrip(check, [(15, 75, 210, 230)]*5)

    def test_isolated_rgb_knockout_paths_are_editable(self):
        from test_pdf_blend import native_regions

        for opacity, second in ((1, None), (.6, None), (1, 0)):
            self.group_page(knockout=True, external=opacity, second=second)
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for page in document:
                _, paths, images, report = page_objects(page)
                self.assertEqual(report["count"], 0)
                self.assertEqual(images, [])
                self.assertEqual(len(paths), 3 if page.number == 2 else 4)
                with native_regions(paths) as native:
                    before, after = page.get_pixmap(dpi=144), native[0].get_pixmap(dpi=144)
                    for x, y in ((40, 200), (100, 150), (175, 115), (60, 115), (220, 230)):
                        self.assertLessEqual(max(abs(a-b) for a, b in zip(
                            before.pixel(x*2, y*2), after.pixel(x*2, y*2))), 2)

        def check(tool, xml, archive):
            self.assertFalse(any(name.startswith(("word/media/", "ppt/media/")) for name in archive.namelist()))
        self.source.roundtrip(check, [(15, 75, 210, 230)]*3)

    def test_knockout_group_blends_as_a_unit_with_its_page_backdrop(self):
        from test_pdf_blend import native_regions

        for isolated in (True, False):
            for mode in ("/Multiply", "/Screen"):
                self.group_page(isolated=isolated, knockout=True, outer_blend=mode,
                                colorspace="/DeviceRGB", external=.6, second=.8)
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for page in document:
                _, paths, images, report = page_objects(page)
                self.assertEqual(report["count"], 0)
                self.assertFalse(images)
                with native_regions(paths) as native:
                    source = page.get_pixmap(dpi=144)
                    restored = native[0].get_pixmap(dpi=144)
                    for x, y in ((40, 200), (100, 150), (175, 115), (60, 115), (220, 230)):
                        delta = max(abs(a-b) for a, b in zip(
                            source.pixel(x*2, y*2), restored.pixel(x*2, y*2)))
                        self.assertLessEqual(delta, 2, (page.number, x, y))

        def check(tool, xml, archive):
            self.assertFalse(any(name.startswith(("word/media/", "ppt/media/"))
                                 for name in archive.namelist()))
        self.source.roundtrip(check, [(15, 75, 210, 230)]*4)

    def test_unverified_knockout_groups_keep_local_appearance(self):
        for options in (dict(knockout=True, blend="/Multiply"),
                        dict(colorspace="/DeviceGray", knockout=True, blend="/Screen"),
                        dict(colorspace="/DeviceCMYK", knockout=True, blend="/Multiply")):
            self.group_page(**options)
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for index, page in enumerate(document):
                _, paths, images, report = page_objects(page)
                self.assertEqual(report["scope"], "objects", index)
                self.assertEqual(len(paths), 2, index)
                self.assertEqual(len(images), 1, index)
                self.assertIn("透明度组", report["reasons"])
        self.source.roundtrip(lambda *args: None, [(15, 75, 210, 230)]*3)

    def test_isolated_rgb_knockout_multiply_rectangles_are_editable(self):
        from test_pdf_blend import native_regions

        for outer, second in ((1, .5), (.6, .75)):
            self.group_page(knockout=True, colorspace="/DeviceRGB", blend="/Multiply",
                            external=outer, second=second)
        self.source.save()
        with fitz.open(self.source.pdf) as doc:
            for page in doc:
                for word in (False, True):
                    _, paths, images, report = page_objects(page, word=word)
                    self.assertEqual(images, [], report)
                    self.assertEqual(report["composited_regions"], 2)
                    self.assertEqual(report["count"], 0)
                    self.assertEqual(len(paths), 4)
                    with native_regions(paths) as rebuilt:
                        original = page.get_pixmap(dpi=144)
                        restored = rebuilt[0].get_pixmap(dpi=144)
                        for x, y in ((40, 200), (100, 150), (175, 115), (60, 115)):
                            difference = max(abs(a-b) for a, b in zip(
                                original.pixel(x*2, y*2), restored.pixel(x*2, y*2)))
                            self.assertLessEqual(difference, 2, (word, page.number, x, y))

        def check(tool, xml, archive):
            self.assertFalse(any(n.startswith(("word/media/", "ppt/media/")) for n in archive.namelist()))
            self.assertEqual(xml.count(b"<a:custGeom"), 8, tool)
            for value, count in ((50000, 2), (30000, 1), (45000, 1)):
                self.assertEqual(xml.count(f'<a:alpha val="{value}"'.encode()), count, tool)
        self.source.roundtrip(check, [(15, 75, 210, 230)]*2)

    def test_unconfirmed_multiply_alpha_falls_back_without_editability_claim(self):
        from unittest.mock import patch
        from officertools.engine.pdf_backdrop import native_region_colors

        self.group_page(knockout=True, colorspace="/DeviceRGB", blend="/Multiply")
        self.source.save()

        def wrong_alpha(page, paths, checkpoint, **kwargs):
            self.assertTrue(kwargs["verify_fill"])
            paths[0]["fill_opacity"] = .2
            return native_region_colors(page, paths, checkpoint, **kwargs)

        with fitz.open(self.source.pdf) as doc, patch(
                "officertools.engine.pdf_backdrop.native_region_colors", side_effect=wrong_alpha) as sample:
            _, paths, images, report = page_objects(doc[0])
            self.assertEqual(sample.call_count, 1)
            self.assertEqual((len(paths), len(images)), (2, 1))
            self.assertEqual(report, {"scope": "objects", "count": 1, "reasons": ["透明度组"]})

    def test_inner_knockout_modes_preserve_both_alphas_and_native_colors(self):
        from test_pdf_blend import native_regions
        from officertools.engine.pdf_blend import SUPPORTED_MODES

        self.assertEqual(len(SUPPORTED_MODES), 15)
        for mode in SUPPORTED_MODES:
            for outer, second in ((1, .5), (.6, .75)):
                self.group_page(knockout=True, colorspace="/DeviceRGB", blend="/"+mode,
                                external=outer, second=second)
        self.source.save()
        with fitz.open(self.source.pdf) as doc:
            for page in doc:
                mode = SUPPORTED_MODES[page.number//2]
                for word in (False, True):
                    with self.subTest(mode=mode, word=word, page=page.number):
                        _, paths, images, report = page_objects(page, word=word)
                        self.assertEqual(images, [], report)
                        self.assertEqual(report["composited_regions"], 2)
                        self.assertEqual(report["count"], 0)
                        self.assertEqual(len(paths), 4)
                        opacity = sorted(round(path["fill_opacity"], 6) for path in paths[1:3])
                        self.assertEqual(opacity, [.3, .45] if page.number % 2 else [.5, .5])
                        with native_regions(paths) as rebuilt:
                            before = page.get_pixmap(dpi=144)
                            after = rebuilt[0].get_pixmap(dpi=144)
                            for x, y in ((40, 200), (100, 150), (175, 115), (60, 115)):
                                self.assertLessEqual(max(abs(a-b) for a, b in zip(
                                    before.pixel(x*2, y*2), after.pixel(x*2, y*2))), 2)

    def test_screen_and_mixed_modes_with_saved_state_are_editable_after_reopening(self):
        # Page one is the previous Screen fallback, including the bare /G Do.
        source = self.source
        for body in (b"/A gs 1 0 0 rg 20 180 120 100 re f 0 0 1 rg 80 220 120 100 re f",
                     b"/A gs q /B gs .25 .5 .75 rg 20 180 120 100 re f Q .8 .4 .2 rg 80 220 120 100 re f"):
            group = dictionary(S=NameObject("/Transparency"), I=BooleanObject(True),
                               K=BooleanObject(True), CS=NameObject("/DeviceRGB"))
            states = dictionary(A=dictionary(ca=FloatObject(.5), BM=NameObject("/Screen")))
            if b"/B gs" in body:
                states[NameObject("/B")] = dictionary(ca=FloatObject(.75), BM=NameObject("/Hue"))
            form = source.stream(body, dictionary(Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
                BBox=array([20, 180, 200, 320]), Group=group, Resources=dictionary(ExtGState=states)))
            source.page(b"/G Do", {"XObject": dictionary(G=form)})
        source.save()
        with fitz.open(source.pdf) as doc:
            for page in doc:
                for word in (False, True):
                    _, paths, images, report = page_objects(page, word=word)
                    self.assertEqual(len(paths), 4, report)
                    self.assertFalse(images)
                    self.assertEqual(report["count"], 0)
                    self.assertEqual(report["composited_regions"], 2)

        def check(tool, xml, archive):
            self.assertFalse(any(n.startswith(("word/media/", "ppt/media/")) for n in archive.namelist()))
            self.assertEqual(xml.count(b"<a:custGeom"), 8, tool)
            self.assertEqual(xml.count(b'<a:alpha val="50000"'), 3, tool)
            self.assertEqual(xml.count(b'<a:alpha val="75000"'), 1, tool)
        source.roundtrip(check, [(15, 75, 210, 230)]*2)

    def test_inner_multiply_requires_verified_geometry_and_color(self):
        from pypdf.generic import ArrayObject

        source = self.source
        base = b"/A gs 1 0 0 rg 20 180 120 100 re f 0 0 1 rg 80 220 120 100 re f"
        mask = source.stream(b"1 g 20 180 95 140 re f", dictionary(
            Type=NameObject("/XObject"), Subtype=NameObject("/Form"), BBox=array([20, 180, 200, 320]),
            Group=dictionary(S=NameObject("/Transparency"), I=BooleanObject(True),
                             CS=NameObject("/DeviceGray"))))
        variants = [
            (base.replace(b"80 220", b"139.75 220"), {"BM": NameObject("/Screen")}),
            (base, {"BM": ArrayObject([NameObject("/Multiply")])}),
            (base, {"AIS": BooleanObject(True)}),
            (base, {"OP": BooleanObject(True)}),
            (base, {"ca": FloatObject(0)}),
            (base.replace(b"120 100 re f", b"120 100 re B"), {}),
            (base.replace(b"80 220", b"139.75 220"), {}),  # sub-point overlap
            (base + b" /Other Do", {}),
            (base, {"SMask": dictionary(S=NameObject("/Luminosity"), G=mask)}),
            (base, {"BM": ArrayObject([NameObject("/Screen")])}),
            (base, {"BM": NameObject("/Screen"),
                    "SMask": dictionary(S=NameObject("/Luminosity"), G=mask)}),
        ]
        other = source.stream(b"1 0 1 rg 45 185 40 35 re f", dictionary(
            Type=NameObject("/XObject"), Subtype=NameObject("/Form"), BBox=array([20, 180, 200, 320])))
        for body, changes in variants:
            state = {"ca": FloatObject(.5), "BM": NameObject("/Multiply"), **changes}
            group = dictionary(S=NameObject("/Transparency"), I=BooleanObject(True),
                               K=BooleanObject(True), CS=NameObject("/DeviceRGB"))
            form = source.stream(body, dictionary(Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
                BBox=array([20, 180, 200, 320]), Group=group, Resources=dictionary(
                    ExtGState=dictionary(A=dictionary(**state)), XObject=dictionary(Other=other))))
            source.page(b"/G Do", {"XObject": dictionary(G=form)})
        source.save()
        with fitz.open(source.pdf) as doc:
            for page in doc:
                _, paths, images, report = page_objects(page)
                self.assertNotIn("composited_regions", report, page.number)
                self.assertEqual(report["scope"], "objects", page.number)
                self.assertIn("透明度组", report["reasons"], page.number)
                self.assertEqual(len(paths), 2, page.number)
                if page.number != 4:  # Fully transparent objects need no pixels.
                    self.assertEqual(len(images), 1, page.number)

    def test_isolated_gray_and_cmyk_knockout_preserve_sampled_colors(self):
        from test_pdf_blend import native_regions

        for space in ("/DeviceGray", "/DeviceCMYK"):
            for opacity, second in ((1, .7), (.6, .5), (.6, 0)):
                self.group_page(knockout=True, colorspace=space, external=opacity, second=second)
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for page in document:
                _, paths, images, report = page_objects(page)
                self.assertEqual(images, [], report)
                self.assertEqual(report["count"], 0)
                with native_regions(paths) as native:
                    before, after = page.get_pixmap(dpi=144), native[0].get_pixmap(dpi=144)
                    for x, y in ((40, 200), (100, 150), (175, 115), (60, 115), (220, 230)):
                        self.assertLessEqual(max(abs(a-b) for a, b in zip(
                            before.pixel(x*2, y*2), after.pixel(x*2, y*2))), 2)
        self.source.roundtrip(lambda tool, xml, archive: self.assertFalse(any(
            name.startswith(("word/media/", "ppt/media/")) for name in archive.namelist())),
            [(15, 75, 210, 230)]*6)

    def test_gray_cmyk_groups_use_native_in_page_colors_without_images(self):
        from test_pdf_blend import native_regions

        options = []
        for space in ("/DeviceGray", "/DeviceCMYK"):
            for mode in ("/Normal", "/Multiply", "/Hue"):
                for external in (.5, 1):
                    for isolated in (False, True):
                        matrix = ((.8, .15, -.1, .8, 35, 20) if external == .5 else
                                  (1, 0, 0, 1, 0, 0))
                        self.group_page(colorspace=space, blend=mode, external=external,
                                        isolated=isolated, transform=matrix)
                        options.append(matrix)
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for page in document:
                blocks, paths, images, report = page_objects(page)
                self.assertEqual(len(images), 0, (page.number, report))
                self.assertEqual(report["count"], 0)
                self.assertTrue(paths)
                self.assertIn("Editable title", "".join(
                    span["text"] for block in blocks for line in block.get("lines", [])
                    for span in line["spans"]))
                with native_regions(paths) as native:
                    before, after = page.get_pixmap(dpi=144), native[0].get_pixmap(dpi=144)
                    matrix = fitz.Matrix(*options[page.number])
                    for x, y in ((40, 200), (110, 150), (175, 115)):
                        point = fitz.Point(x, 400-y)*matrix
                        px, py = round(point.x*2), round((400-point.y)*2)
                        self.assertLessEqual(max(abs(a-b) for a, b in zip(
                            before.pixel(px, py), after.pixel(px, py))), 4, (page.number, x, y))
        self.source.roundtrip(lambda tool, xml, archive: self.assertFalse(any(
            name.startswith(("word/media/", "ppt/media/")) for name in archive.namelist())),
            [(5, 65, 245, 300)]*len(options))

    def test_isolated_rgb_blends_keep_group_alpha_and_native_office_regions(self):
        from officertools.engine.pdf_blend import BLEND_MODES
        from test_pdf_blend import native_regions

        for mode in BLEND_MODES:
            for external in (1, .5):
                self.group_page(blend="/"+mode, external=external)
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for page in document:
                _, paths, images, report = page_objects(page)
                self.assertEqual(len(images), 0, (page.number, report))
                self.assertEqual(report["count"], 0)
                self.assertTrue(paths)
                with native_regions(paths) as native:
                    before = page.get_pixmap(dpi=144, alpha=True)
                    after = native[0].get_pixmap(dpi=144, alpha=True)
                    for x, y in ((40, 200), (110, 150), (175, 115)):
                        self.assertLessEqual(max(abs(a-b) for a, b in zip(
                            before.pixel(x*2, y*2), after.pixel(x*2, y*2))), 4, (page.number, x, y))

        def check(tool, xml, archive):
            self.assertFalse(any(name.startswith(("word/media/", "ppt/media/"))
                                 for name in archive.namelist()))
        self.source.roundtrip(check, [(15, 75, 210, 230)]*22)

    def test_nonisolated_blends_keep_editable_colors_and_knockout_keeps_appearance(self):
        for options in (dict(isolated=False, blend="/Multiply"),
                        dict(isolated=False, blend="/Screen"),
                        dict(blend="/Hue", colorspace="/DeviceCMYK", knockout=True)):
            self.group_page(**options)
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for index, page in enumerate(document):
                _, paths, images, report = page_objects(page)
                self.assertEqual(len(images), 0 if index < 2 else 1)
                self.assertEqual(report["scope"], "objects")
                if index < 2:
                    self.assertTrue(paths)
                    self.assertEqual(report["count"], 0)

    def test_nonisolated_knockout_keeps_real_backdrop_as_editable_regions(self):
        from test_pdf_blend import native_regions

        for space in ("/DeviceRGB", "/DeviceGray", "/DeviceCMYK"):
            for opacity, second in ((1, .7), (.6, .5), (.6, 0)):
                self.group_page(isolated=False, knockout=True, colorspace=space,
                                external=opacity, second=second)
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for page in document:
                _, paths, images, report = page_objects(page)
                self.assertFalse(images, report)
                self.assertGreater(report["composited_regions"], 0)
                with native_regions(paths) as native:
                    before, after = page.get_pixmap(dpi=144), native[0].get_pixmap(dpi=144)
                    for x, y in ((40, 200), (100, 150), (175, 115), (60, 115), (220, 230)):
                        self.assertLessEqual(max(abs(a-b) for a, b in zip(
                            before.pixel(x*2, y*2), after.pixel(x*2, y*2))), 2)
        self.source.roundtrip(lambda tool, xml, archive: self.assertFalse(any(
            name.startswith(("word/media/", "ppt/media/")) for name in archive.namelist())),
            [(15, 75, 210, 230)]*9)

    def test_nested_blend_groups_keep_parent_alpha_affine_clip_and_holes(self):
        from test_pdf_blend import native_regions

        source = self.source
        blend = source.writer._add_object(dictionary(ca=FloatObject(.4), BM=NameObject("/SoftLight")))
        alpha = source.writer._add_object(dictionary(ca=FloatObject(.6)))
        group = dictionary(S=NameObject("/Transparency"), I=BooleanObject(True))
        leaf = source.stream(
            b"20 180 180 120 re 80 210 50 35 re W* n "
            b"/A gs .2 .5 .8 rg 20 180 130 100 re f .9 .3 .4 rg 65 205 140 100 re f",
            dictionary(Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
                       BBox=array([20, 180, 205, 305]), Group=group,
                       Resources=dictionary(ExtGState=dictionary(A=blend))))
        for isolation in (None, False, True):
            fields = dictionary(Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
                                BBox=array([15, 175, 220, 310]),
                                Resources=dictionary(ExtGState=dictionary(A=alpha),
                                                     XObject=dictionary(G=leaf)))
            if isolation is not None:
                fields[NameObject("/Group")] = dictionary(
                    S=NameObject("/Transparency"), I=BooleanObject(isolation))
            parent = source.stream(
                b"/A gs .3 .6 .1 rg 30 190 170 100 re f /G Do "
                b".5 .2 .7 rg 100 200 70 80 re f", fields)
            for matrix in ((1, 0, 0, 1, 0, 0), (.8, .15, -.1, .8, 35, 20)):
                source.page(("q "+" ".join(map(str, matrix))+" cm /A gs /G Do Q").encode(),
                            {"ExtGState": dictionary(A=alpha), "XObject": dictionary(G=parent)})
        source.save()
        with fitz.open(source.pdf) as document:
            for page in document:
                _, paths, images, report = page_objects(page)
                self.assertEqual(len(images), 0, (page.number, report))
                with native_regions(paths) as native:
                    before, after = page.get_pixmap(dpi=144), native[0].get_pixmap(dpi=144)
                    # Interior samples cover background, each paint, overlap
                    # and the clipping hole, for both affine transforms.
                    matrix = fitz.Matrix(1, 0, 0, 1, 0, 0) if page.number % 2 == 0 else fitz.Matrix(
                        .8, .15, -.1, .8, 35, 20)
                    for x, y in ((25, 185), (40, 230), (100, 230), (145, 240), (180, 285)):
                        point = fitz.Point(x, y)*matrix
                        px, py = round(point.x*2), round((400-point.y)*2)
                        self.assertLessEqual(max(abs(a-b) for a, b in zip(
                            before.pixel(px, py), after.pixel(px, py))), 4, (page.number, x, y))
        source.roundtrip(lambda tool, xml, archive: self.assertFalse(any(
            name.startswith(("word/media/", "ppt/media/")) for name in archive.namelist())),
            [(5, 65, 245, 300)]*6)

    def test_isolated_blend_source_verifies_cmyk_and_rejects_special_paints(self):
        source = self.source
        group = dictionary(S=NameObject("/Transparency"), I=BooleanObject(True))
        transfer = dictionary(FunctionType=NumberObject(2), Domain=array([0, 1]),
                              C0=array([0]), C1=array([1]), N=NumberObject(2))
        for extra, gs in (
                (b"BT /F 20 Tf 30 220 Td (Visible text) Tj ET", {}),
                (b"0 1 0 0 k 30 200 120 60 re f", {}),
                (b"/DeviceCMYK cs 0 1 0 0 sc 30 200 120 60 re f", {}),
                (b"", {"TR": transfer}), (b"", {"OP": BooleanObject(True)}),
                (b"", {"AIS": BooleanObject(True)})):
            blend = source.writer._add_object(dictionary(ca=FloatObject(.5), BM=NameObject("/Multiply"), **gs))
            form = source.stream(b"/A gs 1 0 0 rg 20 180 120 100 re f "
                                 b"0 0 1 rg 80 220 120 100 re f "+extra,
                                 dictionary(Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
                                            BBox=array([20, 180, 200, 320]), Group=group,
                                            Resources=dictionary(Font=dictionary(F=source.font),
                                                                 ExtGState=dictionary(A=blend))))
            source.page(b"/G Do", {"XObject": dictionary(G=form)})
        # A non-isolated child needs its parent's real internal backdrop.
        # Native in-page color samples handle it without borrowing isolation.
        blend = source.writer._add_object(dictionary(BM=NameObject("/Multiply")))
        child = source.stream(b"/A gs 0 0 1 rg 80 220 120 100 re f", dictionary(
            Type=NameObject("/XObject"), Subtype=NameObject("/Form"), BBox=array([20, 180, 200, 320]),
            Group=dictionary(S=NameObject("/Transparency"), I=BooleanObject(False)),
            Resources=dictionary(ExtGState=dictionary(A=blend))))
        parent = source.stream(b"1 0 0 rg 20 180 120 100 re f /G Do", dictionary(
            Type=NameObject("/XObject"), Subtype=NameObject("/Form"), BBox=array([20, 180, 200, 320]),
            Group=group, Resources=dictionary(XObject=dictionary(G=child))))
        source.page(b"/G Do", {"XObject": dictionary(G=parent)})
        source.save()
        with fitz.open(source.pdf) as document:
            for page in document:
                _, paths, images, report = page_objects(page)
                editable = page.number in (1, 2, 6)
                self.assertEqual(len(images), 0 if editable else 1, (page.number, report))
                self.assertEqual(report["scope"], "objects")
                if editable:
                    self.assertEqual(report["count"], 0)
                    from test_pdf_blend import native_regions
                    with native_regions(paths) as native:
                        before, after = page.get_pixmap(dpi=144), native[0].get_pixmap(dpi=144)
                        for x, y in ((40, 200), (110, 150), (175, 115), (60, 170), (130, 170)):
                            self.assertLessEqual(max(abs(a-b) for a, b in zip(
                                before.pixel(x*2, y*2), after.pixel(x*2, y*2))), 4)

    def test_nested_normal_groups_keep_affine_clip_and_axial_shading(self):
        source = self.source
        shade = source.writer._add_object(dictionary(
            ShadingType=NumberObject(2), ColorSpace=NameObject("/DeviceRGB"),
            Coords=array([20, 180, 200, 180]),
            Function=dictionary(FunctionType=NumberObject(2), Domain=array([0, 1]),
                                C0=array([1, 0, 0]), C1=array([0, 0, 1]), N=NumberObject(1)),
            Extend=array([0, 0])))
        group = dictionary(S=NameObject("/Transparency"), I=BooleanObject(True))
        leaf = source.stream(b"20 180 180 120 re W n /Sh sh",
                             dictionary(Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
                                        BBox=array([20, 180, 200, 300]), Group=group,
                                        Resources=dictionary(Shading=dictionary(Sh=shade))))
        parent = source.stream(b"/G Do", dictionary(
            Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
            BBox=array([20, 180, 200, 300]), Group=group,
            Resources=dictionary(XObject=dictionary(G=leaf))))
        for matrix in ((1, 0, 0, 1, 0, 0), (.8, .15, -.1, .8, 35, 20)):
            source.page(("q "+" ".join(map(str, matrix))+" cm /G Do Q").encode(),
                        {"XObject": dictionary(G=parent)})
        source.save()
        with fitz.open(source.pdf) as document:
            for page in document:
                _, paths, images, report = page_objects(page)
                self.assertEqual(len(images), 0)
                self.assertEqual(report, {})
                self.assertEqual(len(paths), 3)
                self.assertIn("gradient", paths[1])
        source.roundtrip(lambda *args: None, [(15, 75, 235, 265)]*2)

    def alpha_page(self, content, *, nested=False, transform=None, isolated=True):
        source = self.source
        alpha = source.writer._add_object(dictionary(ca=FloatObject(.5), CA=FloatObject(.75)))
        outer = source.writer._add_object(dictionary(ca=FloatObject(.5), CA=FloatObject(.1)))
        group = dictionary(S=NameObject("/Transparency"), I=BooleanObject(isolated), K=BooleanObject(False))
        form = source.stream(b"/A gs "+content, dictionary(
            Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
            BBox=array([10, 160, 275, 320]), Group=group,
            Resources=dictionary(Font=dictionary(F=source.font), ExtGState=dictionary(A=alpha))))
        if nested:
            form = source.stream(b"/A gs /G Do", dictionary(
                Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
                BBox=array([10, 160, 275, 320]), Group=group,
                Resources=dictionary(ExtGState=dictionary(A=outer), XObject=dictionary(G=form))))
        matrix = b"" if transform is None else (" ".join(map(str, transform))+" cm ").encode()
        source.page(b"q "+matrix+b"/A gs /G Do Q",
                    {"ExtGState": dictionary(A=outer), "XObject": dictionary(G=form)})

    def test_single_and_disjoint_alpha_group_paths_keep_native_geometry(self):
        fill = b"1 0 0 rg 20 180 120 100 re f"
        for content, options in (
                (fill, {}),
                (fill+b" 0 0 1 rg 160 180 100 100 re f", {}),
                (b"1 0 0 RG 8 w 20 180 m 180 300 l S", {}),
                (b"1 0 0 rg 20 180 180 120 re 80 220 60 40 re f*", {}),
                (fill, {"nested": True}),
                (fill, {"transform": (.8, .15, -.1, .8, 35, 20)}),
                (fill, {"isolated": False})):
            self.alpha_page(content, **options)
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for index, page in enumerate(document):
                _, paths, images, report = page_objects(page)
                self.assertEqual(len(images), 0, (index, report))
                self.assertEqual(report.get("count", 0), 0, index)
                middle = paths[1:-1]
                self.assertTrue(middle, index)
                for path in middle:
                    opacity = path["stroke_opacity"] if path["type"] == "s" else path["fill_opacity"]
                    self.assertAlmostEqual(opacity, .375 if index == 2 else .125 if index == 4 else .25)
        def check(tool, xml, archive):
            self.assertFalse(any(name.startswith(("word/media/", "ppt/media/"))
                                 for name in archive.namelist()))
            self.assertIn(b'<a:alpha val="25000"', xml)
            self.assertIn(b'<a:alpha val="12500"', xml)
        self.source.roundtrip(check, [(10, 65, 275, 265)]*7)

    def test_alpha_group_clipped_text_keeps_appearance(self):
        self.alpha_page(b"BT /F 70 Tf 7 Tr 20 200 Td (Clip) Tj ET "
                        b"1 0 0 rg 20 180 180 120 re f")
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for page in document:
                _, _, images, report = page_objects(page)
                self.assertEqual(len(images), 1, report)
                self.assertEqual(report["count"], 1, report)
        self.source.roundtrip(lambda *args: None, [(5, 65, 220, 240)])

    def test_overlapping_alpha_groups_keep_disjoint_composed_vector_regions(self):
        from officertools.engine.pdf_path_geometry import filled, integers, intersect
        from officertools.engine.pdf_shapes import path_commands
        import pyclipper

        fill = b"1 0 0 rg 20 180 120 100 re f 0 0 1 rg 80 220 120 100 re f"
        for content, options in (
                (fill, {}), (fill, {"isolated": False}), (fill, {"nested": True}),
                (fill, {"transform": (.8, .15, -.1, .8, 35, 20)}),
                (b"1 0 0 rg 20 180 180 120 re 80 220 60 40 re f* "
                 b"0 0 1 rg 50 200 140 80 re f", {}),
                (b"1 0 0 rg 0 0 1 RG 20 w 20 180 120 100 re B", {}),
                (fill+b" .8 .3 .5 rg 40 210 140 80 re f", {})):
            self.alpha_page(content, **options)
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for index, page in enumerate(document):
                with self.subTest(page=index):
                    _, paths, images, report = page_objects(page)
                    self.assertEqual(len(images), 0, report)
                    self.assertEqual(report.get("count", 0), 0)
                    regions = paths[1:-1]
                    self.assertTrue(regions)
                    polygons = [filled(path_commands(path)) for path in regions]
                    for i, first in enumerate(polygons):
                        for second in polygons[i+1:]:
                            overlap = intersect(first, [second])
                            self.assertLessEqual(abs(sum(pyclipper.Area(p) for p in overlap)), 1)
                    pix = page.get_pixmap(dpi=144)
                    for x, y in ((40, 200), (110, 150), (175, 115)):
                        point = integers([fitz.Point(x, y)])[0]
                        inside = [path for path, contours in zip(regions, polygons)
                                  if sum((1 if pyclipper.Orientation(contour) else -1)
                                         for contour in contours
                                         if pyclipper.PointInPolygon(point, contour))]
                        self.assertLessEqual(len(inside), 1)
                        color = ((0, 1, 0) if not inside else tuple(
                            value*inside[0]["fill_opacity"] + backdrop*(1-inside[0]["fill_opacity"])
                            for value, backdrop in zip(inside[0]["fill"], (0, 1, 0))))
                        self.assertLessEqual(max(abs(a*255-b) for a, b in zip(
                            color, pix.pixel(x*2, y*2))), 4, (index, x, y))
                    if index in (0, 1, 2):
                        mixed = next(path for path in regions if path["fill"][0] > 0
                                     and path["fill"][2] > 0)
                        self.assertAlmostEqual(mixed["fill"][0], 1/3)
                        self.assertAlmostEqual(mixed["fill"][2], 2/3)
                        self.assertAlmostEqual(mixed["fill_opacity"], .1875 if index == 2 else .375)
        def check(tool, xml, archive):
            self.assertFalse(any(name.startswith(("word/media/", "ppt/media/"))
                                 for name in archive.namelist()))
        self.source.roundtrip(check, [(5, 65, 260, 265)]*7)

    def test_many_crossing_paths_keep_bounded_local_appearance(self):
        vertical = [f"20 {180+i*7} 200 3 re f" for i in range(17)]
        horizontal = [f"{20+i*11} 180 3 120 re f" for i in range(17)]
        self.alpha_page(("1 0 0 rg "+" ".join(vertical)+" 0 0 1 rg "+
                         " ".join(horizontal)).encode())
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            _, paths, images, report = page_objects(document[0])
            self.assertEqual(len(paths), 2, report)
            self.assertEqual(len(images), 1, report)
            self.assertEqual(report["scope"], "objects")
        self.source.roundtrip(lambda *args: None, [(5, 65, 260, 265)])


if __name__ == "__main__":
    unittest.main()
