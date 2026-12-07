"""UI choices must match the backends actually shipped for each OS."""
import importlib
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from officertools import catalog
from officertools.platform_support import platform_profile


class OcrPlatformTests(unittest.TestCase):
    def test_catalog_and_recognizer_agree_on_every_platform(self):
        from officertools.engine import vlm
        from officertools.engine.common import Job
        import tempfile
        try:
            with tempfile.TemporaryDirectory() as folder:
                for platform, expected in (
                    ("darwin", ("auto", "metal", "opencl", "cpu")),
                    ("win32", ("auto", "vulkan", "cpu")),
                    ("linux", ("auto", "cpu")),
                    ("linux2", ("auto", "cpu")),
                ):
                    with self.subTest(platform=platform), patch.object(sys, "platform", platform), \
                            patch.object(vlm, "model_files"):
                        importlib.reload(catalog)
                        fields = [field for tool in catalog.TOOLS if tool.id.startswith("ocr-")
                                  for field in tool.fields if field.key == "backend"]
                        self.assertTrue(fields)
                        self.assertEqual(vlm.backend_order(), list(expected[1:]))
                        for field in fields:
                            self.assertEqual(field.options, expected)
                        for backend in expected:
                            self.assertEqual(vlm.Recognizer(Job("ocr-image", {"backend": backend}, folder)).backend,
                                             backend)
                        with self.assertRaisesRegex(RuntimeError, "不支持"):
                            vlm.Recognizer(Job("ocr-image", {"backend": "cuda"}, folder))
        finally:
            importlib.reload(catalog)

    def test_linux_catalog_only_offers_shipped_cpu_runtime(self):
        try:
            with patch.object(sys, "platform", "linux"):
                importlib.reload(catalog)
                fields = [field for tool in catalog.TOOLS if tool.id.startswith("ocr-")
                          for field in tool.fields if field.key == "backend"]
                self.assertTrue(fields)
                for field in fields:
                    self.assertEqual(field.options, ("auto", "cpu"))
                    self.assertNotIn("Vulkan", field.help)
        finally:
            importlib.reload(catalog)


class NativeUiPolicyTests(unittest.TestCase):
    def test_mouse_and_trackpad_distances_preserve_platform_behavior(self):
        for platform, delta, expected in (
            ("darwin", -2, 6), ("darwin", 2, -6),
            ("win32", -120, 80), ("win32", 240, -160),
            ("linux", 0, 0), ("linux", 60, -40),
        ):
            with self.subTest(platform=platform, delta=delta):
                self.assertEqual(platform_profile(platform).wheel_distance(SimpleNamespace(delta=delta)), expected)
        for platform in ("darwin", "win32", "linux"):
            profile = platform_profile(platform)
            self.assertEqual(profile.wheel_distance(SimpleNamespace(num=4)), -80)
            self.assertEqual(profile.wheel_distance(SimpleNamespace(num=5)), 80)

    def test_macos_keeps_native_buttons_search_row_and_shortcuts(self):
        mac = platform_profile("darwin")
        self.assertEqual((mac.font_family, mac.ttk_theme), ("PingFang SC", "aqua"))
        self.assertTrue(mac.native_buttons and mac.pdf_search_row and mac.pdf_wheel_changes_page)
        self.assertEqual(mac.shortcuts("f"), ("<Control-f>", "<Command-f>"))
        self.assertEqual(mac.shortcut_label("f"), "⌘ F")
        for platform, family in (("win32", "Microsoft YaHei UI"), ("linux", "Noto Sans CJK SC")):
            profile = platform_profile(platform)
            self.assertEqual((profile.font_family, profile.ttk_theme), (family, "clam"))
            self.assertFalse(profile.native_buttons or profile.pdf_search_row or profile.pdf_wheel_changes_page)
            self.assertEqual(profile.shortcuts("f"), ("<Control-f>",))


if __name__ == "__main__":
    unittest.main()
