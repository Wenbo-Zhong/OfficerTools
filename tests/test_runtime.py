"""Resource environments and process control must survive shared launch setup."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from officertools.engine import common
from officertools.runtime import child_environment, child_spawn_options
from officertools.engine.process_control import WindowsProcessTree


class RuntimeTests(unittest.TestCase):
    def test_linux_resource_paths_and_qwen_libraries_share_the_same_environment(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for relative in ("vendor/lib", "vendor/llama.cpp/cpu", "vendor/llama.cpp/cpu/lib",
                             "vendor/share/poppler", "vendor/etc/fonts",
                             "vendor/ghostscript/share/ghostscript/10.08.0/Resource"):
                (root / relative).mkdir(parents=True, exist_ok=True)
            (root / "vendor/etc/fonts/fonts.conf").write_text("fixture")
            with patch.dict(os.environ, {"LD_LIBRARY_PATH": "/user/lib", "USER_SETTING": "keep"}, clear=True):
                ordinary = child_environment("ffmpeg", root=root, platform="linux")
                qwen = child_environment(root / "vendor/llama.cpp/cpu/llama-server", root=root,
                                         platform="linux", extra_library_dirs=(root / "vendor/llama.cpp/cpu",),
                                         isolated_llama=True)
                self.assertEqual(ordinary["LD_LIBRARY_PATH"],
                                 ":".join([str(root / "vendor/lib"), str(root / "vendor/llama.cpp/cpu/lib"),
                                           "/user/lib"]))
                self.assertEqual(qwen["LD_LIBRARY_PATH"],
                                 ":".join([str(root / "vendor/lib"), str(root / "vendor/llama.cpp/cpu"),
                                           str(root / "vendor/llama.cpp/cpu/lib"), "/user/lib"]))
                for key, relative in (("POPPLER_DATADIR", "vendor/share/poppler"),
                                      ("FONTCONFIG_FILE", "vendor/etc/fonts/fonts.conf"),
                                      ("FONTCONFIG_PATH", "vendor/etc/fonts"),
                                      ("GS_LIB", "vendor/ghostscript/share/ghostscript/10.08.0/Resource")):
                    self.assertEqual(ordinary[key], str(root / relative))
                    self.assertEqual(qwen[key], ordinary[key])
                self.assertEqual(qwen["USER_SETTING"], "keep")
                self.assertEqual(os.environ["LD_LIBRARY_PATH"], "/user/lib")

    def test_explicit_overrides_win_but_qwen_settings_remain_isolated(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(
                os.environ, {"LLAMA_ARG_MODEL_URL": "remote", "LLAMA_SERVER_HOST": "remote",
                             "PATH": "/user/bin"}, clear=True):
            environment = child_environment("llama-server", {
                "FONTCONFIG_PATH": "/chosen/fonts", "LLAMA_ARG_MODEL": "remote",
                "LLAMA_SERVER_PORT": "9999", "LLAMA_KEEP": "local"},
                root=folder, platform="linux", isolated_llama=True)
            self.assertEqual(environment["FONTCONFIG_PATH"], "/chosen/fonts")
            self.assertEqual(environment["PATH"], "/user/bin")
            self.assertEqual(environment["LLAMA_KEEP"], "local")
            self.assertFalse(any(key.startswith(("LLAMA_ARG_", "LLAMA_SERVER_")) for key in environment))

    def test_missing_bundled_paths_preserve_user_environment(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(
                os.environ, {"LD_LIBRARY_PATH": "/user/lib", "FONTCONFIG_PATH": "/user/fonts"}, clear=True):
            self.assertEqual(child_environment("ffmpeg", root=folder, platform="linux"), dict(os.environ))

    def test_windows_poppler_settings_only_apply_to_vendor_library_bins(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {}, clear=True):
            root = Path(folder).resolve()
            environment = child_environment(root / "vendor/Library/bin/pdftoppm.exe", root=root, platform="win32")
            self.assertEqual(environment["POPPLER_DATADIR"], str(root / "vendor/share/poppler"))
            self.assertEqual(environment["FONTCONFIG_PATH"], str(root / "vendor/Library/etc/fonts"))
            self.assertEqual(child_environment(root / "other/bin/pdftoppm.exe", root=root, platform="win32"), {})

    def test_spawn_flags_preserve_windows_suspended_process_tree_setup(self):
        self.assertEqual(child_spawn_options("darwin"), {})
        self.assertEqual(child_spawn_options("linux"), {})
        options = child_spawn_options("win32")
        options.update(WindowsProcessTree.spawn_options)
        self.assertEqual(options["creationflags"], 0x08000000 | 0x00000004)

    def test_run_cmd_passes_overrides_to_a_real_child_without_changing_parent(self):
        with patch.dict(os.environ, {"OFFICERTOOLS_TEST_PARENT": "keep"}):
            output = common.run_cmd([sys.executable, "-c",
                                     "import os,json; print(json.dumps([os.getenv('OFFICERTOOLS_TEST_PARENT'),"
                                     "os.getenv('OFFICERTOOLS_TEST_CHILD')]))"],
                                    env={"OFFICERTOOLS_TEST_CHILD": "中文"})
            self.assertEqual(json.loads(output), ["keep", "中文"])
            self.assertNotIn("OFFICERTOOLS_TEST_CHILD", os.environ)


class RecordingLaunchTests(unittest.TestCase):
    @unittest.skipUnless(common.find_tool(["ffmpeg"]) and common.find_tool(["ffprobe"]), "FFmpeg unavailable")
    def test_capture_pause_finalizes_a_real_playable_segment(self):
        from officertools.engine.media.recording import _capture_segment
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "capture.mp4"
            job = common.Job("screen-record", {}, root)
            job.pause.set()
            reason = _capture_segment(job, [
                common.find_tool(["ffmpeg"]), "-hide_banner", "-loglevel", "error",
                "-re", "-f", "lavfi", "-i", "color=c=red:s=64x64:r=10",
                "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)])
            self.assertEqual(reason, "pause")
            result = common.run_cmd([common.find_tool(["ffprobe"]), "-v", "error",
                                     "-show_entries", "format=duration", "-of", "json", str(path)])
            self.assertGreater(float(json.loads(result)["format"]["duration"]), 0)
            self.assertLess(float(json.loads(result)["format"]["duration"]), 2)


if __name__ == "__main__":
    unittest.main()
