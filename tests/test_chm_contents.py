"""CHM outline, missing chapter and printed contents page alignment."""
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fitz
from lxml import html

from officertools.engine.chm import browser_executable, chapters_to_pdf
from officertools.engine.common import Job


class ChmContentsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "解包"
        self.source.mkdir()
        fixtures = Path(__file__).resolve().parents[1] / "docs/evidence-1221/chm"
        for name in ("a.hhc", "a.htm", "b.htm"):
            shutil.copyfile(fixtures / name, self.source / name)

    def render(self, **kwargs):
        output = self.root / "chapters.pdf"
        report = chapters_to_pdf(Job("chm-to-pdf", kwargs, self.root), self.source, output)
        pdf = fitz.open(output)
        self.addCleanup(pdf.close)
        return pdf, report

    def test_print_toc_matches_original_page_order_and_preserves_real_links(self):
        pdf, report = self.render(**{"chm-toc": "1", "chm-toc-title": "索引 <A&B>"})
        self.assertEqual(report["toc_pages"], 1)
        self.assertEqual(report["missing"], [])
        with fitz.open(Path(__file__).resolve().parents[1] / "docs/evidence-1221/chm/toc.pdf") as original:
            self.assertEqual(len(pdf), len(original))
            self.assertEqual(pdf.get_toc(), original.get_toc())
        text = pdf[0].get_text().replace(" ", "")
        for item in ("索引", "<A&B>", "Chaptera", "Chapterb", "2", "3"):
            self.assertIn(item, text)
        self.assertEqual([link["page"] for link in pdf[0].get_links()], [1, 2])
        self.assertIn("Initial", pdf[1].get_text())
        self.assertNotIn("Immediate", pdf[1].get_text())
        self.assertEqual(pdf[1].get_links()[0]["page"], 2)
        self.assertIn("Second", pdf[2].get_text())

    def test_missing_chapter_bookmark_and_blank_page_can_be_kept(self):
        (self.source / "b.htm").unlink()
        pdf, report = self.render(**{"chm-keep-missing": "1"})
        self.assertEqual(report["missing"], ["b.htm"])
        self.assertEqual(report["toc_pages"], 0)
        self.assertEqual(len(pdf), 2)
        self.assertEqual(pdf.get_toc(), [[1, "Chaptera", 1], [1, "Chapterb", 2]])
        self.assertFalse(pdf[1].get_text().strip())
        self.assertEqual(len(report["unresolved"]), 1)

    def test_missing_default_no_blank_and_script_fallback(self):
        (self.source / "b.htm").unlink()
        (self.source / "a.htm").write_text(
            '<body><noscript>Fallback</noscript><script>document.write("Ignored")</script></body>',
            encoding="utf-8")
        pdf, report = self.render()
        self.assertEqual(len(pdf), 1)
        self.assertEqual(report["missing"], ["b.htm"])
        self.assertIn("Fallback", pdf[0].get_text())
        self.assertNotIn("Ignored", pdf[0].get_text())

    @unittest.skipUnless(browser_executable(), "Chromium unavailable")
    def test_chromium_script_fallback_and_links_after_contents(self):
        (self.source / "b.htm").write_text(
            '<body><p id="end">Target</p><noscript>Offline</noscript>'
            '<script>document.write("Dynamic")</script></body>', encoding="utf-8")
        pdf, report = self.render(**{"chm-renderer": "chromium", "chm-toc": "1"})
        self.assertEqual(report["unresolved"], [])
        self.assertEqual(pdf[1].get_links()[0]["page"], 2)
        self.assertIn("Offline", pdf[2].get_text())
        self.assertNotIn("Dynamic", pdf[2].get_text())

    def test_named_office_css_rules_do_not_swallow_later_styles(self):
        (self.source / "old.css").write_text(
            '@page Section1\n {mso-header-margin:36.0pt;}\n'
            '@list l0:level1 {mso-level-number-position:left;}\n'
            '.hide {display:none}', encoding="utf-8")
        (self.source / "a.htm").write_text(
            '<link rel="stylesheet" href="OLD.CSS"><p class="hide">Hidden</p><p>Visible</p>',
            encoding="utf-8")
        pdf, _ = self.render()
        self.assertIn("Visible", pdf[0].get_text())
        self.assertNotIn("Hidden", pdf[0].get_text())

    def test_many_chapters_keep_all_destinations_and_nested_levels(self):
        items = []
        for i in range(61):
            name = "part{}.htm".format(i)
            (self.source / name).write_text("<p>Body {}</p>".format(i), encoding="utf-8")
            items.append('<li><object><param name="Name" value="Topic {}">'
                         '<param name="Local" value="{}"></object>'.format(i, name))
        (self.source / "a.hhc").write_text("<ul>"+items[0]+"<ul>"+"".join(items[1:])+"</ul></ul>", encoding="utf-8")
        pdf, report = self.render(**{"chm-toc": "1"})
        first = report["toc_pages"]
        self.assertGreater(first, 1)
        toc = pdf.get_toc()
        self.assertEqual(toc[1], [2, "Topic 1", first+2])
        self.assertEqual(len(toc), 63)
        self.assertEqual([link["page"] for i in range(first) for link in pdf[i].get_links()],
                         [row[2]-1 for row in toc])
        self.assertIn("Body 60", pdf[first+60].get_text())
        self.assertEqual(pdf[first+61].get_links()[0]["page"], first+62)

    @unittest.skipUnless(browser_executable(), "Chromium unavailable")
    def test_chromium_late_append_and_replaced_body_survive_print_boundary(self):
        (self.source / "a.htm").write_text(
            '<body>Initial<script>setTimeout(()=>{const p=document.createElement("p");'
            'p.textContent="LateAppend";document.body.appendChild(p)},150);'
            'setTimeout(()=>{document.body.append("AfterBudget")},10000)</script></body>', encoding="utf-8")
        (self.source / "b.htm").write_text(
            '<body>Temporary<script>setTimeout(()=>{document.body.innerHTML='
            '"<h2>ReplacedBody</h2>"},150)</script></body>', encoding="utf-8")
        before = {path: path.read_bytes() for path in self.source.iterdir()}
        pdf, report = self.render(**{"chm-renderer": "chromium", "chm-scripts": "1", "script-wait": "1"})
        self.assertEqual(report["script_chapters"], 2)
        self.assertEqual(len(pdf), 2)
        self.assertEqual(pdf[0].get_text().split(), ["Initial", "LateAppend"])
        self.assertEqual(pdf[1].get_text().split(), ["ReplacedBody"])
        self.assertEqual({path: path.read_bytes() for path in self.source.iterdir()}, before)

    def test_same_file_topics_keep_nested_bookmarks_without_repeating_pages(self):
        def topic(title, local):
            return ('<li><object><param name="Name" value="{}">'
                    '<param name="Local" value="{}"></object>').format(title, local)
        (self.source / "a.hhc").write_text(
            "<ul>" + topic("First", "a.htm") + "<ul>" + topic("Details", "A.htm#sub%2D1") +
            topic("Broken", "a.htm#absent") + "</ul>" + topic("Other", "b.htm") + "</ul>",
            encoding="utf-8")
        (self.source / "a.htm").write_text(
            '<h1>Start</h1>' + '<p>Body line</p>' * 58 +
            '<h2 id="sub-1">TopicTarget</h2>', encoding="utf-8")
        pdf, report = self.render(**{"chm-toc": "1"})
        target, = [(p.number, p.search_for("TopicTarget")[0]) for p in pdf if p.search_for("TopicTarget")]
        self.assertGreater(target[0], 1)
        self.assertEqual(pdf.get_toc(), [[1, "First", 2], [2, "Details", target[0]+1],
                                         [2, "Broken", 2], [1, "Other", len(pdf)]])
        self.assertEqual(report["missing_anchors"], ["a.htm#absent"])
        self.assertEqual([entry["page"] for entry in pdf[0].get_links()], [1, target[0], 1, len(pdf)-1])
        self.assertAlmostEqual(pdf[0].get_links()[1]["to"].y, target[1].y0, delta=12)
        self.assertAlmostEqual(pdf.get_toc(simple=False)[1][3]["to"].y, target[1].y0, delta=12)

    def test_archive_root_toc_and_links_from_nested_chapter(self):
        (self.source / "a.hhc").unlink()
        nested = self.source / "docs"
        nested.mkdir()
        (nested / "contents.hhc").write_text(
            '<ul><li><object><param name="Name" value="Nested"><param name="Local" value="start.htm"></object>'
            '<li><object><param name="Name" value="Root"><param name="Local" value="/B.htm#topic"></object>'
            '<li><object><param name="Name" value="Other"><param name="Local" value="\\A.htm"></object></ul>',
            encoding="utf-8")
        (nested / "start.htm").write_text('<p><a href="/B.htm#topic">Goto</a></p>', encoding="utf-8")
        (self.source / "b.htm").write_text('<h2 id="topic">Target</h2>', encoding="utf-8")
        (self.source / "a.htm").write_text('<p>End</p>', encoding="utf-8")
        pdf, report = self.render()
        self.assertEqual(pdf.get_toc(), [[1, "Nested", 1], [1, "Root", 2], [1, "Other", 3]])
        self.assertEqual(report["unresolved"], [])
        self.assertEqual(pdf[0].get_links()[0]["page"], 1)

    @unittest.skipUnless(browser_executable(), "Chromium unavailable")
    def test_chromium_toc_points_to_script_generated_anchor(self):
        (self.source / "b.htm").unlink()
        (self.source / "a.hhc").write_text(
            '<ul><li><object><param name="Name" value="First"><param name="Local" value="a.htm"></object>'
            '<li><object><param name="Name" value="Late"><param name="Local" value="a.htm#late"></object></ul>',
            encoding="utf-8")
        (self.source / "a.htm").write_text(
            '<body>Initial<script src="LATE.js"></script></body>', encoding="utf-8")
        (self.source / "late.js").write_text(
            'setTimeout(()=>{const p=document.createElement("p");p.style.breakBefore="page";'
            'p.id="late";p.textContent="DelayedTarget";document.body.appendChild(p)},150)',
            encoding="utf-8")
        pdf, report = self.render(**{"chm-renderer": "chromium", "chm-scripts": "1",
                                     "script-wait": "1", "chm-toc": "1"})
        self.assertEqual(len(pdf), 3)
        self.assertEqual(pdf.get_toc(), [[1, "First", 2], [1, "Late", 3]])
        self.assertEqual(report["missing_anchors"], [])
        self.assertEqual([entry["page"] for entry in pdf[0].get_links()], [1, 2])
        self.assertIn("DelayedTarget", pdf[2].get_text())

    def test_chromium_offline_policy_and_failed_print_restore_source(self):
        source = self.source / "a.htm"
        original = (b'<meta http-equiv="Refresh" content="0;url=https://offline.invalid/">'
                    b'<body><script>document.write("Script")</script>Text</body>')
        source.write_bytes(original)

        def inspect(_args):
            tree = html.document_fromstring(source.read_bytes())
            meta = tree.find("head")[0]
            self.assertEqual(meta.get("http-equiv"), "Content-Security-Policy")
            self.assertFalse(tree.xpath('//meta[@http-equiv="Refresh"]'))
            policy = meta.get("content")
            for clause in ("default-src 'none'", "object-src 'none'", "form-action 'none'", "script-src 'none'"):
                self.assertIn(clause, policy)
            self.assertNotIn("https:", policy)
            self.assertNotIn("http:", policy)
            return ""

        with patch("officertools.engine.chm.browser_executable", return_value="chromium"), \
                patch("officertools.engine.chm.run_cmd", side_effect=inspect) as command:
            with self.assertRaisesRegex(RuntimeError, "浏览器未生成章节 PDF"):
                self.render(**{"chm-renderer": "chromium"})
            command.assert_called_once()
        self.assertEqual(source.read_bytes(), original)
        self.assertFalse((self.root / "chapters.pdf").exists())
