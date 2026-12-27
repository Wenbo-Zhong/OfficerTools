"""Interrupted capture recovery. All input is generated, no device is opened."""
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from officertools.engine.common import Job, find_tool
from officertools.engine.media import recording
from officertools.engine.media.recording_output import media_duration, probe_media


FFMPEG = find_tool(["ffmpeg"])


@unittest.skipUnless(FFMPEG and find_tool(["ffprobe"]), "FFmpeg and FFprobe required")
class FirstSegmentRecoveryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def generated_mkv(self, audio=True, gap=False):
        # stdout is not seekable. This produces a valid H.264/PCM stream
        # without a duration at the head, like a writer stopped before close.
        args = [FFMPEG, "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                "color=c=red:size=96x64:rate=12:duration=3"]
        if audio:
            args += ["-f", "lavfi", "-i", "anullsrc=cl=stereo:r=44100:d=3"]
        if gap:
            args += ["-af", "aselect='not(between(t,1,2))'"]
        args += ["-c:v", "libx264", "-threads", "1", "-tune", "zerolatency",
                 "-c:a", "pcm_s16le", "-f", "matroska", "pipe:1"]
        return subprocess.run(args, capture_output=True, check=True, timeout=30).stdout

    def disconnect(self, payload, channels=1):
        job = Job("screen-record", {"seconds": "0", "audio-mode": "none"}, self.root)

        def fail(_job, command):
            self.assertEqual(command[0], "generated-only")
            Path(command[-1]).write_bytes(payload)
            raise RuntimeError("模拟设备断开")

        with patch.object(recording, "sys", SimpleNamespace(platform="win32")), \
                patch.object(recording, "selected_audio", return_value=["synthetic"] * channels), \
                patch.object(recording, "_record_args",
                             return_value=(["generated-only", "unused"], self.root / "capture.mp4", 0)), \
                patch.object(recording, "_capture_segment", side_effect=fail):
            with self.assertRaisesRegex(RuntimeError, "模拟设备断开") as error:
                recording.screen_record(job)
        source, = self.root.glob("recording-*/00000.mkv")
        self.assertEqual(source.read_bytes(), payload)
        self.assertFalse((self.root / "capture.mp4").exists())
        self.assertIn(str(source.parent), str(error.exception))
        return source, str(error.exception)

    def test_durationless_first_segment_is_recovered_but_job_still_fails(self):
        previous = self.root / "capture-interrupted.mp4"
        previous.write_bytes(b"existing")
        source, error = self.disconnect(self.generated_mkv())
        info = probe_media(source)
        with self.assertRaises(RuntimeError):
            media_duration(info, info["streams"][0])
        self.assertEqual(previous.read_bytes(), b"existing")
        self.assertIn("不完整", error)
        saved, = (p for p in self.root.glob("capture-interrupted*.mp4") if p != previous)
        self.assertIn(str(saved), error)
        video, audio = probe_media(saved)["streams"]
        self.assertEqual([video["codec_type"], audio["codec_type"]], ["video", "audio"])
        self.assertAlmostEqual(media_duration({}, video), 3, delta=.05)
        self.assertAlmostEqual(media_duration({}, audio), 3, delta=.05)
        pixels = subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-xerror", "-i", str(saved),
                                 "-map", "0:v", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"],
                                capture_output=True, check=True, timeout=30).stdout
        self.assertEqual(len(pixels), 36*96*64*3)
        self.assertGreater(pixels[0], 240)

    def test_missing_audio_is_not_published_as_recovery(self):
        _, error = self.disconnect(self.generated_mkv(audio=False))
        self.assertIn("应采集 1 路", error)
        self.assertFalse(list(self.root.glob("*.mp4")))

    def test_irregular_timeline_is_not_published_as_recovery(self):
        _, error = self.disconnect(self.generated_mkv(gap=True))
        self.assertIn("中途断流", error)
        self.assertFalse(list(self.root.glob("*.mp4")))

    def test_invalid_input_keeps_original_cause_and_bytes(self):
        _, error = self.disconnect(b"invalid media bytes")
        self.assertIn("未能恢复", error)
        self.assertFalse(list(self.root.glob("*.mp4")))

    def test_unbounded_synthetic_source_ending_without_stop_is_not_success(self):
        job = Job("screen-record", {"seconds": "0", "audio-mode": "none"}, self.root)
        # Exercise the normal subprocess boundary using only a finite lavfi
        # source. A disconnected input can return EOF with exit code zero.
        cmd = [FFMPEG, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=64x64:r=10:d=1",
               "-c:v", "libx264", "-threads", "1", "-tune", "zerolatency", "unused"]
        with patch.object(recording, "sys", SimpleNamespace(platform="win32")), \
                patch.object(recording, "_record_args", return_value=(cmd, self.root / "capture.mp4", 0)):
            with self.assertRaisesRegex(RuntimeError, "意外结束"):
                recording.screen_record(job)
        self.assertFalse((self.root / "capture.mp4").exists())
        source, = self.root.glob("recording-*/00000.mkv")
        saved = self.root / "capture-interrupted.mp4"
        for path in (source, saved):
            info = probe_media(path)
            self.assertEqual([s["codec_type"] for s in info["streams"]], ["video"])
            self.assertAlmostEqual(media_duration(info, info["streams"][0]), 1, delta=.05)
