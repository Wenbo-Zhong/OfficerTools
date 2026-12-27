"""An expected input error must terminate a --run process without a GUI."""
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from officertools.main import main


class CommandRejectionTests(unittest.TestCase):
    def test_validation_error_does_not_enter_the_event_loop(self):
        for error in (ValueError("无法修补"), FileNotFoundError("文件不存在")):
            with self.subTest(error=error), patch("officertools.main._cli", side_effect=error), \
                    patch("sys.stderr", new_callable=io.StringIO) as stream:
                with self.assertRaises(SystemExit) as result:
                    main(["--tool-exe", "PDF图片水印移除", "--run"])
                self.assertEqual(result.exception.code, 1)
                self.assertIn(str(error), stream.getvalue())
        with patch("officertools.main._cli", side_effect=AssertionError("unexpected")):
            with self.assertRaisesRegex(AssertionError, "unexpected"):
                main(["pdf-merge", "--run"])

    def test_missing_file_exits_nonzero_with_a_readable_error(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = subprocess.run(
                [sys.executable, "-B", "-m", "officertools", "--tool-exe", "PDF图片水印移除",
                 "--run", "match=scan-repair", "file="+str(root/"不存在.pdf"), "--out="+str(root/"out")],
                stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 1)
            self.assertIn("处理失败", result.stderr.decode("utf8"))
            self.assertNotIn(b"Traceback", result.stderr)
            self.assertFalse(list(root.rglob("*.pdf")))
