"""Pixel references are clipped unions of original AddRect arguments."""
import hashlib
import json
import unittest
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

from officertools.engine.slideshow_effects import preview_frame
from officertools.engine.slideshow_rules import geometry


def region_records(fixture):
    return json.loads((Path(__file__).parent /
                       "fixtures" / fixture).read_text())["records"]


class SlideshowBlindTests(unittest.TestCase):
    fixture = "slideshow_original_blinds.json"

    def test_pixels_match_original_region_rectangles_including_empty_regions(self):
        for row in region_records(self.fixture):
            width, height = row["size"]
            before = Image.new("RGB", (width, height))
            after = Image.new("RGB", before.size)
            before.putdata([((x*17+y*11)%256, (x*3+y*19)%256, (x*13+y*7)%256)
                            for y in range(height) for x in range(width)])
            after.putdata([((x*7+y*23+41)%256, (x*29+y*5+89)%256, (x*11+y*31+173)%256)
                           for y in range(height) for x in range(width)])
            reference = after.copy() if row["progress"] == 100 else before.copy()
            for left, top, right, bottom in row["rectangles"]:
                box = max(0, left), max(0, top), min(width, right), min(height, bottom)
                if box[0] < box[2] and box[1] < box[3]:
                    reference.paste(after.crop(box), box[:2])
            with self.subTest(effect=row["effect"], size=row["size"], progress=row["progress"]):
                self.assertEqual(hashlib.sha256(reference.tobytes()).hexdigest(), row["sha256"])
                actual = preview_frame(before, after, row["effect"], row["progress"]/100)
                self.assertEqual(actual.tobytes(), reference.tobytes())

    def test_rectangles_match_original_loop_order_and_integer_boundaries(self):
        for row in region_records(self.fixture):
            if not 0 < row["progress"] < 100:
                continue
            with self.subTest(effect=row["effect"], size=row["size"], progress=row["progress"]):
                values = geometry(row["effect"], *row["size"], row["progress"]/100)
                self.assertEqual((values["x"], values["y"]),
                                 (row["original_x"], row["original_y"]))
                self.assertEqual(values["copies"],
                                 tuple(tuple(rectangle) + (0, 0) for rectangle in row["rectangles"]))


class SlideshowRectangularTests(SlideshowBlindTests):
    fixture = "slideshow_original_rectangular.json"


class SlideshowBarTests(SlideshowBlindTests):
    fixture = "slideshow_original_bars.json"


class SlideshowIntersectionTests(SlideshowBlindTests):
    fixture = "slideshow_original_intersection.json"

    def test_original_two_region_masks_require_intersection(self):
        distinguishes_union = False
        for row in region_records(self.fixture):
            if not 0 < row["progress"] < 100:
                continue
            masks = []
            self.assertEqual([region["handle"] for region in row["regions_created"]],
                             [0x200b000, 0x200b004])
            for region in row["regions_created"]:
                mask = Image.new("L", tuple(row["size"]))
                draw = ImageDraw.Draw(mask)
                for left, top, right, bottom in region["rectangles"]:
                    if left < right and top < bottom:
                        draw.rectangle((left, top, right-1, bottom-1), fill=255)
                masks.append(mask)
            intersection = ImageChops.multiply(*masks)
            union = ImageChops.lighter(*masks)
            combined = Image.new("L", tuple(row["size"]))
            draw = ImageDraw.Draw(combined)
            for left, top, right, bottom in row["rectangles"]:
                draw.rectangle((left, top, right-1, bottom-1), fill=255)
            self.assertEqual(intersection.tobytes(), combined.tobytes(), (row["size"], row["progress"]))
            distinguishes_union |= union.tobytes() != intersection.tobytes()
            self.assertEqual([call["arguments"] for call in row["calls"] if call["api"] == "CombineRgn"],
                             [[0x200b000, 0x200b000, 0x200b004, 1]])
        self.assertTrue(distinguishes_union)
