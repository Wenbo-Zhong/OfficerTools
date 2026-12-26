"""Synthetic transparency and multi-frame review checks."""
import gc
import shutil
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

from officertools.engine.common import Job
from officertools.engine.duplicate_cleanup import identity, quarantine_photo
from officertools.engine.files import similar_photo_groups
from officertools.engine.photo_match import Comparison, display_rgba, matches, signature
from officertools.photo_review import PhotoReview, preview_image


class PhotoTransparencyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.images = self.root/"input"
        self.images.mkdir()
        self.job = Job("dup-photos", {"dir": str(self.images)}, self.root/"out")

    def card(self, opacity):
        image = Image.new("RGBA", (150, 100), (255, 255, 255, opacity))
        ImageDraw.Draw(image).rectangle((40, 40, 60, 70), fill="red")
        return image

    def test_white_composites_cannot_be_moved_as_equivalent_copies(self):
        for stem, alpha in (("clear", 0), ("half", 128), ("white", 255)):
            self.card(alpha).save(self.images/(stem+".png"))
        self.job.opts["threshold"] = "256"
        self.assertEqual(list(similar_photo_groups(self.job)), [])
        a, b = self.images/"clear.png", self.images/"white.png"
        before = a.read_bytes(), b.read_bytes()
        with self.assertRaisesRegex(ValueError, "相似条件"):
            quarantine_photo(a, b, identity(a), identity(b), self.root/"backup", threshold=256)
        self.assertEqual((a.read_bytes(), b.read_bytes()), before)
        self.assertFalse((self.root/"backup").exists())

    def test_alpha_compared_in_display_order_for_all_exif_transforms(self):
        image = self.card(0)
        original = self.images/"plain.png"
        image.save(original)
        for orientation, undo in enumerate((
                Image.Transpose.FLIP_LEFT_RIGHT, Image.Transpose.ROTATE_180,
                Image.Transpose.FLIP_TOP_BOTTOM, Image.Transpose.TRANSPOSE,
                Image.Transpose.ROTATE_90, Image.Transpose.TRANSVERSE,
                Image.Transpose.ROTATE_270), 2):
            exif = Image.Exif()
            exif[274] = orientation
            path = self.images/f"orientation-{orientation}.png"
            image.transpose(undo).save(path, exif=exif)
            with Image.open(path) as raw:
                self.assertEqual(display_rgba(raw, 0).tobytes(), image.tobytes())
            self.assertEqual(signature(original), signature(path))
            with self.assertRaisesRegex(ValueError, "EXIF"):
                Comparison("original-pixels", 95).signature(path)
        self.assertEqual(len(next(similar_photo_groups(self.job))), 8)

    def test_palette_key_and_invisible_rgb_are_compared_by_display(self):
        indexed = Image.new("P", (150, 100), 0)
        indexed.putpalette([0, 0, 255, 255, 0, 0])
        ImageDraw.Draw(indexed).rectangle((40, 40, 60, 70), fill=1)
        indexed.save(self.images/"key.png", transparency=0)
        self.card(0).save(self.images/"alpha.png")
        self.card(255).convert("RGB").save(self.images/"white.png")
        self.card(255).save(self.images/"opaque.png")
        self.assertEqual([[p.name for p in g] for g in similar_photo_groups(self.job)],
                         [["alpha.png", "key.png"], ["opaque.png", "white.png"]])

    def test_single_pixel_cutout_in_later_page_is_not_hidden_by_thumbnail(self):
        first = self.card(255)
        page = self.card(128)
        normal, altered = self.images/"normal.tif", self.images/"altered.tif"
        first.save(normal, save_all=True, append_images=[page])
        page.putpixel((149, 99), (255, 255, 255, 127))
        first.save(altered, save_all=True, append_images=[page])
        a, b = signature(normal), signature(altered)
        self.assertEqual(a.frames[0], b.frames[0])
        self.assertEqual(a.frames[1].luma, b.frames[1].luma)
        self.assertNotEqual(a.frames[1].alpha_digest, b.frames[1].alpha_digest)
        self.assertFalse(matches(a, b, 256))

    def test_identical_alpha_byte_streams_do_not_hide_a_change_in_row_length(self):
        for name, dimensions in (("a", (100, 101)), ("b", (101, 100))):
            Image.new("RGBA", dimensions, (255, 255, 255, 128)).save(self.images/(name+".png"))
        a, b = (signature(self.images/name) for name in ("a.png", "b.png"))
        self.assertEqual(a.frames[0].alpha_digest, b.frames[0].alpha_digest)
        self.assertFalse(matches(a, b, 256))

    def test_preview_shows_checkerboard_and_preserves_opaque_content(self):
        preview = preview_image(self.card(0))
        self.assertNotEqual(preview.getpixel((0, 0)), preview.getpixel((12, 0)))
        self.assertEqual(preview.getpixel((45, 45)), (255, 0, 0, 255))
        opaque = self.card(255)
        self.assertEqual(preview_image(opaque.copy()).tobytes(), opaque.tobytes())

    def open_review(self, **options):
        # Finalize cycles from prior Tk windows on this thread, never in the
        # background scanner. Run again after destroying the new window.
        gc.collect()
        self.addCleanup(gc.collect)
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        errors = []
        root.report_callback_exception = lambda *exc: errors.append(exc)
        self.addCleanup(self.assertEqual, errors, [])
        panel = PhotoReview(root, {"dir": str(self.images), **options}, self.root/"out")
        end = time.monotonic()+5
        while not hasattr(panel, "comparison") and time.monotonic() < end:
            root.update()
            time.sleep(.01)
        self.assertTrue(hasattr(panel, "comparison"), panel.status.cget("text"))
        return panel

    def test_nonmatching_representative_peers_do_not_enable_cleanup(self):
        for name, value in (("a", 110), ("b", 100), ("c", 120)):
            Image.new("RGB", (8, 8), (value,)*3).save(self.images/(name+".png"))
        panel = self.open_review(comparison="original-pixels", similarity="95")
        self.assertEqual(len(panel.groups[0]), 3)
        panel.panes[0][0].current(1)
        panel.panes[1][0].current(2)
        panel.compare()
        self.assertIn("未达到", panel.comparison.cget("text"))
        self.assertTrue(all(b.instate(["disabled"]) for b in panel.remove_buttons))
        panel.panes[0][0].current(0)
        panel.compare()
        self.assertTrue(all(not b.instate(["disabled"]) for b in panel.remove_buttons))
        panel.window.destroy()

    def test_both_panes_step_together_without_treating_the_poster_as_a_frame(self):
        source = self.images/"one.png"
        self.card(0).save(source, save_all=True, default_image=True, duration=[80, 160],
                          append_images=[self.card(128), Image.new("RGBA", (150, 100), "navy")], loop=0)
        shutil.copyfile(source, self.images/"two.png")
        panel = self.open_review()
        self.assertIn("封面", panel.frame_label.cget("text"))
        self.assertTrue(panel.previous_frame.instate(["disabled"]))
        initial = [pane[1].image for pane in panel.panes]
        panel.next_frame.invoke()
        self.assertIn("第 1 / 2 帧 · 80 毫秒", panel.frame_label.cget("text"))
        for side, pane in enumerate(panel.panes):
            self.assertIsNot(pane[1].image, initial[side])
            self.assertIn("含透明像素", pane[2].cget("text"))
        panel.next_frame.invoke()
        self.assertIn("第 2 / 2 帧 · 160 毫秒", panel.frame_label.cget("text"))
        self.assertTrue(panel.next_frame.instate(["disabled"]))
        for pane in panel.panes:
            self.assertNotIn("含透明像素", pane[2].cget("text"))
        panel.previous_frame.invoke()
        self.assertEqual(panel.frame_index, 1)
        panel.panes[1][0].current(panel.panes[0][0].current())
        panel.preview(1)
        self.assertTrue(all(button.instate(["disabled"]) for button in panel.remove_buttons))
        self.assertIsNone(panel.selection_pair(0))
        with patch("officertools.photo_review.messagebox.askyesno") as ask:
            panel.move_to_backup(0)
            panel.recycle(1)
            ask.assert_not_called()
        panel.window.destroy()

    def test_failed_frame_read_disables_cleanup_until_both_panes_are_readable(self):
        self.card(128).save(self.images/"one.png")
        shutil.copyfile(self.images/"one.png", self.images/"two.png")
        panel = self.open_review()
        self.assertTrue(all(not b.instate(["disabled"]) for b in panel.remove_buttons))
        with patch("officertools.photo_review.display_rgba", side_effect=EOFError("missing frame")):
            panel.preview(0)
        self.assertTrue(all(b.instate(["disabled"]) for b in panel.remove_buttons))
        self.assertIsNone(panel.selection_pair(1))
        panel.preview(0)
        self.assertTrue(all(not b.instate(["disabled"]) for b in panel.remove_buttons))
        panel.window.destroy()
