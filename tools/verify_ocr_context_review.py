"""Run the real image OCR job with public TIFFs and fixed text, without a Qwen model."""
import argparse
import hashlib
import json
import os
from pathlib import Path
from unittest.mock import patch

import fitz
from PIL import Image

from officertools.engine.common import Job
from officertools.engine.dispatch import run
from .verify_ocr_extra_review import CASES, FIXTURES, require, signature


# Hash of the new rows only, in the client transcript's stripped offset space.
CONTEXT = {
    "four": (34, "52e0e09212f188a718fb4fcf0fda71fc53ad72fce62b65dfeb86ecd049b818c2"),
    "long": (22, "766935f08bfd92aa9013368ae5c9ac72cced64e5dc3fd95ded88423ff97163c7"),
}


def verify(name, folder, previous=None):
    stem, total, base, isolated, base_sha, isolated_sha = CASES[name]
    delta, extra_sha = CONTEXT[name]
    raw = (FIXTURES/(stem+".txt")).read_text("utf-8")
    shift = len(raw)-len(raw.lstrip())
    text = raw.strip()
    filename = "001_"+stem+".alignment.json"
    report = json.loads((folder/filename).read_bytes())
    require(report["transcript"] == text and report["total_characters"] == total, "Wrong transcript")
    require((folder/"ocr.txt").read_text("utf-8") == f"===== {stem}.tif =====\n{text}", "Wrong plain text")
    initial, prior, all_prior, added = [], [], [], []
    chars = report["characters"]
    by_index = {}
    for c in chars:
        i = c["text_start"]
        require(c["text_end"] == i+1 and c["text"] == text[i] and i not in by_index, "Wrong offset")
        by_index[i] = c
        method = c.get("geometry_verification", {}).get("method")
        if method == "dual-model-anchored-context":
            added.append(c)
        else:
            all_prior.append(c)
            group = prior if method == "dual-model-8-connected-ink" else initial
            group.append(dict(c, text_start=i+shift))
    require(len(initial) == base and signature(initial) == base_sha, "Initial placement changed")
    require(len(prior) == isolated and signature(prior) == isolated_sha, "Isolated placement changed")
    if previous is not None:
        old = json.loads((previous/name/"output"/filename).read_bytes())
        require(old["transcript"] == text and old["characters"] == all_prior, "Frozen rows changed")
    stats = report["extra_review"]
    require(stats["added_characters"] == isolated+delta and len(set(stats["model_sha256"])) == 2,
            "Wrong aggregate or duplicate model")
    require(len(added) == stats["context_added"] == delta and signature(added) == extra_sha, "New rows changed")
    require(list(by_index) == sorted(by_index), "Reading order changed")
    require([c["text_start"] for c in report["unplaced_characters"]] ==
            [i for i,c in enumerate(text) if not c.isspace() and i not in by_index], "Missing gaps")
    require(not set(by_index).intersection(c["text_start"] for c in report["rejected_characters"]),
            "Stale rejections")
    for char in added:
        proof = char["geometry_verification"]
        window = proof["context"]
        offset = char["text_start"]-window["index"]
        word = report["matches"][char["word_index"]]
        require(2 <= len(window["text"]) < len(word["text"]) and
                text[offset:offset+len(window["text"])] == window["text"] and
                char["box"] == window["boxes"][window["index"]] == char["selection_box"],
                "Wrong local transcript or geometry")
        require(95 <= char["confidence"] <= 100 and proof["previous"]["reason"] and
                len(proof["word"]) == 2 and all(85 <= w["confidence"] <= 100 and
                word["text"] == w["detected"] for w in proof["word"]), "Unconfirmed word")
        require(len(proof["readings"]) == 2 and all(
            r["detected"] == window["text"] and r["boxes"] == window["boxes"] and
            85 <= r["confidence"] <= 100 and len(r["character_confidences"]) == len(window["text"]) and
            all(95 <= value <= 100 for value in r["character_confidences"])
            for r in proof["readings"]), "Unconfirmed local reading")
        require(window["anchors"] and all(by_index[offset+i] in all_prior and
                by_index[offset+i]["box"] == window["boxes"][i] for i in window["anchors"]), "No anchor")
        for other in chars:
            if other is char:
                continue
            a, b = char["selection_box"], other["selection_box"]
            require(a[0] >= b[2] or b[0] >= a[2] or a[1] >= b[3] or b[1] >= a[3],
                    "Added selection overlaps another glyph")
    with fitz.open(folder/"ocr_searchable.pdf") as pdf, Image.open(FIXTURES/(stem+".tif")) as source:
        pix = pdf[0].get_pixmap(dpi=300, alpha=False)
        require(len(pdf) == 1 and source.size == (pix.width, pix.height) and
                pix.samples == source.convert("RGB").tobytes(), "Changed background")
        require("".join(pdf[0].get_text().split()) == "".join(c["text"] for c in chars), "PDF text changed")
    print(f"{name} PASS {base}+{isolated} unchanged + {delta} = {len(chars)}/{total}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--case", choices=CASES)
    parser.add_argument("--previous", type=Path, help="Prior candidate replay directory")
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    files = json.loads((FIXTURES/"source.json").read_bytes())["files"]
    for key in ([args.case] if args.case else CASES):
        stem = CASES[key][0]
        for leaf in (stem+".txt", stem+".tif"):
            require(hashlib.sha256((FIXTURES/leaf).read_bytes()).hexdigest() == files[leaf]["sha256"], leaf)
        folder = args.output.resolve()/key
        if not args.verify_only:
            stage = Path(os.environ["OFFICERTOOLS_OCR_STAGE"]).resolve(strict=True)
            folder.mkdir(parents=True, exist_ok=False)
            opts = {"files": str(FIXTURES/(stem+".tif")), "engine": "qwen", "lang": "auto", "output": "both",
                    "layout-lang": "eng", "psm": "3", "qwen-layer": "aligned", "qwen-extra-review": "1",
                    "qwen-transcription": "page", "qwen-granularity": "character", "dpi": "300", "backend": "cpu"}
            text = (FIXTURES/(stem+".txt")).read_text("utf-8").strip()
            with patch("officertools.engine.common.application_root", return_value=stage), \
                    patch("officertools.engine.vlm.model_files"), patch("officertools.engine.vlm.Recognizer") as model:
                reply = model.return_value.__enter__.return_value.transcribe
                reply.return_value = text
                result = run(Job("ocr-image", opts, folder))
                reply.assert_called_once()
            (folder/"run.log").write_text(result.message, "utf-8")
        verify(key, folder, args.previous)


if __name__ == "__main__":
    main()
