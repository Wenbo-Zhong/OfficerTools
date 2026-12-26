"""Recognize independent ink crops with bounded Tesseract file lists."""
import csv
import io
import tempfile
from pathlib import Path

from PIL import ImageOps

from ..common import checkpoint, run_cmd


def _options(detector, mode, languages):
    executable, original = detector
    options = list(original)
    if languages:
        options[options.index("-l")+1] = languages
    options[options.index("--psm")+1] = str(mode)
    return executable, options


def _result(words, blank):
    # Tesseract may report an underscore on a completely white PSM 10
    # crop. Keep that page in the batch, but never use it as ink evidence.
    if blank:
        return {"detected": "", "confidence": -1}
    return {"detected": "".join(row["text"].strip() for row in words),
            "confidence": min((float(row["conf"]) for row in words), default=-1)}


def _words(text):
    return [row for row in csv.DictReader(io.StringIO(text), delimiter="\t")
            if row.get("level") == "5" and row.get("text", "").strip()]


def _save(gray, box, path, padding):
    pad = max(8, round(gray.height*.3)) if padding is None else padding
    crop = gray.crop(box)
    ImageOps.expand(crop, pad, 255).save(path)
    return crop.getextrema() == (255, 255)


def _crop_recognition(gray, box, detector, workspace, mode, languages=None, padding=None):
    executable, options = _options(detector, mode, languages)
    path, base = workspace/"glyph.png", workspace/"glyph"
    blank = _save(gray, box, path, padding)
    checkpoint()
    run_cmd([executable, str(path), str(base)]+options+["--dpi", "300", "tsv"])
    return _result(_words(base.with_suffix(".tsv").read_text("utf-8")), blank)


def _crop_recognitions(gray, boxes, detector, workspace, mode, languages=None, padding=None):
    """Keep one crop per page and release each group of at most 32 files."""
    executable, options = _options(detector, mode, languages)
    # Relative filenames in the list also support workspaces containing a
    # newline. Resolve the selected model directory before changing cwd.
    if "--tessdata-dir" in options:
        index = options.index("--tessdata-dir")+1
        options[index] = str(Path(options[index]).resolve())
    if "/" in str(executable):
        executable = str(Path(executable).resolve())
    boxes = list(boxes)
    results = []
    for first in range(0, len(boxes), 32):
        checkpoint()
        with tempfile.TemporaryDirectory(prefix="glyphs-", dir=workspace) as temporary:
            root = Path(temporary).resolve()
            group = boxes[first:first+32]
            names = []
            blanks = []
            for index, box in enumerate(group):
                checkpoint()
                name = "glyph-{:02d}.png".format(index)
                blanks.append(_save(gray, box, root/name, padding))
                names.append(name)
            (root/"pages.txt").write_text("".join(name+"\n" for name in names), "utf-8")
            run_cmd([executable, "pages.txt", "batch"]+options+["--dpi", "300", "tsv"],
                    cwd=str(root))
            text = (root/"batch.tsv").read_text("utf-8")
            rows = list(csv.DictReader(io.StringIO(text), delimiter="\t"))
            pages = [int(row["page_num"]) for row in rows if row.get("level") == "1"]
            if pages != list(range(1, len(group)+1)):
                raise RuntimeError("OCR 字形批量识别未返回完整的逐页结果。")
            words = [[] for _ in group]
            for row in rows:
                if row.get("level") == "5" and row.get("text", "").strip():
                    page = int(row["page_num"])
                    if not 1 <= page <= len(group):
                        raise RuntimeError("OCR 字形批量识别返回了无效页码。")
                    words[page-1].append(row)
            results.extend(_result(page, blank) for page, blank in zip(words, blanks))
    return results
