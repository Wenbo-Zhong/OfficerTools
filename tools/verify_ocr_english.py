"""Measure English transcription CER, independently of character-box placement.

python -m tools.verify_ocr_english --run fresh-results --root path/to/OfficerTools --backend auto
python -m tools.verify_ocr_english --run more-results --root path/to/OfficerTools --engines draft columns
python -m tools.verify_ocr_english --verify-only fresh-results --report new-summary.json
python -m tools.verify_ocr_english --verify-only other-results --engines reviewed

Each <root>/<sample>/<engine>/ocr.txt may contain plain UTF-8 or the project's
single-image output. Optional run.json stores seconds and the product status.
By default runs compare Tesseract and whole-page Qwen. The draft preset scores
ocr-reviewed.txt alongside an unchanged ocr.txt. The columns preset scores
the final Qwen transcript, including any whole-page fallback. Verification
uses run.json's score_file or ocr.txt for older evidence, regardless of label.
Verification only reads evidence. Device names come from the run, not inference
from installed hardware, a log filename, or the selected backend.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import sys
import time


FIXTURES = Path(__file__).resolve().parents[1] / "tests/fixtures/ocr_official"
REVISION = "232ff181c66516116ec0e84c4963f70de15050fd"
SAMPLES = ("phototest", "8071_093.3B", "8087_054.3B")
ENGINES = ("tesseract", "qwen")
PRESETS = ENGINES + ("draft", "columns")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def load_fixtures(folder):
    manifest = json.loads((folder / "source.json").read_bytes())
    if manifest["revision"] != REVISION:
        raise ValueError("Unexpected Tesseract fixture revision")
    inputs = {}
    for sample in SAMPLES:
        inputs[sample] = {}
        for ext in ("tif", "txt"):
            path = folder / f"{sample}.{ext}"
            data = path.read_bytes()
            digest = sha(data)
            if digest != manifest["files"][path.name]["sha256"]:
                raise ValueError(f"Fixture SHA-256 mismatch: {path.name}")
            inputs[sample][ext + "_sha256"] = digest
            if ext == "txt":
                inputs[sample]["reference"] = data.decode("utf-8-sig")
    return inputs


def edit_distance(a, b):
    """Exact unit-cost Levenshtein distance in Unicode code points.

    Myers' bit-vector recurrence represents one DP column's positive and
    negative differences as Python integers. No 64-character limit or band.
    """
    if len(a) > len(b):
        a, b = b, a
    if not a:
        return len(b)
    masks = {}
    for i, ch in enumerate(a):
        masks[ch] = masks.get(ch, 0) | (1 << i)
    score = len(a)
    last = 1 << (score - 1)
    positive, negative = ~0, 0
    for ch in b:
        equal = masks.get(ch, 0)
        vertical = equal | negative
        horizontal = (((equal & positive) + positive) ^ positive) | equal
        plus = negative | ~(horizontal | positive)
        minus = positive & horizontal
        score += bool(last & plus) - bool(last & minus)
        plus = (plus << 1) | 1
        minus <<= 1
        positive = minus | ~(vertical | plus)
        negative = plus & vertical
    return score


def rates(reference_chars, output_chars, edits):
    if reference_chars == 0:
        raise ValueError("CER requires a nonempty reference")
    return {"reference_chars": reference_chars, "output_chars": output_chars,
            "edits": edits, "cer": edits / reference_chars,
            "accuracy": (reference_chars - edits) / reference_chars}


def metrics(reference, output):
    def normalized(text):
        return text.replace("\r\n", "\n").replace("\r", "\n").strip()

    def compare(a, b):
        return rates(len(a), len(b), edit_distance(a, b))

    a, b = normalized(reference), normalized(output)
    return {"raw": compare(a, b), "no_whitespace": compare("".join(a.split()), "".join(b.split()))}


def transcript(data, sample):
    text = data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    first, _, body = text.partition("\n")
    if first == f"===== {sample}.tif =====":
        return body, True
    if first.startswith("===== ") and first.endswith(" ====="):
        raise ValueError(f"Unexpected OCR page header for {sample}")
    return text, False


def details(folder, sample, text, status):
    """Keep transcription and geometric coverage independent."""
    stats = {}
    review = folder / f"001_{sample}.review.json"
    recognition = folder / f"001_{sample}.recognition.json"
    alignment = folder / f"001_{sample}.alignment.json"
    if review.is_file():
        data = json.loads(review.read_bytes())
        stats["review"] = {"lines": len(data["lines"]), "skipped": len(data["skipped"]),
                           "suggestions": len(data["changes"]), "reason": data.get("reason")}
    else:
        # Older exports of the draft kept only its text and the run status.
        match = re.search(r"Qwen 复读 (\d+) 行，跳过 (\d+) 行。校对稿 ocr-reviewed\.txt 有 (\d+) 处建议改动", status)
        if match:
            stats["review"] = dict(zip(("lines", "skipped", "suggestions"), map(int, match.groups())))
    if recognition.is_file():
        data = json.loads(recognition.read_bytes())
        if data["mode"] == "columns":
            regions = data["regions"] or []
            if data["transcript"] != text or (not regions and text != data["page_transcript"]):
                raise ValueError(f"Column transcript mismatch: {recognition}")
            stats["columns"] = {"regions": len(regions), "page_fallback": not regions,
                                "reason": data.get("reason")}
    if alignment.is_file():
        data = json.loads(alignment.read_bytes())
        if data["transcript"] != text:
            raise ValueError(f"Alignment transcript mismatch: {alignment}")
        stats["alignment"] = {"matched_characters": data["matched_characters"],
                              "total_characters": data["total_characters"],
                              "character_boxes": len(data["characters"]),
                              "unplaced_characters": len(data["unplaced_characters"]),
                              "added_characters": (data.get("extra_review") or {}).get("added_characters", 0)}
    return stats


def score_page(folder, sample, source):
    row = {"state": "missing", "seconds": None, "device": None, "status": None}
    record = folder / "run.json"
    if record.is_file():
        raw = record.read_bytes()
        row["run_sha256"] = sha(raw)
        info = json.loads(raw)
        if not isinstance(info, dict):
            raise ValueError(f"Invalid metadata: {record}")
        if info.get("score_file", "ocr.txt") not in ("ocr.txt", "ocr-reviewed.txt"):
            raise ValueError(f"Invalid score_file: {record}")
        if "score_file" in info:
            row["score_file"] = info["score_file"]
        seconds = info.get("seconds")
        if seconds is not None and (type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0):
            raise ValueError(f"Invalid elapsed time: {record}")
        status = info.get("status", "")
        if not isinstance(status, str):
            raise ValueError(f"Invalid status: {record}")
        device = re.search(r"Qwen 推理使用 ([^。\n]+)", status)
        row.update(seconds=seconds, status=status, device=device[1] if device else info.get("device"))
        for key in ("tif_sha256", "txt_sha256"):
            if key in info and info[key] != source[key]:
                raise ValueError(f"Input SHA-256 mismatch: {record} ({key})")
        if info.get("error"):
            row.update(state="error", error=info["error"])
            return row
    else:
        info = {}
    path = folder / info.get("score_file", "ocr.txt")
    if not path.is_file():
        return row
    if path.is_symlink():
        raise ValueError(f"Invalid score_file symlink: {path}")
    raw = path.read_bytes()
    row["output_sha256"] = sha(raw)
    if "output_sha256" in info and row["output_sha256"] != info["output_sha256"]:
        raise ValueError(f"Output SHA-256 mismatch: {path}")
    text, header = transcript(raw, sample)
    if "original_sha256" in info:
        original = folder / "ocr.txt"
        if not original.is_file() or original.is_symlink() or sha(original.read_bytes()) != info["original_sha256"]:
            raise ValueError(f"Original SHA-256 mismatch: {original}")
        row["original_sha256"] = info["original_sha256"]
    stats = details(folder, sample, text, row["status"] or "")
    if "details" in info and info["details"] != stats:
        raise ValueError(f"OCR details mismatch: {record}")
    if stats:
        row["details"] = stats
    row.update(state="ok" if text.strip() else "empty", header_removed=header)
    row.update(metrics(source["reference"], text))
    return row


def summarize(rows):
    summary = {state: sum(row["state"] == state for row in rows)
               for state in ("ok", "empty", "missing", "error")}
    if summary["missing"] or summary["error"]:
        return summary  # Never hide missing pages behind a partial average.
    for mode in ("raw", "no_whitespace"):
        summary[mode] = rates(*(sum(row[mode][key] for row in rows)
                                for key in ("reference_chars", "output_chars", "edits")))
    if all(row["seconds"] is not None for row in rows):
        summary["seconds"] = sum(row["seconds"] for row in rows)
    return summary


def evaluate(folder, engines=ENGINES):
    inputs = load_fixtures(FIXTURES)
    pages = {}
    for sample, source in inputs.items():
        page = {key: value for key, value in source.items() if key != "reference"}
        page["engines"] = {name: score_page(folder / sample / name, sample, source) for name in engines}
        pages[sample] = page
    totals = {name: summarize([p["engines"][name] for p in pages.values()]) for name in engines}
    return {"fixture_revision": REVISION, "pages": pages, "totals": totals,
            "method": "Unicode Levenshtein. CRLF/CR to LF, strip ends. no_whitespace removes all "
                      "whitespace. CER = edits / reference length. Accuracy = 1 - CER, not clipped. "
                      "Totals use summed edits and reference lengths. Devices are reported by run metadata."}


def run_options(name, path, backend):
    opts = dict(files=str(path), engine=name, lang="eng", output="text",
                backend=backend, psm="3", dpi="300")
    if name == "qwen":
        opts["qwen-transcription"] = "page"
    if name in ("draft", "columns"):
        opts.update(engine="auto" if name == "draft" else "qwen", output="both")
        opts["english-review"] = "1"
    if name == "columns":
        opts.update({"qwen-transcription": "columns", "qwen-layer": "aligned"})
    return opts


def record_output(info, folder, sample):
    raw = (folder / info["score_file"]).read_bytes()
    info["output_sha256"] = sha(raw)
    if info["score_file"] == "ocr-reviewed.txt":
        info["original_sha256"] = sha((folder / "ocr.txt").read_bytes())
    text, _ = transcript(raw, sample)
    info["details"] = details(folder, sample, text, info["status"])


def run_pages(work, root, engines, backend):
    # Keep verify-only entirely independent of the inference runtimes.
    if not __package__:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from unittest.mock import patch
    from officertools.engine import common, ocr, vlm

    inputs = load_fixtures(FIXTURES)
    manifest = root / "SHA256SUMS.json"
    provenance = {"runtime_manifest_sha256": sha(manifest.read_bytes()) if manifest.is_file() else None,
                  "source_sha256": {p.name: sha(p.read_bytes()) for p in (Path(ocr.__file__), Path(vlm.__file__))}}
    work.mkdir(parents=True, exist_ok=False)
    with patch.object(common, "application_root", return_value=root), \
            patch.object(vlm, "application_root", return_value=root):
        for sample, source in inputs.items():
            path = FIXTURES / (sample + ".tif")
            for name in engines:
                folder = work / sample / name
                opts = run_options(name, path, backend)
                job = common.Job("ocr-image", opts, folder)
                info = {k: v for k, v in source.items() if k != "reference"}
                info.update(provenance, options=dict(opts, files=path.name))
                info["score_file"] = "ocr-reviewed.txt" if name == "draft" else "ocr.txt"
                start = time.perf_counter()
                try:
                    result = ocr.image(job)
                    info["seconds"] = time.perf_counter() - start
                    info["status"] = result.message.split("\n\n", 1)[0]
                    record_output(info, folder, sample)
                except Exception as exc:
                    # Never include a server command line or API key in a report.
                    info["seconds"] = time.perf_counter() - start
                    info["error"] = type(exc).__name__
                with (folder / "run.json").open("x", encoding="utf-8") as record:
                    json.dump(info, record, ensure_ascii=False, indent=2)
                print(sample, name, info.get("status", info.get("error")), file=sys.stderr, flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run", type=Path, help="New directory for actual OCR outputs")
    mode.add_argument("--verify-only", type=Path, help="Read previous results without running any engine")
    parser.add_argument("--root", type=Path, help="OfficerTools runtime root for --run")
    parser.add_argument("--backend", choices=("auto", "vulkan", "opencl", "metal", "cpu"), default="auto")
    parser.add_argument("--engines", nargs="+", default=ENGINES,
                        help="Run presets: tesseract qwen (defaults), draft, columns. Any labels for verification.")
    parser.add_argument("--report", type=Path, help="New JSON file outside the evidence directory")
    args = parser.parse_args(argv)
    work = (args.run or args.verify_only).resolve()
    if args.report and (args.report.exists() or args.report.resolve().is_relative_to(work)):
        parser.error("--report must be a new file outside the evidence directory")
    if any(not re.fullmatch(r"[\w-]+", name) for name in args.engines):
        parser.error("Use an engine directory name, not a path")
    if len(set(name.casefold() for name in args.engines)) != len(args.engines):
        parser.error("Use each engine name only once")
    if args.run:
        if not args.root or not args.root.is_dir() or work.exists() or not set(args.engines) <= set(PRESETS):
            parser.error("--run requires a new directory, an existing --root and presets from " + ", ".join(PRESETS))
        run_pages(work, args.root.resolve(), args.engines, args.backend)
    elif not work.is_dir():
        parser.error("--verify-only requires an existing directory")
    report = evaluate(work, args.engines)
    data = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        with args.report.open("x", encoding="utf-8") as dest:
            dest.write(data + "\n")
    print(data)
    return int(any(t["ok"] != len(SAMPLES) for t in report["totals"].values()))


if __name__ == "__main__":
    raise SystemExit(main())
