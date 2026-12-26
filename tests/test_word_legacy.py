import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fitz
from docx import Document

from officertools.catalog import BY_ID
from officertools.engine.common import Cancelled, Job
from officertools.engine.dispatch import run
from officertools.engine.office import _soffice


class LegacyWordTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.pdf = self.root / "中文 路径.pdf"
        self.out = self.root / "导出"
        with fitz.open() as pdf:
            for text in ("Not requested", "Selectable title"):
                pdf.new_page().insert_text((36, 50), text)
            pdf.save(self.pdf)

    def job(self, fmt="doc", mode="flow"):
        options = {"file": str(self.pdf), "word-mode": mode, "ranges": "2"}
        if fmt:
            options["word-format"] = fmt
        return Job("pdf-to-word", options, self.out)

    def test_default_uses_direct_docx_and_does_not_replace_prior_output(self):
        field = next(f for f in BY_ID["pdf-to-word"].fields if f.key == "word-format")
        self.assertEqual(field.default, "docx")
        with patch("officertools.engine.office._soffice", return_value=None):
            a = run(self.job(None)).files[0]
            self.assertIn("Selectable title", "".join(p.text for p in Document(a).paragraphs))
            before = a.read_bytes()
            b = run(self.job("docx")).files[0]
            self.assertNotEqual(a, b)
            self.assertEqual(a.read_bytes(), before)
            with self.assertRaisesRegex(RuntimeError, "文档转换"):
                run(self.job())
            with self.assertRaisesRegex(ValueError, "docx"):
                run(self.job("unknown"))
            self.assertEqual(set(self.out.iterdir()), {a, b})

    def test_invalid_binary_and_cancellation_publish_nothing(self):
        def invalid(args, **kwargs):
            folder = Path(args[args.index("--outdir") + 1])
            (folder / "input.doc").write_bytes(b"PK not a binary Word document")
            return ""
        with patch("officertools.engine.office._soffice", return_value="converter"), \
                patch("officertools.engine.office.run_cmd", side_effect=invalid):
            with self.assertRaisesRegex(RuntimeError, "有效的旧版 DOC"):
                run(self.job())
            job = self.job()
            job.progress = lambda n, msg: job.cancel.set() if "旧版 DOC" in msg else None
            with self.assertRaises(Cancelled):
                run(job)
        self.assertFalse(list(self.out.iterdir()))

    @unittest.skipUnless(_soffice(), "Local document converter unavailable")
    def test_both_layouts_roundtrip_real_doc_and_keep_page_range(self):
        paths = []
        for mode in ("flow", "positioned"):
            path, = run(self.job(mode=mode)).files
            self.assertEqual(path.suffix, ".doc")
            self.assertEqual(path.read_bytes()[:8], bytes.fromhex("D0CF11E0A1B11AE1"))
            paths.append(path)
            back, = run(Job("office-convert", {"files": str(path), "fmt": "pdf"},
                            self.root / mode)).files
            with fitz.open(back) as pdf:
                self.assertEqual(len(pdf), 1)
                self.assertIn("Selectable title", pdf[0].get_text())
                self.assertNotIn("Not requested", pdf[0].get_text())
        self.assertEqual(len(set(paths)), 2)
        self.assertEqual(set(paths), set(self.out.iterdir()))
