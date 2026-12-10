import tempfile
import unittest
import json
import math
import struct
import wave
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from officertools.engine.common import Job, find_tool, run_cmd
from officertools.engine.dispatch import run
from officertools.engine.slideshow_effects import EFFECTS, preview_frame


class TransitionTests(unittest.TestCase):
    @unittest.skipUnless(find_tool(["ffmpeg"]), "FFmpeg unavailable")
    def test_video_transition_pixels_duration_and_html_options(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for color in ("red", "blue", "green"):
                Image.new("RGB", (160, 90), color).save(root/(color+".png"))
            for effect in EFFECTS:
                opts = {"files": "|".join(str(root/(c+".png")) for c in ("red", "blue", "green")),
                        "format": "mp4", "width": "160", "height": "90", "fps": "20", "interval": "1",
                        "transition": effect, "transition-duration": ".5"}
                video = run(Job("slideshow", opts, root/effect)).files[0]
                # Decode every frame to establish duration and the actual midpoint.
                run_cmd([find_tool(["ffmpeg"]), "-v", "error", "-i", str(video),
                         str(root/effect/"%03d.png")])
                frames = sorted((root/effect).glob("[0-9]*.png"))
                self.assertEqual(len(frames), 60, effect)
                with Image.open(frames[5]) as first, Image.open(frames[35]) as second:
                    self.assertGreater(first.getpixel((80, 45))[0], 240, effect)
                    self.assertGreater(second.getpixel((80, 45))[2], 240, effect)
                with Image.open(frames[25]) as midway:
                    left, right = midway.getpixel((20, 45)), midway.getpixel((140, 45))
                    if effect == "fade":
                        self.assertTrue(75 < left[0] < 180 and 75 < left[2] < 180, left)
                    elif effect in ("wipe-left", "slide-left", "cover-left"):
                        self.assertGreater(left[0], 240, effect)
                        self.assertGreater(right[2], 240, effect)
                    elif effect in ("wipe-right", "slide-right", "cover-right"):
                        self.assertGreater(left[2], 240, effect)
                        self.assertGreater(right[0], 240, effect)
                    elif effect in ("reveal-horizontal", "close-horizontal",
                                    "reveal-vertical", "close-vertical"):
                        center = midway.getpixel((80, 45))
                        outer = midway.getpixel((10, 45) if effect.endswith("horizontal") else (80, 8))
                        new_in_center = effect.startswith("reveal-")
                        self.assertGreater(center[2 if new_in_center else 0], 240, effect)
                        self.assertGreater(outer[0 if new_in_center else 2], 240, effect)
                html = run(Job("slideshow", dict(opts, format="html"), root/effect)).files[0].read_text()
                self.assertIn('"effect": "'+effect+'"', html)
            with self.assertRaisesRegex(ValueError, "转场时长"):
                run(Job("slideshow", dict(opts, **{"transition-duration": "2"}), root/"bad"))

    def test_preview_geometry_endpoints_and_central_regions(self):
        before = Image.new("RGB", (160, 90), "red")
        after = Image.new("RGB", (160, 90), "blue")
        for effect in EFFECTS:
            self.assertEqual(preview_frame(before, after, effect, 1).tobytes(), after.tobytes())
            self.assertEqual(preview_frame(before, after, effect, 0).tobytes(),
                             (after if effect == "cut" else before).tobytes())
            if effect not in ("reveal-horizontal", "close-horizontal",
                              "reveal-vertical", "close-vertical"):
                continue
            image = preview_frame(before, after, effect, .5)
            center, edge = image.getpixel((80, 45)), image.getpixel(
                (10, 45) if effect.endswith("horizontal") else (80, 8))
            self.assertEqual(center, (0, 0, 255) if effect.startswith("reveal-") else (255, 0, 0))
            self.assertEqual(edge, (255, 0, 0) if effect.startswith("reveal-") else (0, 0, 255))

    def test_cover_keeps_previous_positions_and_moves_incoming_corners(self):
        from PIL import ImageDraw
        from officertools.engine.slideshow_effects import COVER_DIRECTIONS
        before = Image.new("RGB", (160, 96), "red")
        after = Image.new("RGB", before.size, "blue")
        ImageDraw.Draw(before).rectangle((0, 0, 79, 47), fill="green")
        ImageDraw.Draw(after).rectangle((0, 0, 79, 47), fill="yellow")
        for effect, (dx, dy) in COVER_DIRECTIONS.items():
            frame = preview_frame(before, after, effect, .5)
            for x, y in ((20, 20), (140, 20), (20, 76), (140, 76)):
                sx, sy = x-dx*80, y-dy*48
                expected = after.getpixel((sx, sy)) if 0 <= sx < 160 and 0 <= sy < 96 else before.getpixel((x, y))
                self.assertEqual(frame.getpixel((x, y)), expected, (effect, x, y))
        self.assertNotEqual(preview_frame(before, after, "cover-left", .5).tobytes(),
                            preview_frame(before, after, "slide-left", .5).tobytes())

    @unittest.skipUnless(find_tool(["ffmpeg"]), "FFmpeg unavailable")
    def test_geometric_and_cover_video_match_preview_with_lossless_rgb_encoding(self):
        from PIL import ImageDraw
        from officertools.engine.slideshow_random import prepare
        from officertools.engine.slideshow_uneven import UnevenTransition
        from officertools.engine.slideshow_pixelate import PixelateTransition
        def encode_rgb_losslessly(args, **kwargs):
            # Verify the real export pipe without lossy H.264 quantization.
            # Default H.264 exports are exercised separately for every effect.
            args = list(args)
            self.assertEqual(args[args.index("-c:v")+1], "libx264")
            self.assertEqual(args[args.index("-pix_fmt")+1], "yuv420p")
            args[args.index("-c:v")+1] = "libx264rgb"
            args[args.index("-pix_fmt")+1] = "rgb24"
            args[-1:-1] = ["-crf", "0"]
            return run_cmd(args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            before = Image.new("RGB", (160, 96), "red")
            after = Image.new("RGB", before.size, "blue")
            ImageDraw.Draw(before).rectangle((0, 0, 79, 47), fill="green")
            ImageDraw.Draw(after).rectangle((0, 0, 79, 47), fill="yellow")
            before.save(root / "before.png")
            after.save(root / "after.png")
            for effect in EFFECTS[14:]:
                out = root / effect
                opts = {"files": str(root / "before.png") + "|" + str(root / "after.png"),
                        "format": "mp4", "width": "160", "height": "96", "fps": "20",
                        "interval": "1", "transition": effect, "transition-duration": ".5"}
                with patch("officertools.engine.slideshow_video.run_cmd", side_effect=encode_rgb_losslessly):
                    video = run(Job("slideshow", opts, out)).files[0]
                run_cmd([find_tool(["ffmpeg"]), "-v", "error", "-i", str(video),
                         "-vf", "select=eq(n\\,25)", "-frames:v", "1", str(out / "mid.png")])
                state = prepare(effect, after, before=before)
                try:
                    if isinstance(state, (UnevenTransition, PixelateTransition)):
                        # Independently replay the specified 1% duration
                        # sequence; a single direct draw has different RNG.
                        for percent in range(1, 51):
                            state.update(percent/100)
                    with Image.open(out / "mid.png") as actual, \
                            preview_frame(before, after, effect, .5, state) as expected:
                        self.assertEqual(actual.tobytes(), expected.tobytes(), effect)
                finally:
                    if state is not None:
                        state.close()
            before.close()
            after.close()

    @unittest.skipUnless(find_tool(["ffmpeg"]), "FFmpeg unavailable")
    def test_individual_timing_cut_between_transitions_and_playlist_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = []
            for color in ("red", "blue", "green", "yellow"):
                path = root / (color + ".png")
                Image.new("RGB", (160, 90), color).save(path)
                files.append(path)
            tracks = []
            for frequency in (220, 660):
                path = root / (str(frequency) + ".wav")
                with wave.open(str(path), "wb") as audio:
                    audio.setnchannels(1); audio.setsampwidth(2); audio.setframerate(44100)
                    audio.writeframes(b"".join(struct.pack("<h", round(20000 * math.sin(
                        2 * math.pi * frequency * n / 44100))) for n in range(22050)))
                tracks.append(path)
            overrides = [dict(file=str(path), interval=str(hold), transition=fx, **{"transition-duration": ".2"})
                         for path, hold, fx in zip(files, (.5, .75, .5, .75), ("cut", "wipe-up", "cut", "fade"))]
            opts = {"files": "|".join(map(str, files)), "format": "mp4", "width": "160", "height": "90",
                    "fps": "20", "music": "|".join(map(str, tracks)), "music-loop": "0",
                    "slide-settings": json.dumps(overrides)}
            result = run(Job("slideshow", opts, root / "result"))
            run_cmd([find_tool(["ffmpeg"]), "-v", "error", "-i", str(result.files[0]),
                     str(root / "result" / "%03d.png")])
            frames = sorted((root / "result").glob("[0-9]*.png"))
            self.assertEqual(len(frames), 50)
            for index, channel in ((5, 0), (18, 2), (28, 1)):
                with Image.open(frames[index]) as image:
                    self.assertGreater(image.getpixel((80, 45))[channel], 110)
            # Vertical wipe's midpoint: incoming blue enters from below.
            with Image.open(frames[12]) as image:
                self.assertGreater(image.getpixel((80, 10))[0], 235)
                self.assertGreater(image.getpixel((80, 80))[2], 235)
            # A cut following an animated slide has no phantom blend/frame gap.
            with Image.open(frames[25]) as image:
                red, green, blue = image.getpixel((80, 45))
                self.assertGreater(green, 115)
                self.assertLess(red + blue, 15)
            audio_path = root / "decoded.wav"
            run_cmd([find_tool(["ffmpeg"]), "-v", "error", "-i", str(result.files[0]),
                     "-vn", "-ac", "1", "-c:a", "pcm_s16le", str(audio_path)])
            with wave.open(str(audio_path), "rb") as decoded:
                self.assertTrue(.99 <= decoded.getnframes() / decoded.getframerate() <= 1.06)
                samples = struct.unpack("<{}h".format(decoded.getnframes()),
                                        decoded.readframes(decoded.getnframes()))
                rate = decoded.getframerate()
            # Independent zero-crossing frequency estimate proves playlist order.
            for start, frequency in ((.15, 220), (.65, 660)):
                segment = samples[round(start * rate):round((start + .2) * rate)]
                crossings = sum(a <= 0 < b for a, b in zip(segment, segment[1:]))
                self.assertAlmostEqual(crossings / .2, frequency, delta=10)

    def test_portable_project_overrides_reorder_and_legacy_defaults(self):
        from officertools.engine.slideshow_project import save_project, load_project
        from officertools.engine.slideshow_effects import slides
        import shutil
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "source"
            folder.mkdir()
            for name in ("a.png", "b.png"):
                Image.new("RGB", (40, 30), "red").save(folder / name)
            for name in ("one.wav", "two.wav"):
                (folder / name).write_bytes(b"audio references")
            values = {"files": str(folder/"b.png") + "|" + str(folder/"a.png"),
                      "music": str(folder/"two.wav") + "|" + str(folder/"one.wav"),
                      "loop": "0", "music-loop": "0", "transition": "fade", "interval": "2",
                      "slide-settings": json.dumps([dict(file=str(folder/"a.png"),
                                                         transition="wipe-down", interval="3")])}
            save_project(folder / "slides.json", values)
            shutil.copytree(folder, root / "moved")
            shutil.rmtree(folder)
            loaded = load_project(root / "moved/slides.json")
            items = slides(Job("slideshow", loaded, root / "out"))
            self.assertEqual([(item["file"].name, item["interval"], item["effect"]) for item in items],
                             [("b.png", 2, "fade"), ("a.png", 3, "wipe-down")])
            loaded["files"] = "|".join(reversed(loaded["files"].split("|")))
            self.assertEqual(slides(Job("slideshow", loaded, root / "out"))[0]["effect"], "wipe-down")
            self.assertEqual([Path(p).name for p in loaded["music"].split("|")], ["two.wav", "one.wav"])
            self.assertEqual((loaded["loop"], loaded["music-loop"]), ("0", "0"))
            old = {"type": "OfficerTools-slideshow", "version": 1, "files": ["a.png"], "music": "one.wav",
                   "settings": {"interval": "2"}}
            path = root / "moved/old.json"
            path.write_text(json.dumps(old))
            legacy = load_project(path)
            self.assertEqual((legacy["loop"], legacy["music-loop"], legacy["slide-settings"]), ("1", "1", "[]"))

    def test_native_embeds_individual_settings_and_disabled_loops(self):
        from officertools.engine import slideshow_native
        try:
            template = slideshow_native.player_template()
        except RuntimeError:
            self.skipTest("Native slideshow player not staged")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = []
            for name in ("one.png", "two.png"):
                path = root / name
                Image.new("RGB", (80, 60), "red").save(path)
                files.append(path)
            opts = {"files": "|".join(map(str, files)), "format": "exe", "loop": "0", "music-loop": "0",
                    "slide-settings": json.dumps([dict(file=str(files[1]), interval="2.5",
                                                       transition="slide-up", **{"transition-duration": ".4"})])}
            exported = run(Job("slideshow", opts, root / "out")).files[0].read_bytes()
            length = struct.unpack_from("<Q", exported, len(exported) - 8)[0]
            start = len(exported) - 16 - length
            self.assertEqual(exported[:start], template.read_bytes())
            count, _, title_size, audio_size, _, _, flags = struct.unpack_from("<7I", exported, start)
            self.assertEqual((count, flags), (2, 0))
            offset = start + 52 + title_size + audio_size
            actual = []
            for _ in range(count):
                interval, effect, duration, mode, step, delay, exact, size = struct.unpack_from("<8I", exported, offset)
                self.assertEqual((mode, step, delay, exact), (0, 3, 30, 1))
                actual.append((interval, EFFECTS[effect], duration))
                offset += 32 + size
            self.assertEqual(actual, [(4000, "fade", 700), (2500, "slide-up", 400)])
            self.assertEqual(offset, len(exported) - 16)
