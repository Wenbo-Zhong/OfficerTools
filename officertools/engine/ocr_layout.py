"""Add missing words from uniquely anchored measured lines without reordering."""
import copy
import csv
import io
import re
import tempfile
from pathlib import Path

from lxml import html

from .common import run_cmd


def _overlaps(left, right):
    return max(left[0], right[0]) < min(left[2], right[2]) and max(left[1], right[1]) < min(left[3], right[3])


def supplement_lines(report, hocr, tsv, alternate_hocr):
    """Require a complete, unique multiword line in the unchanged transcript."""
    from .ocr_alignment import align, normalized
    query, offsets = normalized(report["transcript"])
    lines = {}
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t"):
        if row.get("level") == "5" and row.get("text", "").strip():
            key = tuple(row.get(name) for name in ("block_num", "par_num", "line_num"))
            lines.setdefault(key, []).append(row)
    root = html.fromstring(alternate_hocr.encode("utf-8"), parser=html.HTMLParser(encoding="utf-8"))
    measured = {}
    for word in root.xpath("//*[contains(concat(' ',normalize-space(@class),' '),' ocrx_word ')]"):
        bounds = re.search(r"\bbbox\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)", word.get("title", ""))
        ancestors = word.xpath("ancestor::*[contains(concat(' ',normalize-space(@class),' '),"
                               "' ocr_line ') or contains(concat(' ',normalize-space(@class),' '),' ocrx_line ')]")
        if bounds and ancestors:
            measured[tuple(map(int, bounds.groups()))] = word, ancestors[-1]
    added, wrappers = [], []
    block = max((match["line"][0] for match in report["matches"]), default=0)+1
    for number, rows in enumerate(lines.values(), 1):
        token, _ = normalized("".join(row["text"] for row in rows))
        start = query.find(token)
        if len(rows) < 3 or len(token) < 12 or start < 0 or query.find(token, start+1) >= 0:
            continue
        begin, end = offsets[start], offsets[start+len(token)-1]+1
        # The complete measured line supplies identity and order. A suffix
        # beside a separately printed drop capital can still be real evidence.
        stream = io.StringIO()
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)
        local = align(report["transcript"][begin:end], stream.getvalue(), report["width"], report["height"])
        selected = []
        for match in local["matches"]:
            match["text_start"] += begin
            match["text_end"] += begin
            evidence = measured.get(tuple(match["box"]))
            if evidence is None or any(
                    _overlaps(match["box"], other["box"]) or
                    max(match["text_start"], other["text_start"]) < min(match["text_end"], other["text_end"])
                    for other in report["matches"]+added):
                continue
            # Existing line identifiers and measured character boxes stay
            # intact. Supplemental lines receive independent identifiers.
            match["line"] = [block, 1, number]
            match["layout_source"] = "tesseract-sparse-unique-line"
            match["line_anchor"] = [begin, end]
            selected.append((match, evidence))
            added.append(match)
        if selected:
            wrapper = html.Element("div", {"class": "ocr_line", "title": selected[0][1][1].get("title", "")})
            for _, (word, _) in selected:
                wrapper.append(copy.deepcopy(word))
            wrappers.append(html.tostring(wrapper, encoding="unicode"))
    if not added:
        return hocr
    report["matches"].extend(added)
    report["layout_supplement"] = {
        "mode": 11, "added_words": len(added), "added_lines": len(wrappers),
        "reason": "unique-measured-line-in-transcript",
    }
    return "<div>"+hocr+"".join(wrappers)+"</div>"


def recover_layout(image_path, report, hocr, detector, dpi):
    """Probe sparse lines only when an automatic layout left Latin words out."""
    if not detector:
        return hocr
    executable, options = detector
    if "--psm" not in options or options[options.index("--psm")+1] != "3":
        return hocr
    if not any(re.search(r"[A-Za-z]{3,}", item["text"]) for item in report["unplaced"]):
        return hocr
    options = list(options)
    options[options.index("--psm")+1] = "11"
    with tempfile.TemporaryDirectory(prefix="ocr-layout-") as temporary:
        base = Path(temporary).resolve()/"sparse"
        run_cmd([executable, str(image_path), str(base)]+options+
                ["--dpi", str(dpi), "-c", "hocr_char_boxes=1", "tsv", "hocr"])
        return supplement_lines(report, hocr, base.with_suffix(".tsv").read_text("utf-8"),
                                base.with_suffix(".hocr").read_text("utf-8"))
