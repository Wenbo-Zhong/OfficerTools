"""Replay the Windows 5.5.0 long-page alignment against the fixed OCR fixture."""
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


FIXTURES = Path(__file__).resolve().parents[1]/"tests/fixtures/ocr_official"
OLD_GEOMETRY = "3a1ca2115b034d9900beca8a09cd5fa635d624849f1d06ad3587f848b2cc3a9c"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify(report, pdf):
    text = (FIXTURES/"8087_054.3B.txt").read_text("utf-8")
    require(report["transcript"] == text and report["total_characters"] == 3444, "Unexpected transcript")
    old, added = [], []
    for char in report["characters"]:
        word = report["matches"][char["word_index"]]
        if word.get("layout_source") == "tesseract-display-line":
            added.append(char["text_start"])
        else:
            old.append([char[k] for k in ("text_start", "text", "box", "selection_box")])
    signature = hashlib.sha256(json.dumps(old, separators=(",", ":")).encode()).hexdigest()
    require(len(old) == 3145 and signature == OLD_GEOMETRY, "Existing glyph or selection changed")
    require(added == [i for i in range(len(text)) if (4057 <= i < 4068 or 4150 <= i < 4205)
                      and not text[i].isspace()] and len(added) == 38, "Unexpected added glyphs")
    require(len(report["unplaced_characters"]) == 261, "Unexpected missing glyphs")
    boxes = sorted(c["box"] for c in report["characters"])
    for number, a in enumerate(boxes):
        for b in boxes[number+1:]:
            if b[0] >= a[2]:
                break
            require(max(a[1], b[1]) >= min(a[3], b[3]), f"Intersecting rectangles {a}, {b}")
    with fitz.open(pdf) as doc, Image.open(FIXTURES/"8087_054.3B.tif") as image:
        pix = doc[0].get_pixmap(dpi=300, alpha=False)
        require((pix.width, pix.height) == image.size and pix.samples == image.convert("RGB").tobytes(),
                "Changed PDF background")
        require("".join(doc[0].get_text().split()) == "".join(c["text"] for c in report["characters"]),
                "Changed PDF text layer or reading order")
    print(f"PASS {len(old)} unchanged + {len(added)} added = {len(boxes)} / 3444")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New evidence directory")
    work = parser.parse_args().output.resolve()
    work.mkdir(parents=True, exist_ok=False)
    stage = Path(os.environ["OFFICERTOOLS_OCR_STAGE"]).resolve()
    files = json.loads((FIXTURES/"source.json").read_bytes())["files"]
    for name in ("8087_054.3B.tif", "8087_054.3B.txt"):
        require(hashlib.sha256((FIXTURES/name).read_bytes()).hexdigest() == files[name]["sha256"], name)
    path = work/"page.png"
    with Image.open(FIXTURES/"8087_054.3B.tif") as source:
        source.convert("RGB").save(path)
    with patch("officertools.engine.common.application_root", return_value=stage):
        detector = ocr.engine(Job("ocr-image", {"lang": "eng", "psm": "3"}, work))
        tsv, hocr, _ = ocr.measured_layout(path, work/"primary", detector, 300)
        report = write_outputs(path, work/"after", (FIXTURES/"8087_054.3B.txt").read_text("utf-8"),
                               tsv, 300, "both", hocr=hocr, detector=detector)
    verify(report, work/"after.pdf")


if __name__ == "__main__":
    main()
