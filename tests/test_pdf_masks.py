"""Native soft-mask fills, checked against real PDF and Office rendering."""
import unittest

import fitz
from pypdf.generic import BooleanObject, FloatObject, NameObject, NumberObject

import test_pdf_layers as fixtures
from test_pdf_layers import array, dictionary
from officertools.engine.pdf_layers import PaintTree, page_objects


class PdfMaskTests(unittest.TestCase):
    def setUp(self):
        self.source = fixtures.PdfLayerTests()
        self.source.setUp()

    def tearDown(self):
        self.source.tearDown()

    def mask_page(self, *, mode="/Luminosity", matrix=None, after=None, mask_matrix=None,
                  exponent=1, mask_alpha=1, source_alpha=1, transfer=None,
                  colorspace="/DeviceGray", shade_colorspace="/DeviceGray", colors=None,
                  multiple=False, knockout=False, backdrop=None,
                  mask_path=b"20 180 180 120 re f",
                  source_path=b"20 180 180 120 re f"):
        source = self.source
        group = dictionary(S=NameObject("/Transparency"), CS=NameObject(colorspace),
                           I=BooleanObject(True), K=BooleanObject(knockout))
        alpha = source.writer._add_object(dictionary(ca=FloatObject(mask_alpha)))
        if mode == "/Luminosity":
            first, last = colors or ([0], [1])
            shade = source.writer._add_object(dictionary(
                ShadingType=NumberObject(2), ColorSpace=NameObject(shade_colorspace),
                Coords=array([20, 0, 200, 0]),
                Function=dictionary(FunctionType=NumberObject(2), Domain=array([0, 1]),
                                    C0=array(first), C1=array(last), N=FloatObject(exponent)),
                Extend=fixtures.ArrayObject([BooleanObject(True), BooleanObject(True)])))
            content = b"/A gs /Sh sh"
            resources = dictionary(Shading=dictionary(Sh=shade), ExtGState=dictionary(A=alpha))
        else:
            content = b"/A gs 1 g "+mask_path
            resources = dictionary(ExtGState=dictionary(A=alpha))
        if multiple:
            content += b" 1 g 70 190 60 80 re f"
        fields = dictionary(Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
                            BBox=array([20, 180, 200, 300]), Group=group, Resources=resources)
        if mask_matrix:
            fields[NameObject("/Matrix")] = array(mask_matrix)
        mask = dictionary(S=NameObject(mode), G=source.stream(content, fields))
        if backdrop is not None:
            mask[NameObject("/BC")] = array(backdrop)
        if transfer:
            mask[NameObject("/TR")] = transfer
        gs = source.writer._add_object(dictionary(SMask=mask, ca=FloatObject(source_alpha)))
        transform = lambda values: b"" if values is None else (" ".join(map(str, values))+" cm ").encode()
        source.page(b"q "+transform(matrix)+b"/GS gs "+transform(after)+
                    b"1 0 0 rg "+source_path+b" Q", {"ExtGState": dictionary(GS=gs)})

    def test_axial_luminosity_and_constant_alpha_masks_remain_editable(self):
        for options in (dict(), dict(exponent=2), dict(mask_alpha=.6),
                        dict(mode="/Alpha", mask_alpha=.5), dict(source_alpha=.4)):
            self.mask_page(**options)
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for index, page in enumerate(document):
                blocks, paths, images, report = page_objects(page)
                self.assertEqual(len(images), 0, (index, report))
                self.assertEqual(report.get("count", 0), 0, index)
                self.assertEqual(len(paths), 3, index)
                self.assertIn("Editable title", "".join(
                    span["text"] for block in blocks for line in block.get("lines", [])
                    for span in line["spans"]))
                masked = paths[1]
                if index != 3:
                    self.assertIn("opacities", masked["gradient"])
                    self.assertLess(min(masked["gradient"]["opacities"]), .01)
                    self.assertGreater(max(masked["gradient"]["opacities"]), .15 if index == 4 else .39)
                    if index == 4:
                        self.assertAlmostEqual(max(masked["gradient"]["opacities"]), .16)
                else:
                    self.assertAlmostEqual(masked["fill_opacity"], 127/255)

        def check(tool, xml, archive):
            self.assertFalse(any(name.startswith(("word/media/", "ppt/media/"))
                                 for name in archive.namelist()))
            self.assertIn(b"a:gradFill", xml)
            self.assertIn(b'<a:alpha val="0"', xml)
        self.source.roundtrip(check, [(15, 75, 210, 230)]*5)

    def solid_mask(self, mode, first, second, *, colors=(1, 1), right=80, extra=b"", alpha=1):
        source = self.source
        group = dictionary(S=NameObject("/Transparency"), CS=NameObject("/DeviceGray"),
                           I=BooleanObject(True))
        states = dictionary(A=dictionary(ca=FloatObject(first)), B=dictionary(ca=FloatObject(second)))
        body = (f"/A gs {colors[0]} g 20 180 120 100 re f "
                f"/B gs {colors[1]} g {right} 220 120 100 re f").encode()
        form = source.stream(body+extra, dictionary(Type=NameObject("/XObject"), Subtype=NameObject("/Form"),
            BBox=array([20, 180, 200, 320]), Group=group, Resources=dictionary(ExtGState=states)))
        mask = dictionary(S=NameObject(mode), G=form)
        state = dictionary(SMask=mask, ca=FloatObject(alpha))
        source.page(b"q /M gs 1 0 0 rg 20 180 180 140 re f Q", {"ExtGState": dictionary(M=state)})

    def test_overlapping_rectangular_soft_masks_keep_editable_alpha_regions(self):
        for mode, colors in (("/Alpha", (0, .25)), ("/Luminosity", (1, 1))):
            for a, b in ((.5, .5), (.5, .75), (.8, .4), (.5, 1)):
                self.solid_mask(mode, a, b, colors=colors)
        self.source.save()
        expected = ([127, 191], [127, 191, 223], [102, 204, 224], [127, 255])
        with fitz.open(self.source.pdf) as document:
            for page in document:
                for word in (False, True):
                    _, paths, images, report = page_objects(page, word=word)
                    self.assertEqual(images, [], (page.number, report))
                    self.assertEqual(report["count"], 0)
                    opacity = sorted(round(item["fill_opacity"]*255) for item in paths[1:-1])
                    self.assertEqual(opacity, expected[page.number % 4])

        def check(tool, xml, archive):
            self.assertFalse(any(n.startswith(("word/media/", "ppt/media/")) for n in archive.namelist()))
            self.assertEqual(xml.count(b"<a:custGeom"), 36, tool)
        self.source.roundtrip(check, [(15, 75, 210, 230)]*8)

    def test_unverified_multiple_masks_stay_local(self):
        self.solid_mask("/Luminosity", .5, .5, colors=(.3, 1))
        self.solid_mask("/Alpha", .5, .75, right=139.75)
        self.solid_mask("/Alpha", .5, .5, extra=b" 0 g 30 190 50 80 re S")
        self.solid_mask("/Alpha", .5, .5, alpha=.3)
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for page in document:
                _, paths, images, report = page_objects(page)
                self.assertEqual(len(images), 1, page.number)
                self.assertEqual(len(paths), 2, page.number)
                self.assertEqual(report["count"], 1)
                self.assertEqual(report["scope"], "objects")

    def test_mask_ctm_is_captured_at_gs_and_keeps_form_matrix_and_source_clip(self):
        for options in (
                dict(matrix=(.8, .15, -.1, .8, 35, 20)),
                dict(after=(.8, .15, -.1, .8, 35, 20)),
                dict(mask_matrix=(.8, .15, -.1, .8, 35, 20)),
                dict(matrix=(-.8, .15, -.1, .8, 250, 20))):
            self.mask_page(**options)
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for page in document:
                _, paths, images, report = page_objects(page)
                self.assertEqual(len(images), 0, report)
                self.assertEqual(len(paths), 3)
                self.assertIn("gradient", paths[1])
        self.source.roundtrip(lambda *args: None, [(10, 65, 250, 280)]*4)

    def test_complex_transfer_knockout_and_colorspace_masks_keep_local_appearance(self):
        transfer = dictionary(FunctionType=NumberObject(2), Domain=array([0, 1]),
                              C0=array([1]), C1=array([0]), N=NumberObject(1))
        for options in (dict(transfer=transfer, source_path=b"10 170 200 140 re f"), dict(knockout=True),
                        dict(colorspace="/DeviceCMYK"), dict(multiple=True),
                        dict(source_path=b"0 0 1 RG 20 w 20 180 180 120 re B")):
            self.mask_page(**options)
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for page in document:
                _, paths, images, report = page_objects(page)
                self.assertEqual(len(paths), 2, report)
                self.assertEqual(len(images), 1, report)
                self.assertEqual(report["scope"], "objects")
        self.source.roundtrip(lambda *args: None, [(5, 65, 215, 235)]*5)

    def test_color_luminosity_converts_source_lookup_to_gray_before_interpolation(self):
        square = dictionary(FunctionType=NumberObject(2), Domain=array([0, 1]),
                            C0=array([0]), C1=array([1]), N=NumberObject(2))
        rgb = dict(shade_colorspace="/DeviceRGB", colors=([1, 0, 0], [0, 1, 0]))
        cmyk = dict(shade_colorspace="/DeviceCMYK", colors=([1, 0, 0, 0], [0, 1, 0, .4]))
        options = (
            dict(colorspace="/DeviceRGB"),
            rgb,
            dict(rgb, colorspace="/DeviceRGB"),
            dict(rgb, mask_alpha=.6, source_alpha=.7),
            dict(rgb, transfer=square, matrix=(.8, .15, -.1, .8, 35, 20)),
            cmyk,
            dict(cmyk, colorspace="/DeviceRGB", exponent=2, transfer=square),
        )
        for values in options:
            self.mask_page(**values)
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for index, page in enumerate(document):
                with self.subTest(page=index):
                    _, paths, images, report = page_objects(page)
                    self.assertEqual(len(images), 0, report)
                    self.assertEqual(len(paths), 3)
                    item = paths[1]
                    self.assertIn("opacities", item["gradient"])
                    if options[index].get("matrix"):
                        continue
                    # Use the independent PDF renderer's final mask alpha,
                    # rather than reproducing the implementation's formula.
                    with PaintTree(page).isolated(2) as original:
                        pixels = original[0].get_pixmap(dpi=144, alpha=True)
                    gradient = item["gradient"]
                    for x in (40, 65, 110, 155, 195):
                        position = (x-item["rect"].x0)/item["rect"].width
                        stops = gradient["stops"]
                        pair = next(i for i in range(len(stops)-1)
                                    if stops[i][0] <= position <= stops[i+1][0])
                        a, b = stops[pair][0], stops[pair+1][0]
                        low, high = gradient["opacities"][pair:pair+2]
                        alpha = low+(high-low)*(position-a)/(b-a)
                        self.assertLessEqual(abs(pixels.pixel(x*2, 300)[-1] -
                                                 alpha*255), 4, (index, x))
        self.source.roundtrip(lambda *args: None, [(10, 65, 250, 280)]*len(options))

    def test_mask_holes_stroke_outline_and_empty_intersection_keep_geometry(self):
        for path in (
                b"20 180 180 120 re 80 220 60 40 re f*",
                b"0 0 1 RG 8 w 30 190 m 190 290 l S",
                b"220 230 40 30 re f"):
            self.mask_page(source_path=path)
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for index, page in enumerate(document):
                _, paths, images, report = page_objects(page)
                self.assertEqual(len(images), 0, (index, report))
                self.assertEqual(len(paths), 2 if index == 2 else 3)
                if index == 1:
                    self.assertEqual(paths[1]["fill"], (0, 0, 1))
            self.assertEqual(document[0].get_pixmap().pixel(110, 160), (0, 255, 0))
        self.source.roundtrip(lambda *args: None, [(15, 75, 275, 235)]*3)

    def test_smooth_transfer_functions_preserve_native_alpha_and_editable_fills(self):
        square = dictionary(FunctionType=NumberObject(2), Domain=array([0, 1]),
                            C0=array([0]), C1=array([1]), N=NumberObject(2))
        sampled = self.source.stream(
            bytes([0, 64, 255]), dictionary(FunctionType=NumberObject(0), Domain=array([0, 1]),
                                           Range=array([0, 1]), Size=fixtures.ArrayObject([NumberObject(3)]),
                                           BitsPerSample=NumberObject(8)))
        stitched = dictionary(FunctionType=NumberObject(3), Domain=array([0, 1]),
                              Functions=fixtures.ArrayObject([
                                  dictionary(FunctionType=NumberObject(2), Domain=array([0, 1]),
                                             C0=array([0]), C1=array([.25]), N=NumberObject(1)),
                                  dictionary(FunctionType=NumberObject(2), Domain=array([0, 1]),
                                             C0=array([.25]), C1=array([1]), N=NumberObject(1))]),
                              Bounds=array([.5]), Encode=array([0, 1, 0, 1]))
        calculator = self.source.stream(
            b"{ dup mul }", dictionary(FunctionType=NumberObject(4),
                                       Domain=array([0, 1]), Range=array([0, 1])))
        options = (dict(transfer=square), dict(transfer=sampled), dict(transfer=stitched),
                   dict(transfer=calculator), dict(transfer=square, mask_alpha=.6),
                   dict(transfer=square, source_alpha=.7),
                   dict(transfer=square, mode="/Alpha", mask_alpha=.6),
                   dict(transfer=square, mode="/Alpha", mask_alpha=.6, source_alpha=.7),
                   dict(transfer=square, matrix=(.8, .15, -.1, .8, 35, 20)),
                   dict(transfer=square, after=(.8, .15, -.1, .8, 35, 20)),
                   dict(transfer=square, mask_matrix=(.8, .15, -.1, .8, 35, 20)),
                   dict(transfer=square, source_path=b"20 180 180 120 re 80 220 60 40 re f*"),
                   dict(transfer=square, source_path=b"0 0 1 RG 8 w 30 190 m 190 290 l S"))
        for values in options:
            self.mask_page(**values)
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for index, page in enumerate(document):
                with self.subTest(page=index):
                    _, paths, images, report = page_objects(page)
                    self.assertEqual(len(images), 0, report)
                    self.assertEqual(len(paths), 3)
                    item = paths[1]
                    tree = PaintTree(page)
                    with tree.isolated(2) as original:
                        pix = original[0].get_pixmap(dpi=144, alpha=True)
                    if options[index].get("mode") == "/Alpha":
                        self.assertNotIn("gradient", item)
                        self.assertLessEqual(abs(pix.pixel(220, 300)[-1] -
                                                 item["fill_opacity"]*255), 4)
                    elif index < 8:
                        gradient = item["gradient"]
                        for x in (40, 65, 110, 155, 195):
                            position = (x-item["rect"].x0)/item["rect"].width
                            stops = gradient["stops"]
                            pair = next(i for i in range(len(stops)-1)
                                        if stops[i][0] <= position <= stops[i+1][0])
                            a, b = stops[pair][0], stops[pair+1][0]
                            low, high = gradient["opacities"][pair:pair+2]
                            alpha = low+(high-low)*(position-a)/(b-a)
                            self.assertLessEqual(abs(pix.pixel(x*2, 300)[-1] -
                                                     alpha*255), 4, (index, x))
        self.source.roundtrip(lambda *args: None, [(10, 65, 250, 280)]*len(options))

    def test_transfer_with_external_source_or_large_jumps_keeps_local_appearance(self):
        step = self.source.stream(
            b"{ .5 lt { 0 } { 1 } ifelse }",
            dictionary(FunctionType=NumberObject(4), Domain=array([0, 1]), Range=array([0, 1])))
        reverse = dictionary(FunctionType=NumberObject(2), Domain=array([0, 1]),
                             C0=array([1]), C1=array([0]), N=NumberObject(1))
        square = dictionary(FunctionType=NumberObject(2), Domain=array([0, 1]),
                            C0=array([0]), C1=array([1]), N=NumberObject(2))
        for options in (dict(transfer=step),
                        dict(transfer=reverse, source_path=b"10 170 200 140 re f"),
                        dict(transfer=square, exponent=8)):
            self.mask_page(**options)
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for page in document:
                _, paths, images, report = page_objects(page)
                self.assertEqual(len(paths), 2, report)
                self.assertEqual(len(images), 1, report)
                self.assertEqual(report["scope"], "objects")
        self.source.roundtrip(lambda *args: None, [(5, 65, 215, 235)]*3)

    def test_nonzero_transfer_background_is_editable_only_for_contained_source_geometry(self):
        reverse = dictionary(FunctionType=NumberObject(2), Domain=array([0, 1]),
                             C0=array([1]), C1=array([0]), N=NumberObject(1))
        raised = dictionary(FunctionType=NumberObject(2), Domain=array([0, 1]),
                            C0=array([.2]), C1=array([.8]), N=NumberObject(1))
        options = (dict(transfer=reverse), dict(transfer=raised, mask_alpha=.6, source_alpha=.7),
                   dict(transfer=reverse, mode="/Alpha", mask_alpha=.6, backdrop=[1]),
                   dict(mode="/Alpha", mask_alpha=.6, backdrop=[1]),
                   dict(transfer=reverse, source_path=b"0 0 1 RG 8 w 30 190 m 190 290 l S"),
                   dict(transfer=reverse, source_path=b"20 180 180 120 re 80 220 60 40 re f*"),
                   # The centerline is inside; its eight-point outline is not.
                   dict(transfer=reverse, source_path=b"0 0 1 RG 8 w 20 180 m 200 300 l S"),
                   # Both bounding boxes are contained, but the actual mask
                   # has an empty hole occupied by the source paint.
                   dict(transfer=reverse, mode="/Alpha",
                        mask_path=b"20 180 180 120 re 80 220 60 40 re f*",
                        source_path=b"80 220 60 40 re f"))
        for values in options:
            self.mask_page(**values)
        self.source.save()
        with fitz.open(self.source.pdf) as document:
            for index, page in enumerate(document):
                with self.subTest(page=index):
                    _, paths, images, report = page_objects(page)
                    if index >= 6:
                        self.assertEqual(len(images), 1, report)
                        self.assertEqual(len(paths), 2)
                        continue
                    self.assertEqual(len(images), 0, report)
                    self.assertEqual(len(paths), 3)
                    item = paths[1]
                    with PaintTree(page).isolated(2) as original:
                        pixels = original[0].get_pixmap(dpi=144, alpha=True)
                    if index in (2, 3):
                        self.assertLessEqual(abs(pixels.pixel(220, 300)[-1] -
                                                 item["fill_opacity"]*255), 4)
                    elif index < 2:
                        gradient = item["gradient"]
                        for x in (40, 65, 110, 155, 195):
                            position = (x-item["rect"].x0)/item["rect"].width
                            stops = gradient["stops"]
                            pair = next(i for i in range(len(stops)-1)
                                        if stops[i][0] <= position <= stops[i+1][0])
                            a, b = stops[pair][0], stops[pair+1][0]
                            low, high = gradient["opacities"][pair:pair+2]
                            alpha = low+(high-low)*(position-a)/(b-a)
                            self.assertLessEqual(abs(pixels.pixel(x*2, 300)[-1] - alpha*255), 4)

        def check(tool, xml, archive):
            # Only the last two pages need images; titles and other
            # page objects remain editable in both Office formats.
            self.assertEqual(len([name for name in archive.namelist()
                                  if name.startswith(("word/media/", "ppt/media/"))]), 2)
            self.assertIn(b"a:gradFill", xml)
        self.source.roundtrip(check, [(5, 65, 215, 235)]*len(options))


if __name__ == "__main__":
    unittest.main()
