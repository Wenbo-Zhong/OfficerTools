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
from officertools.engine.duplicate_cleanup import identity, quarantine_photo, restore
from officertools.engine.files import similar_photo_groups
from officertools.engine.photo_original import display_signature, rgb_signature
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

    def test_original_equal_brightness_preserves_scores_but_requires_a_review_for_reversible_cleanup(self):
        first, second = self.images/"red.png", self.images/"green.png"
        Image.new("RGB", (250, 180), (255, 0, 0)).save(first)
        Image.new("RGB", (250, 180), (0, 75, 0)).save(second)
        before = {p: p.read_bytes() for p in (first, second)}
        policy = Comparison("original-pixels", 100)
        self.assertEqual(policy.score(policy.signature(first), policy.signature(second)), 100)
        with self.assertRaisesRegex(ValueError, "颜色"):
            quarantine_photo(first, second, identity(first), identity(second), self.root/"backup",
                             comparison=policy)
        self.assertFalse((self.root/"backup").exists())
        panel = self.open_review(comparison="original-pixels", similarity="100")
        self.assertEqual(len(panel.groups[0]), 2)
        self.assertIn("原版亮度差评分 100.0%", panel.comparison.cget("text"))
        self.assertIn("颜色", panel.comparison.cget("text"))
        self.assertTrue(all(b.instate(["disabled"]) for b in panel.recycle_buttons))
        self.assertTrue(all(not b.instate(["disabled"]) for b in panel.remove_buttons
                            if b not in panel.recycle_buttons))
        with patch("officertools.photo_review.messagebox.askyesno", return_value=True), \
                patch("officertools.photo_review.messagebox.showerror") as error, \
                patch("officertools.photo_review.recycle_photo") as recycle:
            panel.recycle(0)
            error.assert_called_once()
            recycle.assert_not_called()
        with patch("officertools.photo_review.messagebox.askyesno", side_effect=(True, False)) as confirm:
            panel.move_to_backup(0)
            self.assertEqual(confirm.call_count, 2)
            self.assertEqual(confirm.call_args.kwargs["default"], "no")
        self.assertEqual({p: p.read_bytes() for p in before}, before)
        self.assertFalse(panel.backup.exists())
        with patch("officertools.photo_review.messagebox.askyesno", side_effect=(True, True)), \
                patch("officertools.photo_review.messagebox.showerror") as error:
            panel.move_to_backup(0)
            end = time.monotonic()+5
            while panel.busy and time.monotonic() < end:
                panel.window.update()
                time.sleep(.01)
            self.assertFalse(panel.busy)
            error.assert_not_called()
        self.assertEqual(len(panel.groups[0]), 1)
        manifest, = panel.backup.glob("*/manifest.json")
        restore(manifest)
        self.assertEqual({p: p.read_bytes() for p in before}, before)
        panel.window.destroy()

    def test_original_sampling_hides_aspect_difference_but_cannot_auto_move(self):
        a, b = self.images/"portrait.png", self.images/"landscape.png"
        for path, size in ((a, (216, 500)), (b, (510, 240))):
            Image.new("L", size, 130).save(path)
        policy = Comparison("original-pixels", 100)
        self.assertEqual(policy.score(policy.signature(a), policy.signature(b)), 100)
        with self.assertRaisesRegex(ValueError, "宽高比"):
            quarantine_photo(a, b, identity(a), identity(b), self.root/"backup",
                             comparison=policy, confirmed_warning="画面颜色差异较大")
        self.assertTrue(a.exists() and b.exists())
        self.assertFalse((self.root/"backup").exists())

    def test_advisory_display_score_is_oriented_and_white_composited(self):
        frame = Image.new("RGBA", (303, 140), (7, 8, 9, 0))
        ImageDraw.Draw(frame).rectangle((100, 20, 275, 97), fill=(160, 20, 90, 80))
        exif = Image.Exif()
        exif[274] = 6
        path = self.images/"rotation.png"
        frame.transpose(Image.Transpose.ROTATE_90).save(path, exif=exif)
        white = Image.new("RGBA", frame.size, "white")
        white.alpha_composite(frame)
        with Image.open(path) as source:
            self.assertEqual(display_signature(display_rgba(source, 0)), rgb_signature(white.convert("RGB")))
        with self.assertRaisesRegex(ValueError, "EXIF"):
            Comparison("original-pixels", 95).signature(path)

    def test_display_brightness_tracks_the_current_playback_frame_only(self):
        for name, second in (("a", 105), ("b", 115)):
            Image.new("RGB", (64, 48), "navy").save(self.images/(name+".png"), save_all=True,
                append_images=[Image.new("RGB", (64, 48), (second,)*3)], duration=[90, 150], loop=0)
        panel = self.open_review()
        self.assertIn("当前帧白底亮度差评分 100.0%", panel.comparison.cget("text"))
        panel.next_frame.invoke()
        self.assertIn("当前帧白底亮度差评分 96.1%", panel.comparison.cget("text"))
        self.assertIn("仅供对照", panel.comparison.cget("text"))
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
