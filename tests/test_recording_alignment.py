"""Original PCM oracle, real FFmpeg clocks, and failure-safe recording lifecycle."""
from __future__ import annotations

import json
import random
import struct
import sys
import tempfile
import threading
import time
import unittest
import wave
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

from officertools.engine.common import Job, find_tool, run_cmd
from officertools.engine.media.audio_mixer import audio_graph, mix_pcm, mix_sample
from officertools.engine.media.recording import _capture_segment, _record_args, screen_record
from officertools.engine.media.recording_devices import avfoundation_devices, selected_audio, video_input, mac_display, mac_record_args
from officertools.engine.media.recording_output import finalize_capture, probe_media

FFMPEG, FFPROBE = find_tool(["ffmpeg"]), find_tool(["ffprobe"])


def oracle(x, y):
    product = Fraction(x * y, 32767)
    return max(-32768, min(32767, int(x + y + (product if x < 0 and y < 0 else -product))))


def samples():
    boundaries = (-32768, -30000, -1, 0, 1, 10000, 30000, 32767)
    rng = random.Random(20261222)
    return [(x, y) for x in boundaries for y in boundaries] + [
        (rng.randrange(-32768, 32768), rng.randrange(-32768, 32768)) for _ in range(1984)]


def wav(path, values, channels=2, rate=48000):
    with wave.open(str(path), "wb") as out:
        out.setparams((channels, 2, rate, 0, "NONE", ""))
        out.writeframes(struct.pack("<" + str(len(values)) + "h", *values))


class MixerOracleTests(unittest.TestCase):
    def test_all_original_2048_pairs_against_independent_rational_oracle(self):
        for x, y in samples():
            self.assertEqual(mix_sample(x, y), oracle(x, y), (x, y))

    def test_known_original_boundary_matrix(self):
        expected = (
            (-32766, -32767, -32767, -32768, -32765, -12767, 27232, 32767),
            (-32767, -32533, -30000, -30000, -29998, -10844, 27466, 32767),
            (-32767, -30000, -1, -1, 0, 9999, 29999, 32767),
            (-32768, -30000, -1, 0, 1, 10000, 30000, 32767),
            (-32765, -29998, 0, 1, 1, 10000, 30000, 32767),
            (-12767, -10844, 9999, 10000, 10000, 16948, 30844, 32767),
            (27232, 27466, 29999, 30000, 30000, 30844, 32533, 32767),
            (32767, 32767, 32767, 32767, 32767, 32767, 32767, 32767),
        )
        for index, (x, y) in enumerate(samples()[:64]):
            self.assertEqual(mix_sample(x, y), expected[index // 8][index % 8])

    def test_pcm_rejects_clock_or_sample_length_mismatch(self):
        for x, y in ((b"\0", b"\0"), (b"\0\0", b"")):
            with self.assertRaises(ValueError):
                mix_pcm(x, y)
        for x, y in ((32768, 0), (0, -32769)):
            with self.assertRaises(ValueError):
                mix_sample(x, y)


class DeviceRulesTests(unittest.TestCase):
    def test_mac_screen_index_is_discovered_and_camera_is_never_selected(self):
        fixture = {"video": [("1", "Camera"), ("4", "Capture screen 0")], "audio": []}
        with patch("officertools.engine.media.recording_devices.sys.platform", "darwin"), patch(
                "officertools.engine.media.recording_devices.avfoundation_devices", return_value=fixture):
            args, _ = video_input(Job("gif-record", {}, "."), 12)
            self.assertEqual(args[-1], "4:none")
            with self.assertRaises(ValueError):
                video_input(Job("gif-record", {"display": "1"}, "."), 12)

    def test_nonzero_list_only_exit_is_not_a_device_failure(self):
        output = ("[avfoundation] AVFoundation video devices:\n[avfoundation] [4] Capture screen 0\n"
                  "[avfoundation] AVFoundation audio devices:\n[avfoundation] [1] Microphone\n")
        with patch("officertools.engine.media.recording_devices._run", return_value=(None, output)), patch(
                "officertools.engine.media.recording_devices._ffmpeg", return_value="ffmpeg"):
            self.assertEqual(avfoundation_devices()["audio"], [("1", "Microphone")])

    def test_audio_mode_never_silently_drops_requested_second_source(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch("officertools.engine.media.recording_devices.sys.platform", "win32"):
                with self.assertRaises(ValueError):
                    selected_audio(Job("screen-record", {"audio-mode": "mix", "audio-device": "Mic"}, folder))
                with self.assertRaises(ValueError):
                    selected_audio(Job("screen-record", {"audio-mode": "mix", "audio-device": "Mic",
                                                        "system-audio-device": "Mic"}, folder))
                self.assertEqual(selected_audio(Job("screen-record", {"audio-mode": "静音",
                                                                      "audio-device": "Mic"}, folder)), [])

    def test_negative_windows_and_linux_region_coordinates_are_retained(self):
        with tempfile.TemporaryDirectory() as folder:
            job = Job("screen-record", {"bbox": "-640,-120,640,480"}, folder)
            with patch("officertools.engine.media.recording.sys.platform", "win32"), patch(
                    "officertools.engine.media.recording._ffmpeg", return_value="ffmpeg"):
                cmd, _, _ = _record_args(job, False)
                self.assertEqual(cmd[cmd.index("-offset_x") + 1], "-640")
                self.assertEqual(cmd[cmd.index("-offset_y") + 1], "-120")
            with patch("officertools.engine.media.recording_devices.sys.platform", "linux"), patch.dict(
                    "os.environ", {"DISPLAY": ":0.0"}):
                cmd, _ = video_input(job, 30)
                self.assertEqual(cmd[-1], ":0.0-640,-120")

    def test_resume_keeps_display_identity_when_indices_change(self):
        displays = [{"index": 0, "id": 9}, {"index": 1, "id": 2}]
        job = Job("screen-record", {"display": "0", "display-id": "2"}, ".")
        with patch("officertools.engine.media.recording_devices.mac_devices",
                   return_value={"displays": displays}), patch(
                   "officertools.engine.media.recording_devices.mac_capture_helper", return_value="capture"):
            self.assertEqual(mac_display(job)["id"], 2)
            args = mac_record_args(job, "part.mov", 1, 12)
            self.assertEqual(args[args.index("--display-id") + 1], "2")
            displays.pop()
            with self.assertRaisesRegex(ValueError, "断开"):
                mac_display(job)

    def test_native_permission_startup_cannot_wait_forever(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(RuntimeError, "启动超时"):
                _capture_segment(Job("screen-record", {}, folder),
                                 [find_tool(["python3"]) if getattr(sys, "frozen", False) else sys.executable,
                                  "-c", "import time; time.sleep(10)"],
                                 startup_timeout=.1)


@unittest.skipUnless(FFMPEG and FFPROBE, "FFmpeg/FFprobe unavailable")
class RealMediaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        display = patch("officertools.engine.media.recording.mac_display", return_value={"id": 2})
        display.start()
        self.addCleanup(display.stop)

    def ffmpeg(self, *args):
        return run_cmd([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", *map(str, args)])

    def decode(self, path):
        import subprocess
        pcm = subprocess.check_output([FFMPEG, "-v", "error", "-i", str(path),
                                       "-f", "s16le", "-c:a", "pcm_s16le", "-"])
        return struct.unpack("<" + str(len(pcm) // 2) + "h", pcm)

    def test_real_ffmpeg_matches_every_original_pair_and_stereo_channel(self):
        pairs = samples()
        first, second, result = (self.root / name for name in ("first.wav", "second.wav", "mixed.wav"))
        wav(first, [x for x, _ in pairs])
        wav(second, [y for _, y in pairs])
        graph = audio_graph([("0:a:0", 2), ("1:a:0", 2)], len(pairs) / 2 / 48000)
        self.ffmpeg("-i", first, "-i", second, "-filter_complex", graph,
                    "-map", "[mixed]", "-c:a", "pcm_s16le", result)
        self.assertEqual(self.decode(result), tuple(oracle(x, y) for x, y in pairs))

    def test_mono_is_duplicated_and_second_source_delay_is_not_removed(self):
        first, second, result = (self.root / name for name in ("first.wav", "second.wav", "mixed.wav"))
        wav(first, [1000] * 48000, channels=1)
        wav(second, [2000] * 12000, channels=1, rate=24000)
        graph = audio_graph([("0:a:0", 1), ("1:a:0", 1)], 1)
        self.ffmpeg("-i", first, "-itsoffset", "0.25", "-i", second, "-filter_complex", graph,
                    "-map", "[mixed]", "-c:a", "pcm_s16le", result)
        pcm = self.decode(result)
        self.assertEqual(len(pcm), 96000)
        for frame, expected in ((1000, 1000), (20000, oracle(1000, 2000)), (45000, 1000)):
            self.assertEqual(pcm[frame * 2:frame * 2 + 2], (expected, expected))

    def raw_video(self, path, seconds=1, audio=2):
        args = ["-f", "lavfi", "-i", "color=c=red:s=64x64:r=10"]
        for frequency in (440, 880)[:audio]:
            args += ["-f", "lavfi", "-i", f"sine=frequency={frequency}:sample_rate=48000"]
        args += ["-map", "0:v:0"]
        for index in range(audio):
            args += ["-map", f"{index + 1}:a:0"]
        self.ffmpeg(*args, "-t", seconds, "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "pcm_s16le", path)

    def test_two_captured_tracks_finalize_as_one_audio_video_with_common_tail(self):
        source, dest = self.root / "raw.mkv", self.root / "capture.mp4"
        self.raw_video(source)
        finalize_capture(source, dest, 2)
        info = probe_media(dest)
        self.assertEqual([s["codec_type"] for s in info["streams"]], ["video", "audio"])
        video, audio = info["streams"]
        self.assertLess(abs(float(video["duration"]) - float(audio["duration"])), .05)

    def test_missing_requested_track_is_error_and_raw_capture_survives(self):
        source, dest = self.root / "raw.mkv", self.root / "capture.mp4"
        self.raw_video(source, audio=1)
        with self.assertRaisesRegex(RuntimeError, "应采集 2 路"):
            finalize_capture(source, dest, 2)
        self.assertTrue(source.is_file())
        self.assertFalse(dest.exists())

    def test_mid_recording_audio_gap_is_not_hidden_by_a_valid_tail(self):
        raw, result = self.root / "gap.mkv", self.root / "out.mp4"
        self.ffmpeg("-f", "lavfi", "-i", "color=red:s=64x64:r=12:d=4",
                    "-f", "lavfi", "-i", "sine=d=4", "-af", "aselect='not(between(t,1,2))'",
                    "-c:v", "libx264", "-c:a", "pcm_s16le", raw)
        with self.assertRaisesRegex(RuntimeError, "中途断流"):
            finalize_capture(raw, result, 1)
        self.assertTrue(raw.is_file())
        self.assertFalse(result.exists())

    def test_late_audio_start_is_not_hidden_by_padding(self):
        raw, result = self.root / "late.mkv", self.root / "late.mp4"
        for delay in (.25, .8):
            self.ffmpeg("-f", "lavfi", "-i", "color=red:s=64x64:r=12:d=3",
                        "-itsoffset", delay, "-f", "lavfi", "-i", "sine=d=3",
                        "-t", 3, "-c:v", "libx264", "-c:a", "pcm_s16le", raw)
            if delay < .5:
                finalize_capture(raw, result, 1)
                self.assertTrue(result.is_file())
                result.unlink()
            else:
                with self.assertRaisesRegex(RuntimeError, "比画面晚"):
                    finalize_capture(raw, result, 1)
                self.assertTrue(raw.is_file())
                self.assertFalse(result.exists())

    def test_pause_resume_and_stop_save_one_playable_file_without_pause_time(self):
        job = Job("screen-record", {"seconds": "0", "audio-mode": "none"}, self.root)
        command = [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-re",
                   "-f", "lavfi", "-i", "color=c=red:s=64x64:r=10",
                   "-c:v", "libx264", "-tune", "zerolatency", "-pix_fmt", "yuv420p",
                   "-f", "matroska", "placeholder"]
        events, result, errors, segment_durations = [], [], [], []
        job.progress = lambda value, message: events.append(message)
        def worker():
            try:
                result.append(screen_record(job))
            except Exception as exc:
                errors.append(exc)
        def finalize(*args, **kwargs):
            duration = finalize_capture(*args, **kwargs)
            segment_durations.append(duration)
            return duration
        with patch("officertools.engine.media.recording._record_args",
                return_value=(command, self.root / "capture.mp4", 0)), patch(
                "officertools.engine.media.recording.mac_record_args",
                side_effect=lambda job, dest, seconds, fps: [*command[:-1], str(dest)]), patch(
                "officertools.engine.media.recording.finalize_capture", side_effect=finalize):
            thread = threading.Thread(target=worker)
            thread.start()
            time.sleep(.65)
            job.pause.set()
            deadline = time.monotonic() + 5
            while "已暂停，已录片段已保存。" not in events and time.monotonic() < deadline:
                time.sleep(.05)
            try:
                self.assertIn("已暂停，已录片段已保存。", events, errors)
                time.sleep(.8)
                job.pause.clear()
                time.sleep(.65)
            finally:
                job.cancel.set()
                thread.join(timeout=10)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        info = probe_media(result[0].files[0])
        # lavfi readrate can prebuffer frames. Compare actual media clocks:
        # the combined duration must be exactly the two captured intervals,
        # with no extra interval for the deliberately idle paused period.
        self.assertEqual(len(segment_durations), 2)
        self.assertAlmostEqual(float(info["format"]["duration"]), sum(segment_durations), delta=.1)
        self.assertFalse(list(self.root.glob("recording-*")))

    def test_finalize_failure_preserves_previous_playable_segment(self):
        job = Job("screen-record", {"seconds": "1"}, self.root)
        def capture(job, command):
            self.raw_video(Path(command[-1]), audio=0)
            return "complete"
        with patch("officertools.engine.media.recording._record_args",
                return_value=([FFMPEG, "-t", "1", "placeholder"], self.root / "capture.mp4", 1)), patch(
                "officertools.engine.media.recording.mac_record_args",
                side_effect=lambda job, dest, seconds, fps: [FFMPEG, "-t", str(seconds), str(dest)]), patch(
                "officertools.engine.media.recording._capture_segment", side_effect=capture), patch(
                "officertools.engine.media.recording.finalize_capture", side_effect=RuntimeError("封装失败")):
            with self.assertRaisesRegex(RuntimeError, "片段保存在"):
                screen_record(job)
        files = list(self.root.glob("recording-*/*.mkv")) + list(self.root.glob("recording-*/*.mov"))
        self.assertEqual(len(files), 1)
        self.assertTrue(probe_media(files[0])["streams"])

    def test_unfinished_resume_exports_only_the_verified_prefix(self):
        job = Job("screen-record", {"seconds": "0", "audio-mode": "none"}, self.root)
        raws = []

        def capture(job, command):
            path = Path(command[-1])
            self.raw_video(path, audio=0)
            raws.append(path)
            if len(raws) == 1:
                return "pause"
            raise RuntimeError("后续采集断开")

        with patch("officertools.engine.media.recording._record_args",
                return_value=([FFMPEG, "placeholder"], self.root / "capture.mp4", 0)), patch(
                "officertools.engine.media.recording.mac_record_args",
                side_effect=lambda job, dest, seconds, fps: [FFMPEG, str(dest)]), patch(
                "officertools.engine.media.recording._capture_segment", side_effect=capture):
            with self.assertRaisesRegex(RuntimeError, r"(?s)后续采集断开.*已确认的 1 段另存为"):
                screen_record(job)
        self.assertFalse((self.root / "capture.mp4").exists())
        recovered = self.root / "capture-recovered.mp4"
        self.assertTrue(probe_media(recovered)["streams"])
        self.assertEqual(recovered.read_bytes(), raws[0].with_suffix(".mp4").read_bytes())
        self.assertTrue(raws[1].exists())


if __name__ == "__main__":
    unittest.main()
