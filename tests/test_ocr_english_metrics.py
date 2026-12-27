"""Transcription scoring uses no inference runtime, model, or GPU."""
import contextlib
import hashlib
import io
import itertools
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from tools import verify_ocr_english as bench


def scalar_distance(a, b):
    """Independent textbook recurrence for checking the bit-vector implementation."""
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, row = row, [i]
        for j, y in enumerate(b, 1):
            row.append(min(prev[j]+1, row[-1]+1, prev[j-1]+(x != y)))
    return row[-1]


class EnglishMetricTests(unittest.TestCase):
    def test_distance_matches_independent_dp_short_long_and_unicode(self):
        words = ["".join(p) for n in range(5) for p in itertools.product("a!", repeat=n)]
        for a, b in itertools.product(words, repeat=2):
            self.assertEqual(bench.edit_distance(a, b), scalar_distance(a, b))
        for a, b in [("kitten", "sitting"), ("a"*65+"文", "文"+"a"*72),
                     ("☃ABé"*83, "☃A e\u0301B"*50), ("one\ntwo", "two\none")]:
            expected = scalar_distance(a, b)
            self.assertEqual(bench.edit_distance(a, b), expected)
            self.assertEqual(bench.edit_distance(b, a), expected)
        self.assertEqual(bench.edit_distance("ab", "ba"), 2)

    def test_only_whitespace_changes_in_second_score(self):
        result = bench.metrics(" \tA\r\nB, C!\t ", "\n A\u00a0B,C!\r\n")
        self.assertEqual(result["raw"]["reference_chars"], 7)
        self.assertEqual(result["raw"]["edits"], 2)
        self.assertEqual(result["no_whitespace"]["reference_chars"], 5)
        self.assertEqual(result["no_whitespace"]["cer"], 0)
        self.assertEqual(bench.metrics("x—", "X-")["no_whitespace"]["cer"], 1)
        self.assertEqual(bench.metrics("a", "aaaa")["raw"]["cer"], 3)
        self.assertEqual(bench.metrics("a", "aaaa")["raw"]["accuracy"], -2)
        with self.assertRaises(ValueError):
            bench.metrics(" \n\t", "a")

    def test_strip_only_the_matching_product_header(self):
        self.assertEqual(bench.transcript(b"\xef\xbb\xbf===== page.tif =====\r\nA\r\nB", "page"),
                         ("A\nB", True))
        self.assertEqual(bench.transcript(b"first\nsecond", "page"), ("first\nsecond", False))
        with self.assertRaisesRegex(ValueError, "header"):
            bench.transcript(b"===== other.tif =====\na", "page")

    def test_missing_error_empty_and_unweighted_average_trap(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            source = {"reference": "ab"}
            missing = bench.score_page(folder, "p", source)
            self.assertEqual(missing["state"], "missing")
            self.assertNotIn("raw", missing)
            (folder / "run.json").write_text('{"error":"RuntimeError","seconds":0.25}', "utf-8")
            failed = bench.score_page(folder, "p", source)
            self.assertEqual(failed["state"], "error")
            self.assertEqual(failed["seconds"], .25)
            (folder / "run.json").unlink()
            for raw in (b"", b"===== p.tif =====\r\n \t\r\n"):
                (folder / "ocr.txt").write_bytes(raw)
                empty = bench.score_page(folder, "p", source)
                self.assertEqual(empty["state"], "empty")
                self.assertEqual(empty["no_whitespace"]["cer"], 1)
            (folder / "ocr.txt").write_bytes(b"longer")
            good = bench.score_page(folder, "p", {"reference": "longer"})
            total = bench.summarize([empty, good])
            self.assertEqual(total["raw"]["cer"], .25)
            self.assertNotIn("seconds", total)
            incomplete = bench.summarize([good, empty, missing, failed])
            self.assertEqual(incomplete, {"ok": 1, "missing": 1, "empty": 1, "error": 1})

    def test_changes_to_the_image_transcript_or_output_are_detected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for file in ("source.json", *(s+ext for s in bench.SAMPLES for ext in (".tif", ".txt"))):
                shutil.copyfile(bench.FIXTURES / file, root / file)
            data = bench.load_fixtures(root)
            for path in (root / "phototest.tif", root / "8087_054.3B.txt"):
                original = path.read_bytes()
                path.write_bytes(original + b"!")
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    bench.load_fixtures(root)
                path.write_bytes(original)
            (root / "ocr.txt").write_bytes(b"old")
            source = data["phototest"]
            metadata = {"output_sha256": hashlib.sha256(b"old").hexdigest(),
                        "tif_sha256": source["tif_sha256"], "txt_sha256": source["txt_sha256"]}
            (root / "run.json").write_text(json.dumps(metadata), "utf-8")
            self.assertEqual(bench.score_page(root, "phototest", source)["state"], "ok")
            (root / "ocr.txt").write_bytes(b"new")
            with self.assertRaisesRegex(ValueError, "Output SHA-256"):
                bench.score_page(root, "phototest", source)

    def test_verification_replays_text_and_metadata_without_starting_an_engine(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            folder = root / "evidence"
            for sample in bench.SAMPLES:
                path = folder / sample / "reviewed"
                path.mkdir(parents=True)
                (path / "ocr.txt").write_text(f"===== {sample}.tif =====\nExample", "utf-8")
                status = "Qwen 推理使用 Vulkan1 · Test GPU。"
                (path / "run.json").write_text(json.dumps({"seconds": 2.5, "status": status}), "utf-8")
            report = root / "summary.json"
            before = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
            args = ["--verify-only", str(folder), "--engines", "reviewed", "--report", str(report)]
            with patch.object(bench, "run_pages", side_effect=AssertionError("no inference")), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(bench.main(args), 0)
                with self.assertRaises(SystemExit):
                    bench.main(args)
                with self.assertRaises(SystemExit):
                    bench.main(args[:-1] + [str(folder / "report.json")])
                with self.assertRaises(SystemExit):
                    bench.main(["--run", str(root / "new"), "--root", str(root),
                                "--engines", "qwen", "qwen"])
                self.assertEqual(bench.main(["--verify-only", str(folder)]), 1)
            self.assertEqual(before, {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()})
            result = json.loads(report.read_bytes())
            self.assertEqual(result["totals"]["reviewed"]["seconds"], 7.5)
            self.assertEqual(result["totals"]["reviewed"]["no_whitespace"]["reference_chars"], 6813)
            for page in result["pages"].values():
                row = page["engines"]["reviewed"]
                self.assertEqual(row["device"], "Vulkan1 · Test GPU")
                self.assertTrue(row["header_removed"])

    def test_cpu_fallback_is_not_reported_as_gpu(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "ocr.txt").write_bytes(b"test")
            info = {"status": "Qwen 推理使用 CPU。Vulkan 加载失败，已回退到 CPU。"}
            (folder / "run.json").write_text(json.dumps(info), "utf-8")
            result = bench.score_page(folder, "p", {"reference": "test"})
            self.assertEqual(result["device"], "CPU")
            self.assertIsNone(result["seconds"])
            info.update(seconds=-1)
            (folder / "run.json").write_text(json.dumps(info), "utf-8")
            with self.assertRaisesRegex(ValueError, "Invalid elapsed"):
                bench.score_page(folder, "p", {"reference": "test"})

    def test_offline_presets_and_cli_defaults(self):
        shared = dict(files="p.tif", lang="eng", backend="auto", psm="3", dpi="300")
        expected = {
            "tesseract": {"engine": "tesseract", "output": "text"},
            "qwen": {"engine": "qwen", "output": "text", "qwen-transcription": "page"},
            "draft": {"engine": "auto", "output": "both", "english-review": "1"},
            "columns": {"engine": "qwen", "output": "both", "english-review": "1",
                        "qwen-transcription": "columns", "qwen-layer": "aligned"},
        }
        for name, preset in expected.items():
            self.assertEqual(bench.run_options(name, Path("p.tif"), "auto"), {**shared, **preset})
        with tempfile.TemporaryDirectory() as temp, patch.object(bench, "run_pages") as runner, \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            args = ["--run", str(Path(temp) / "unused"), "--root", temp]
            self.assertEqual(bench.main(args), 1)  # No evidence files were created.
            self.assertEqual(tuple(runner.call_args.args[2]), ("tesseract", "qwen"))
            self.assertEqual(bench.main(args + ["--engines", *expected]), 1)
            self.assertEqual(runner.call_args.args[2], list(expected))
            with self.assertRaises(SystemExit):
                bench.main(args + ["--engines", "reviewed"])
            self.assertEqual(runner.call_count, 2)

    def test_draft_scores_separate_file_and_keeps_original_hash(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            source = {"reference": "abc"}
            original = folder / "ocr.txt"
            original.write_bytes(b"===== p.tif =====\r\naxc")
            draft = folder / "ocr-reviewed.txt"
            draft.write_bytes(b"===== p.tif =====\r\nabc")
            review = {"lines": [{}] * 5, "skipped": [{}] * 3, "changes": [{}]}
            (folder / "001_p.review.json").write_text(json.dumps(review), "utf8")
            info = {"score_file": "ocr-reviewed.txt", "status": ""}
            bench.record_output(info, folder, "p")
            (folder / "run.json").write_text(json.dumps(info), "utf8")
            row = bench.score_page(folder, "p", source)
            self.assertEqual(row["raw"]["edits"], 0)
            self.assertEqual(row["score_file"], "ocr-reviewed.txt")
            self.assertEqual(row["details"]["review"], {"lines": 5, "skipped": 3, "suggestions": 1, "reason": None})
            self.assertEqual(row["output_sha256"], hashlib.sha256(draft.read_bytes()).hexdigest())
            self.assertEqual(original.read_bytes(), b"===== p.tif =====\r\naxc")
            self.assertEqual(row["original_sha256"], hashlib.sha256(original.read_bytes()).hexdigest())
            original.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "Original SHA-256"):
                bench.score_page(folder, "p", source)
            draft.unlink()
            self.assertEqual(bench.score_page(folder, "p", source)["state"], "missing")

    def test_legacy_draft_filename_and_score_file_allowlist(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "draft"
            folder.mkdir()
            (folder / "ocr.txt").write_bytes(b"abc")
            (folder / "ocr-reviewed.txt").write_bytes(b"axc")
            status = "Qwen 复读 6 行，跳过 5 行。校对稿 ocr-reviewed.txt 有 2 处建议改动，请对照原图。"
            record = folder / "run.json"
            record.write_text(json.dumps({"status": status}), "utf8")
            row = bench.score_page(folder, "p", {"reference": "abc"})
            self.assertEqual(row["raw"]["edits"], 0)
            self.assertEqual(row["details"]["review"], {"lines": 6, "skipped": 5, "suggestions": 2})
            for name in ("../ocr.txt", r"..\ocr.txt", "OCR.TXT", "ocr.txt ", "", None, ["ocr.txt"],
                         "./ocr.txt", str(folder / "ocr.txt"), "other.txt"):
                record.write_text(json.dumps({"score_file": name}), "utf8")
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, "score_file"):
                    bench.score_page(folder, "p", {"reference": "abc"})

    def test_column_fallback_and_placement_are_separate_from_accuracy(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "ocr.txt").write_bytes(b"===== p.tif =====\r\nab c")
            alignment = dict(transcript="ab c", matched_characters=1, total_characters=3, characters=[{}, {}],
                             unplaced_characters=[{}], extra_review={"added_characters": 1})
            (folder / "001_p.alignment.json").write_text(json.dumps(alignment), "utf8")
            path = folder / "001_p.recognition.json"
            for regions in (None, [], [{}, {}]):
                recognition = dict(mode="columns", transcript="ab c", regions=regions,
                                   page_transcript="abc" if regions else "ab c", reason=None if regions else "low")
                path.write_text(json.dumps(recognition), "utf8")
                info = {"score_file": "ocr.txt", "status": ""}
                bench.record_output(info, folder, "p")
                (folder / "run.json").write_text(json.dumps(info), "utf8")
                row = bench.score_page(folder, "p", {"reference": "ab c"})
                self.assertEqual(row["raw"]["cer"], 0)
                self.assertEqual(row["details"]["columns"], {"regions": len(regions or []),
                                                             "page_fallback": not regions,
                                                             "reason": None if regions else "low"})
                self.assertEqual(row["details"]["alignment"], {"matched_characters": 1, "total_characters": 3,
                                                               "character_boxes": 2, "unplaced_characters": 1,
                                                               "added_characters": 1})
            path.write_text(json.dumps({**recognition, "regions": None}), "utf8")
            with self.assertRaisesRegex(ValueError, "Column transcript mismatch"):
                bench.score_page(folder, "p", {"reference": "ab c"})
            path.unlink()
            with self.assertRaisesRegex(ValueError, "details mismatch"):
                bench.score_page(folder, "p", {"reference": "ab c"})
