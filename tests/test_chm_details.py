"""Printing CHM disclosures must preserve the answers and their destinations."""
import tempfile
import unittest
from pathlib import Path

import fitz

from officertools.engine.chm import browser_executable, chapters_to_pdf
from officertools.engine.common import Job


class ChmDetailsTests(unittest.TestCase):
    def check_answers(self, renderer, scripts=False):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        source = root / "问答"
        source.mkdir()
        topics = [("Index", "start.htm"), ("FAQ", "end.htm"), ("Answer", "end.htm#answer")]
        if scripts:
            topics.append(("Generated", "end.htm#late"))
        (source / "contents.hhc").write_text(
            "<ul>" + "".join(f'<li><object><param name="Name" value="{title}">'
                             f'<param name="Local" value="{url}"></object></li>'
                             for title, url in topics) + "</ul>", encoding="utf-8")
        (source / "start.htm").write_text('<p><a href="end.htm#answer">ReadAnswer</a></p>',
                                         encoding="utf-8")
        (source / "end.htm").write_text("""
            <body><p>Questions</p>
            <details name="help" id="q"><summary>First</summary><p>AnswerOne</p>
              <details><summary>More</summary>
                <p style="page-break-before:always" id="answer">DeepAnswer</p>
              </details>
            </details>
            <details name="help" open><summary>Extra</summary><p>AnswerTwo</p>
              <span hidden>HiddenChild</span>
            </details>
            <details hidden><summary>HiddenDirect</summary><p>HiddenBody</p></details>
            <div hidden><details><summary>HiddenAncestor</summary></details></div>
            <details style="display:none"><summary>HiddenCSS</summary></details>
            <noscript>FallbackText</noscript>
            <script>
              setTimeout(() => {
                const state = document.querySelector('#q').open ? 'WasOpen' : 'WasClosed';
                document.body.insertAdjacentHTML('beforeend',
                  '<details name="help"><summary>Late</summary><p id="late">NewAnswer'
                  + state + '</p></details>');
              }, 100);
            </script></body>""", encoding="utf-8")
        original = {p: p.read_bytes() for p in source.iterdir()}
        options = {"chm-renderer": renderer, "chm-toc": "1"}
        if scripts:
            options.update({"chm-scripts": "1", "script-wait": "1"})
        output = root / "chapters.pdf"
        report = chapters_to_pdf(Job("chm-to-pdf", options, root), source, output)
        self.assertEqual({p: p.read_bytes() for p in source.iterdir()}, original)
        self.assertEqual(report["missing_anchors"], [])
        self.assertEqual(report["unresolved"], [])
        with fitz.open(output) as pdf:
            self.assertEqual(len(pdf), 4)
            pages = [2, 3, 4] + ([4] if scripts else [])
            self.assertEqual(pdf.get_toc(), [[1, topic[0], n] for topic, n in zip(topics, pages)])
            self.assertEqual([link["page"] for link in pdf[0].get_links()], [n-1 for n in pages])
            self.assertEqual([link["page"] for link in pdf[1].get_links()], [3])
            self.assertLess(pdf[2].get_text().index("AnswerOne"), pdf[2].get_text().index("More"))
            answer = pdf[3].get_text()
            self.assertIn("DeepAnswer", answer)
            self.assertIn("AnswerTwo", answer)
            text = "".join(p.get_text() for p in pdf)
            self.assertNotIn("Hidden", text)
            if scripts:
                self.assertIn("NewAnswerWasClosed", answer)
                self.assertNotIn("FallbackText", text)
            else:
                self.assertIn("FallbackText", answer)
                self.assertNotIn("NewAnswer", text)

    def test_builtin_prints_disclosures_in_reading_order(self):
        self.check_answers("builtin")

    @unittest.skipUnless(browser_executable(), "Chromium unavailable")
    def test_chromium_prints_named_groups_without_running_scripts(self):
        self.check_answers("chromium")

    @unittest.skipUnless(browser_executable(), "Chromium unavailable")
    def test_chromium_expands_delayed_answers_only_at_print_time(self):
        self.check_answers("chromium", scripts=True)
