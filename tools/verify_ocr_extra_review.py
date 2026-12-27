"""Verify fixed-transcript placement on two official scans, Windows Tesseract 5.5.0."""
import argparse
import hashlib
import json
import os
from pathlib import Path
from unittest.mock import patch

import fitz
from PIL import Image

from officertools.engine import ocr
from officertools.engine.common import Job
from officertools.engine.ocr_alignment import write_outputs
from .verify_ocr_display_lines import FIXTURES, require


# The first digest is from 6697b19 without the optional review. Both include
# transcript offsets, literal text, ink rectangles and selection rectangles.
CASES = {
    "four": ("8071_093.3B", 3144, 2787, 35,
             "e031bbf188ce8b115e0e43527ec5b9ee58f08ec7445c0410ace6b46105c7e0a1",
             "2b33abb835bdb86e30e553e3c6b7de95996ed5f77f285000886edb81213711b2"),
    "long": ("8087_054.3B", 3444, 3183, 37,
             "fffb1f998677a0a843ae7e115793628793308ed0db33120c982f71ce1ce6808c",
             "43eb7a5f2e8c731b370fe2673af1d2a423f6153a3eed6f889d16568ddabe9798"),
}


def signature(chars):
    fields = [[c[key] for key in ("text_start", "text", "box", "selection_box")] for c in chars]
    return hashlib.sha256(json.dumps(fields, separators=(",", ":")).encode()).hexdigest()


def verify(name, report, pdf):
    stem, total, old_count, delta, old_sha, new_sha = CASES[name]
    text = (FIXTURES/(stem+".txt")).read_text("utf-8")
    chars = report["characters"]
    require(report["transcript"] == text and report["total_characters"] == total, "Transcript changed")
    seen, old, added = set(), [], []
    for char in chars:
        position = char["text_start"]
        require(char["text_end"] == position+1 and text[position] == char["text"] and position not in seen,
                "Invalid character offset")
        seen.add(position)
        proof = char.get("geometry_verification", {})
        if proof.get("method") != "dual-model-8-connected-ink":
            old.append(char)
            continue
        added.append(char)
        word = report["matches"][char["word_index"]]
        for key, source in (("word", word), ("glyph", char)):
            require(len(proof[key]) == 2 and all(r["detected"] == source["text"]
                    and 85 <= r["confidence"] <= 100 for r in proof[key]), "Unconfirmed crop")
        require(95 <= char["confidence"] <= 100 and "reason" in proof["previous"], "No rejection proof")
    require(len(old) == old_count and signature(old) == old_sha, "Old position or selection changed")
    require(len(added) == delta == report["extra_review"]["added_characters"]
            and signature(added) == new_sha, "New positions changed")
    require(len(set(report["extra_review"]["model_sha256"])) == 2, "Duplicate model")
    require([c["text_start"] for c in report["unplaced_characters"]] ==
            [i for i, c in enumerate(text) if not c.isspace() and i not in seen], "Wrong gap list")
    require(not seen.intersection(c["text_start"] for c in report["rejected_characters"]), "Stale rejection")
    boxes = sorted(c["box"] for c in chars)
    for i, a in enumerate(boxes):
        for b in boxes[i+1:]:
            if b[0] >= a[2]:
                break
            require(max(a[1], b[1]) >= min(a[3], b[3]), "Overlapping ink rectangles")
    for char in added:
        a = char["selection_box"]
        for other in old:
            b = other["selection_box"]
            require(a[2] <= b[0] or a[0] >= b[2] or a[3] <= b[1] or a[1] >= b[3],
                    "New selection overlaps an old one")
    with fitz.open(pdf) as doc, Image.open(FIXTURES/(stem+".tif")) as source:
        pix = doc[0].get_pixmap(dpi=300, alpha=False)
        require((pix.width, pix.height) == source.size and pix.samples == source.convert("RGB").tobytes(),
                "Background changed")
        require("".join(doc[0].get_text().split()) == "".join(c["text"] for c in chars),
                "PDF reading order or text layer changed")
    print(f"{name} PASS {old_count} unchanged + {delta} = {len(chars)} / {total}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--case", choices=CASES)
    args = parser.parse_args()
    stage = Path(os.environ["OFFICERTOOLS_OCR_STAGE"]).resolve()
    files = json.loads((FIXTURES/"source.json").read_bytes())["files"]
    for name in ([args.case] if args.case else CASES):
        root = args.output.resolve()/name
        root.mkdir(parents=True, exist_ok=False)
        stem = CASES[name][0]
        for leaf in (stem+".txt", stem+".tif"):
            require(hashlib.sha256((FIXTURES/leaf).read_bytes()).hexdigest() == files[leaf]["sha256"], leaf)
        page = root/"page.png"
        with Image.open(FIXTURES/(stem+".tif")) as image:
            image.convert("RGB").save(page)
        with patch("officertools.engine.common.application_root", return_value=stage):
            detector = ocr.engine(Job("ocr-image", {"lang": "eng", "psm": "3"}, root))
            tsv, hocr, _ = ocr.measured_layout(page, root/"primary", detector, 300)
            text = (FIXTURES/(stem+".txt")).read_text("utf-8")
            report = write_outputs(page, root/"review", text, tsv, 300, "both",
                                   hocr=hocr, detector=detector, extra_review=True)
        verify(name, report, root/"review.pdf")


if __name__ == "__main__":
    main()
