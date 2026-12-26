import io
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from officertools import main
from officertools.engine import dispatch


class CliOutputTests(unittest.TestCase):
    def test_windows_redirected_western_stream_preserves_chinese_output(self):
        output = io.BytesIO()
        errors = io.BytesIO()
        stdout = io.TextIOWrapper(output, encoding="cp1252")
        stderr = io.TextIOWrapper(errors, encoding="cp1252")
        result = SimpleNamespace(message="已导出 1 页。", files=[Path("中文目录/扫描.pdf")])
        with patch.object(main.sys, "platform", "win32"), \
                patch.object(main.sys, "stdout", stdout), \
                patch.object(main.sys, "stderr", stderr), \
                patch.object(dispatch, "run", return_value=result):
            main._cli("pdf-to-image", [])
            stderr.write("中文错误")
            stdout.flush()
            stderr.flush()
        expected = os.linesep.join(("已导出 1 页。", str(Path("中文目录") / "扫描.pdf"), ""))
        self.assertEqual(output.getvalue(), expected.encode("utf-8"))
        self.assertEqual(errors.getvalue().decode("utf-8"), "中文错误")

    def test_windows_cli_accepts_in_memory_output(self):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with patch.object(main.sys, "platform", "win32"), \
                patch.object(main.sys, "stdout", stdout), \
                patch.object(main.sys, "stderr", stderr):
            main._cli("", [])
        self.assertIn("用法:", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
