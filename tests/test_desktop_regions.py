"""Virtual monitors, fake processes and generated pixels only. No live capture."""
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image

from officertools.engine.common import Job, find_tool
from officertools.engine.media import recording
from officertools.engine.media.desktop import Monitor, check_region, desktop_region, overlay_geometry


LEFT = Monitor("left", False, -1920, -320, 0, 760)
MAIN = Monitor("main", True, 0, 0, 3840, 2400)
PAIR = (LEFT, MAIN)
FFMPEG = find_tool(["ffmpeg"])


class DesktopRegionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.job = Job("screen-record", {"bbox": "-61,12,131,63", "audio-mode": "none"}, self.root)

    def test_signed_physical_bounds_and_empty_corners(self):
        self.assertEqual(desktop_region(PAIR), (-1920, -320, 5760, 2720))
        self.assertEqual(desktop_region(PAIR, True), (0, 0, 3840, 2400))
        self.assertEqual(overlay_geometry(5760, 2720, -1920, -320), "5760x2720+-1920+-320")
        check_region(PAIR, desktop_region(PAIR))
        check_region(PAIR, (-61, 12, 131, 63))
        for invalid in [(-40, 900, 20, 50), (-1921, 0, 100, 10), (20, -321, 10, 10)]:
            with self.assertRaisesRegex(ValueError, "超出"):
                check_region(PAIR, invalid)

    @patch("sys.platform", "win32")
    @patch.object(recording, "_ffmpeg", return_value="synthetic-only")
    def test_one_clock_for_cross_display_region_and_gif(self, _):
        for gif in (False, True):
            cmd, dest, _ = recording._record_args(self.job, gif)
            self.assertEqual(cmd.count("-i"), 1)
            self.assertEqual(cmd[cmd.index("-i") + 1], "desktop")
            self.assertEqual(cmd[cmd.index("-offset_x") + 1], "-61")
            self.assertEqual(cmd[cmd.index("-offset_y") + 1], "12")
            self.assertIn("131x63", cmd)
            dest.write_bytes(b"existing")
            again = recording._record_args(self.job, gif)[1]
            self.assertNotEqual(again, dest)

    @patch("sys.platform", "win32")
    @patch.object(recording, "windows_monitors", return_value=(MAIN,))
    def test_selection_before_resolution_change_is_stale_even_if_it_still_fits(self, _):
        self.job.opts["bbox"] = "0,0,1920,1080"
        self.job.selected_layout = (Monitor("main", True, 0, 0, 1920, 1080),)
        with self.assertRaisesRegex(ValueError, "重新选择"):
            recording._desktop_layout(self.job, ["gdigrab"])
        self.job.selected_layout = None
        self.assertEqual(recording._desktop_layout(self.job, ["gdigrab"]), (MAIN,))

    @unittest.skipUnless(FFMPEG, "FFmpeg unavailable")
    def test_odd_sized_seam_is_not_resampled(self):
        with patch("sys.platform", "win32"), patch.object(recording, "_ffmpeg", return_value=FFMPEG):
            args, _, _ = recording._record_args(self.job, False)
        frame = Image.new("RGB", (131, 63), (36, 95, 221))
        frame.paste((250, 45, 18), (0, 0, 61, 63))
        frame.putpixel((130, 62), (128, 255, 0))
        # Extract only the video filter. Never pass a capture device to FFmpeg.
        cmd = [FFMPEG, "-v", "error", "-f", "rawvideo", "-s", "131x63", "-pix_fmt", "rgb24",
               "-i", "pipe:0", "-vf", args[args.index("-vf") + 1], "-frames:v", "1",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
        got = subprocess.run(cmd, input=frame.tobytes(), stdout=subprocess.PIPE, check=True, timeout=20)
        expected = Image.new("RGB", (132, 64))
        expected.paste(frame)
        self.assertEqual(got.stdout, expected.tobytes())

    def test_disconnect_requests_graceful_end(self):
        child = MagicMock(returncode=0)
        child.wait.side_effect = subprocess.TimeoutExpired("fake", .2)
        child.poll.return_value = 0
        with patch.object(recording, "_ffmpeg", return_value="fake"), \
                patch.object(recording, "windows_monitors", return_value=(MAIN,)), \
                patch.object(recording.time, "monotonic", side_effect=[0, .6, .6]), \
                patch.object(recording.subprocess, "Popen", return_value=child):
            reason = recording._capture_segment(self.job, ["fake"], layout=PAIR)
        self.assertEqual(reason, "display-change")
        child.communicate.assert_called_once_with(input=b"q\n", timeout=15)
        child.kill.assert_not_called()

    def test_resume_never_silently_records_different_geometry(self):
        def first_segment(job, command, layout):
            self.assertEqual(layout, PAIR)
            Path(command[-1]).write_bytes(b"synthetic")
            return "pause"

        def finalize(part, dest, *args, **kw):
            dest.write_bytes(part.read_bytes())
            return .2

        with patch("sys.platform", "win32"), patch.object(recording, "_ffmpeg", return_value="fake"), \
                patch.object(recording, "windows_monitors", side_effect=[PAIR, PAIR, (MAIN,)]), \
                patch.object(recording, "_capture_segment", side_effect=first_segment) as capture, \
                patch.object(recording, "finalize_capture", side_effect=finalize):
            result = recording.screen_record(self.job)
        self.assertIn("显示器布局已变化", result.message)
        self.assertEqual(capture.call_count, 1)
        self.assertEqual(result.files[0].read_bytes(), b"synthetic")
