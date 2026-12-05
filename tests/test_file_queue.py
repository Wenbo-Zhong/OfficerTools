from pathlib import Path
import tempfile
import unittest

from officertools.file_queue import merge_paths, read_file_list


class FileQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.first, self.second = self.root / "中文 图像.dcm", self.root / "#第二张.dcm"
        self.first.write_bytes(b"first")
        self.second.write_bytes(b"second")
        self.list = self.root / "list.txt"

    def tearDown(self):
        self.temp.cleanup()

    def test_text_encodings_quotes_and_relative_paths_preserve_order(self):
        text = '"中文 图像.dcm"\r\n\r\n#第二张.dcm\r\n'
        for encoding in ("utf-8-sig", "utf-16", "gb18030"):
            with self.subTest(encoding=encoding):
                self.list.write_bytes(text.encode(encoding))
                self.assertEqual(read_file_list(self.list), [str(self.first.resolve()), str(self.second.resolve())])

    def test_merge_keeps_existing_order_and_deduplicates_resolved_paths(self):
        current = [str(self.second)]
        incoming = [str(self.first), str(self.second), str(self.root / "." / self.first.name)]
        self.assertEqual(merge_paths(current, incoming), [str(self.second), str(self.first)])
        self.assertEqual(current, [str(self.second)])

    def test_missing_file_reports_line_and_returns_no_partial_queue(self):
        self.list.write_text("中文 图像.dcm\n\nmissing.dcm\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "原队列已保留"):
            read_file_list(self.list)
        with self.assertRaisesRegex(ValueError, "第 3 行"):
            read_file_list(self.list)
        self.list.write_text("subfolder\n", encoding="utf-8")
        (self.root / "subfolder").mkdir()
        with self.assertRaisesRegex(ValueError, "找不到文件"):
            read_file_list(self.list)

    def test_shell_syntax_in_filename_is_literal(self):
        path = self.root / "$(touch marker).dcm"
        path.write_bytes(b"literal")
        self.list.write_text(path.name, encoding="utf-8")
        self.assertEqual(read_file_list(self.list), [str(path.resolve())])
        self.assertFalse((self.root / "marker").exists())

    def test_empty_binary_and_unrepresentable_queue_paths_are_rejected(self):
        for data, message in ((b"\n\n", "清单为空"), (b"a\0b", "无法读取"),
                              (b"a|b.dcm", "队列分隔符")):
            self.list.write_bytes(data)
            with self.assertRaisesRegex(ValueError, message):
                read_file_list(self.list)


if __name__ == "__main__":
    unittest.main()
