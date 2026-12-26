from pathlib import Path
from types import SimpleNamespace
import math
import shutil
import tempfile
import time
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch

from PIL import Image, ImageCms, ImageDraw, ImageEnhance

from officertools.engine.common import Cancelled, Job
from officertools.engine.files import dup_photos, similar_photo_groups
from officertools.engine.duplicate_cleanup import identity, quarantine_photo, restore
from officertools.engine.photo_match import signature


class PhotoMatchTests(unittest.TestCase):
    def test_apng_poster_is_not_a_playable_zero_duration_frame(self):
        poster = Image.new("RGB", (32, 32), "red")
        play = Image.new("RGB", poster.size, "blue")
        poster.save(self.source / "poster.png", save_all=True, append_images=[play],
                    default_image=True, duration=[100], loop=0)
        poster.save(self.source / "playable.png", save_all=True, append_images=[play],
                    duration=[0, 100], loop=0)
        self.assertEqual(list(similar_photo_groups(self.job)), [])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "photos"
        self.source.mkdir()
        self.job = Job("dup-photos", {"dir": str(self.source)}, self.root / "out")

    def tearDown(self):
        self.temp.cleanup()

    def picture(self):
        image = Image.new("RGB", (320, 200), "white")
        draw = ImageDraw.Draw(image)
        draw.rectangle((12, 18, 109, 139), fill="navy")
        draw.ellipse((150, 22, 287, 175), fill="orange")
        draw.line((0, 199, 319, 0), fill="red", width=7)
        return image

    def test_resize_jpeg_and_exif_display_orientation_match(self):
        image = self.picture()
        image.save(self.source / "normal.png")
        image.resize((160, 100), Image.Resampling.LANCZOS).save(self.source / "small.jpg", quality=80)
        for orientation, transform in ((6, Image.Transpose.ROTATE_90),
                                       (8, Image.Transpose.ROTATE_270),
                                       (2, Image.Transpose.FLIP_LEFT_RIGHT)):
            exif = Image.Exif()
            exif[274] = orientation
            image.transpose(transform).save(self.source / f"exif-{orientation}.png", exif=exif)
        groups = list(similar_photo_groups(self.job))
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0]), 5)

    def test_unrelated_flat_colours_and_stretched_images_stay_separate(self):
        for colour in ("red", "blue", "black", "white"):
            Image.new("RGB", (320, 200), colour).save(self.source / (colour+".png"))
        image = self.picture()
        image.save(self.source / "normal.png")
        image.resize((640, 200)).save(self.source / "stretched.png")
        self.assertEqual(list(similar_photo_groups(self.job)), [])

    def test_animation_checks_later_frames_and_playback_time(self):
        first = self.picture()
        for name, colour, duration in (("a", "blue", 100), ("b", "green", 100),
                                       ("c", "blue", 200), ("copy", "blue", 100)):
            first.save(self.source / (name+".gif"), save_all=True,
                       append_images=[Image.new("RGB", first.size, colour)], duration=duration, loop=0)
        self.assertEqual([[p.name for p in group] for group in similar_photo_groups(self.job)],
                         [["a.gif", "copy.gif"]])

    def test_transparent_hidden_rgb_does_not_change_display_match(self):
        for name, hidden in (("a", "red"), ("b", "blue")):
            image = Image.new("RGBA", (160, 100), hidden)
            image.putalpha(0)
            ImageDraw.Draw(image).rectangle((20, 10, 65, 75), fill=(10, 40, 90, 255))
            image.save(self.source / (name+".png"))
        self.assertEqual(len(list(similar_photo_groups(self.job))[0]), 2)

    def test_tagged_photo_requires_a_valid_display_profile(self):
        profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        image = self.picture().resize((160, 100))
        image.save(self.source / "a.png")
        image.save(self.source / "b.png", icc_profile=profile)
        image.save(self.source / "bad.png", icc_profile=b"invalid source profile")
        warnings = []
        self.assertEqual([[p.name for p in group] for group in similar_photo_groups(self.job, warnings)],
                         [["a.png", "b.png"]])
        self.assertEqual(len(warnings), 1)
        self.assertIn("ICC", warnings[0])
        self.job.opts["comparison"] = "original-pixels"
        warnings = []
        self.assertEqual(list(similar_photo_groups(self.job, warnings)), [])
        self.assertEqual(len(warnings), 2)

    def test_moderate_brightness_and_contrast_changes_remain_similar(self):
        # Keep headroom: clipping a saturated channel is a content change.
        image = self.picture().point(lambda value: round(30 + .65 * value))
        image.save(self.source / "original.png")
        ImageEnhance.Brightness(image).enhance(1.12).save(self.source / "bright.png")
        ImageEnhance.Contrast(image).enhance(.9).save(self.source / "contrast.png")
        groups = list(similar_photo_groups(self.job))
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0]), 3)

    def test_low_contrast_resampling_keeps_precision_before_hashing(self):
        image = Image.new("L", (320, 256))
        image.putdata([round(120 + 3*math.sin(x/17+.1) + 2*math.cos(y/23)
                             + 1.6*math.sin((x+y)/9))
                       for y in range(image.height) for x in range(image.width)])
        image.save(self.source / "normal.png")
        ImageEnhance.Contrast(image).enhance(.9).save(self.source / "contrast.png")
        self.assertEqual(len(list(similar_photo_groups(self.job))), 1)

    def test_group_is_stable_and_every_member_matches_every_other(self):
        for name, changed in (("a", ()), ("b", range(6)), ("c", range(6, 12))):
            pixels = [124 if index % 2 else 132 for index in range(256)]
            for index in changed:
                pixels[index] = 256 - pixels[index]
            image = Image.new("L", (16, 16))
            image.putdata(pixels)
            image.save(self.source / (name+".png"))
        paths = sorted(self.source.iterdir())
        signals = [signature(path) for path in paths]
        normal = list(similar_photo_groups(self.job))
        with patch("officertools.engine.files._walk_files", return_value=iter(reversed(paths))):
            reverse = list(similar_photo_groups(self.job))
        self.assertEqual(normal, reverse)
        self.assertEqual(normal, [paths[:2]])
        self.assertGreater((signals[1].frames[0].ahash ^ signals[2].frames[0].ahash).bit_count(), 6)

    def test_broken_images_are_reported_and_links_excluded(self):
        (self.source / "broken.jpg").write_bytes(b"not an image")
        self.picture().save(self.source / "normal.png")
        linked = self.source / "linked.png"
        try:
            linked.symlink_to(self.source / "normal.png")
        except OSError as exc:
            if getattr(exc, "winerror", None) != 1314:
                raise
            # Windows without symlink privileges: still exercise the reparse
            # point guard with an otherwise matching real file.
            shutil.copyfile(self.source / "normal.png", linked)
            lstat = Path.lstat

            def reparse_stat(path):
                info = lstat(path)
                if path == linked:
                    return SimpleNamespace(st_mode=info.st_mode, st_file_attributes=0x400)
                return info

            with patch.object(Path, "lstat", reparse_stat):
                result = dup_photos(self.job)
        else:
            result = dup_photos(self.job)
        self.assertIn("1 张图片未参与比较", result.message)
        self.assertIn("broken.jpg", result.files[0].read_text("utf-8"))
        self.assertIn("没有找到", result.message)

    def test_invalid_threshold_and_cancellation_are_not_silently_swallowed(self):
        for value in ("-1", "257", "6.5", "nan", "inf", "nope"):
            self.job.opts["threshold"] = value
            with self.assertRaisesRegex(ValueError, "0～256"):
                list(similar_photo_groups(self.job))
        self.job.opts["threshold"] = "6"
        self.picture().save(self.source / "a.png")
        with patch("officertools.engine.photo_match.signature", side_effect=Cancelled("cancelled")):
            with self.assertRaises(Cancelled):
                list(similar_photo_groups(self.job))

    def test_photo_backup_restores_original_bytes_and_rechecks_retained_copy(self):
        normal, small = self.source / "normal.png", self.source / "small.jpg"
        image = self.picture()
        image.save(normal)
        image.resize((160, 100), Image.Resampling.LANCZOS).save(small, quality=80)
        original = small.read_bytes()
        expected, kept = identity(small), identity(normal)
        manifest = quarantine_photo(small, normal, expected, kept, self.root / "backup")
        self.assertFalse(small.exists())
        self.assertTrue(normal.is_file())
        restore(manifest)
        self.assertEqual(small.read_bytes(), original)
        expected = identity(small)
        real_copy = shutil.copy2
        def change_retained(source, dest):
            result = real_copy(source, dest)
            normal.write_bytes(b"replacement")
            return result
        with patch("officertools.engine.duplicate_cleanup.shutil.copy2", side_effect=change_retained):
            with self.assertRaisesRegex(ValueError, "保留项"):
                quarantine_photo(small, normal, expected, kept, self.root / "backup")
        self.assertEqual(small.read_bytes(), original)

    def test_photo_backup_rejects_unrelated_images_and_last_copy(self):
        a, b = self.source / "a.png", self.source / "b.png"
        Image.new("RGB", (100, 100), "red").save(a)
        Image.new("RGB", (100, 100), "blue").save(b)
        with self.assertRaisesRegex(ValueError, "相似"):
            quarantine_photo(a, b, identity(a), identity(b), self.root / "backup")
        with self.assertRaisesRegex(ValueError, "保留"):
            quarantine_photo(a, a, identity(a), identity(a), self.root / "backup")
        self.assertTrue(a.exists())
        self.assertTrue(b.exists())

    def test_gui_preview_backup_and_shared_restore_buttons(self):
        from officertools.photo_review import PhotoReview
        image = self.picture()
        image.save(self.source / "normal.png")
        small = self.source / "small.jpg"
        image.resize((160, 100), Image.Resampling.LANCZOS).save(small, quality=80)
        root = tk.Tk()
        root.withdraw()
        try:
            panel = PhotoReview(root, {"dir": str(self.source)}, self.root / "out")
            deadline = time.monotonic()+5
            while not hasattr(panel, "comparison") and time.monotonic() < deadline:
                root.update()
                time.sleep(.01)
            self.assertEqual(len(panel.groups), 1)
            self.assertIn("结构相似度", panel.comparison.cget("text"))
            self.assertEqual(panel.selection_pair(1)[1], small)
            with patch("officertools.photo_review.messagebox.askyesno", return_value=True), \
                    patch("officertools.photo_review.messagebox.showerror") as errors:
                panel.move_to_backup(1)
                deadline = time.monotonic()+5
                while panel.busy and time.monotonic() < deadline:
                    root.update()
                    time.sleep(.01)
                errors.assert_not_called()
            self.assertFalse(panel.busy)
            self.assertFalse(small.exists())
            self.assertEqual(len(panel.groups[0]), 1)
            self.assertTrue(all(str(button.cget("state")) == "disabled" for button in panel.remove_buttons))
            dialog = panel.open_restore()
            tree = next(child for child in dialog.winfo_children() if isinstance(child, ttk.Treeview))
            self.assertEqual(len(tree.get_children()), 1)
            tree.selection_set(tree.get_children())
            button = next(child for child in dialog.winfo_children() if isinstance(child, ttk.Button))
            button.invoke()
            self.assertTrue(small.is_file())
            self.assertFalse(tree.get_children())
            panel.window.destroy()
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
