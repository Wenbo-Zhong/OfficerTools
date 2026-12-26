"""CHM outline, missing chapter and printed contents page alignment."""
import shutil
import tempfile
import unittest
from pathlib import Path

import fitz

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
