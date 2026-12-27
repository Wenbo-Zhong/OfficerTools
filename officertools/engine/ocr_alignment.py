"""Ground a Qwen transcript in measured OCR word boxes, with explicit gaps."""
import csv
import difflib
import io
import json
import math
import re
import unicodedata
from html import escape
from collections import Counter

import fitz
from PIL import Image
from lxml import html as html_parser
from .common import checkpoint


def normalized(text):
    value, offsets = [], []
    for index, char in enumerate(text):
        for part in unicodedata.normalize("NFKC", char).casefold():
            if not part.isspace():
                value.append(part); offsets.append(index)
    return "".join(value), offsets


def align(text, tsv, width, height, regions=None):
    if regions is not None:
        # Repeated words in other rows cannot supply coordinates for a crop.
        columns = bool(regions and "lines" in regions[0])
        records = list(csv.DictReader(io.StringIO(tsv), delimiter="\t",
                                      quoting=csv.QUOTE_NONE if columns else csv.QUOTE_MINIMAL))
        by_line = {}
        for row in records:
            if row.get("level") == "5":
                line = tuple(int(row[k]) for k in ("block_num", "par_num", "line_num"))
                by_line.setdefault(line, []).append(row)
        matches, unplaced, matched = [], [], 0
        for region in regions:
            start, end = region["text_start"], region["text_end"]
            lines = region["lines"] if columns else [region["line"]]
            selected = [row for line in lines for row in by_line.get(tuple(line), ())]
            stream = io.StringIO()
            writer = csv.DictWriter(stream, fieldnames=list(records[0]) if records else [], delimiter="\t")
            writer.writeheader()
            writer.writerows(selected)
            report = align(text[start:end], stream.getvalue(), width, height)
            for group in (report["matches"], report["unplaced"]):
                for item in group:
                    item["text_start"] += start
                    item["text_end"] += start
            matches.extend(report["matches"])
            unplaced.extend(report["unplaced"])
            matched += report["matched_characters"]
        total = len(normalized(text)[0])
        return {"transcript": text, "width": width, "height": height,
                "coordinate_source": "tesseract-word-box",
                "transcription_source": "qwen-measured-columns" if columns else "qwen-measured-lines",
                "matched_characters": matched, "total_characters": total,
                "coverage": matched/total if total else 1, "matches": matches, "unplaced": unplaced}
    words, detected = [], ""
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t"):
        if row.get("level") != "5" or not row.get("text", "").strip():
            continue
        try:
            x, y, w, h = (int(row[key]) for key in ("left", "top", "width", "height"))
            conf = float(row["conf"])
            line = [int(row[k]) for k in ("block_num", "par_num", "line_num")]
        except (ValueError, KeyError, TypeError):
            continue
        if w <= 0 or h <= 0 or x < 0 or y < 0 or x+w > width or y+h > height or not math.isfinite(conf) or conf < 0:
            continue
        token, _ = normalized(row["text"])
        if not token:
            continue
        words.append({"start": len(detected), "end": len(detected)+len(token),
                      "box": [x, y, x+w, y+h], "detected": row["text"], "confidence": conf,
                      "line": line})
        detected += token
    query, offsets = normalized(text)
    opcodes = difflib.SequenceMatcher(None, detected, query, autojunk=False).get_opcodes()
    matches, used = [], set()
    for word in words:
        a, b = word["start"], word["end"]
        ranges, covered, exact = [], 0, 0
        for kind, i, j, k, l in opcodes:
            left, right = max(a, i), min(b, j)
            if kind == "equal" and left < right:
                ranges.append((k+left-i, k+right-i))
                covered += right-left; exact += right-left
            elif kind == "replace" and a <= i < j <= b:
                ranges.append((k, l)); covered += j-i
            elif kind == "insert" and a < i < b:
                ranges.append((k, l))
        if covered != b-a or not ranges:
            continue
        q0, q1 = min(pair[0] for pair in ranges), max(pair[1] for pair in ranges)
        # SequenceMatcher may combine a final typo and an appended paragraph
        # into one replacement. A measured word cannot ground that paragraph.
        if exact != b-a:
            for i in range(q0+1, q1):
                if any(c.isspace() for c in text[offsets[i-1]+1:offsets[i]]):
                    q1 = i
                    break
        candidate = query[q0:q1]
        token = detected[a:b]
        ratio = difflib.SequenceMatcher(None, token, candidate, autojunk=False).ratio()
        # A corrected word must retain measured textual anchors; an isolated
        # substitution cannot establish where a hallucinated token belongs.
        if candidate != token and (exact < 2 or ratio < .65 or abs(len(token)-len(candidate)) > 2):
            continue
        if not candidate or any(i in used for i in range(q0, q1)):
            continue
        start, end = offsets[q0], offsets[q1-1]+1
        used.update(range(q0, q1))
        matches.append(dict(word, text=text[start:end], text_start=start, text_end=end,
                            relation="exact" if text[start:end] == word["detected"] else "corrected",
                            similarity=round(ratio, 4)))
    unplaced, begin = [], None
    for i in range(len(query)+1):
        if i < len(query) and i not in used:
            if begin is None:
                begin = i
        elif begin is not None:
            start, end = offsets[begin], offsets[i-1]+1
            unplaced.append({"text": text[start:end], "text_start": start, "text_end": end})
            begin = None
    return {"transcript": text, "width": width, "height": height, "coordinate_source": "tesseract-word-box",
            "matched_characters": len(used), "total_characters": len(query),
            "coverage": len(used)/len(query) if query else 1,
            "matches": sorted(matches, key=lambda m: m["text_start"]), "unplaced": unplaced}


def measured_characters(report, hocr, image_path=None, detector=None, *, extra_review=False,
                        context_review=False, edge_review=False):
    """Map only observed character rectangles; never divide a word evenly."""
    root = html_parser.fromstring(hocr.encode("utf-8"), parser=html_parser.HTMLParser(encoding="utf-8"))
    measured, measured_lines, line_boxes, word_boundaries = {}, {}, {}, {}
    for word in root.xpath("//*[contains(concat(' ',normalize-space(@class),' '),' ocrx_word ')]"):
        bbox = re.search(r"\bbbox\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)", word.get("title", ""))
        if not bbox:
            continue
        chars = []
        for node in word.xpath(".//*[contains(concat(' ',normalize-space(@class),' '),' ocrx_cinfo ')]"):
            values = re.search(r"\bx_bboxes\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)", node.get("title", ""))
            char = node.text_content()
            if not values or len(char) != 1:
                continue
            box = list(map(int, values.groups()))
            x0, y0, x1, y1 = box
            if not (0 <= x0 < x1 <= report["width"] and 0 <= y0 < y1 <= report["height"]):
                continue
            conf = re.search(r"\bx_conf\s+([\d.]+)", node.get("title", ""))
            chars.append({"detected": char, "box": box, "confidence": float(conf[1]) if conf else None})
        if chars:
            word_box = tuple(map(int, bbox.groups()))
            measured[word_box] = chars
            ancestors = word.xpath("ancestor::*[contains(concat(' ',normalize-space(@class),' '),"
                                   "' ocr_line ') or contains(concat(' ',normalize-space(@class),' '),' ocrx_line ')]")
            if ancestors:
                bounds = re.search(r"\bbbox\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)", ancestors[-1].get("title", ""))
                if bounds:
                    measured_lines[word_box] = list(map(int, bounds.groups()))
                    word_boundaries.setdefault(tuple(map(int, bounds.groups())), []).append(word_box)
    result, used = [], set()
    for number, match in enumerate(report["matches"]):
        chars = measured.get(tuple(match["box"]), [])
        if tuple(match["box"]) in measured_lines:
            line_boxes[tuple(match["line"])] = measured_lines[tuple(match["box"])]
        source, source_offsets = normalized("".join(c["detected"] for c in chars))
        detected, _ = normalized(match["detected"])
        if source != detected:
            continue
        target, target_offsets = normalized(match["text"])
        pairs = {}
        for kind, a, b, c, d in difflib.SequenceMatcher(None, source, target, autojunk=False).get_opcodes():
            if kind == "equal" or kind == "replace" and b-a == d-c:
                for left, right in zip(range(a, b), range(c, d)):
                    pairs.setdefault(target_offsets[right], set()).add(source_offsets[left])
        single = {right: next(iter(left)) for right, left in pairs.items() if len(left) == 1}
        reuse = Counter(single.values())
        for right, left in sorted(single.items()):
            if reuse[left] != 1:
                continue  # Ligatures/expansions have no independently measured boxes.
            index = match["text_start"]+right
            char = match["text"][right]
            result.append(dict(chars[left], text=char, text_start=index, text_end=index+1, word_index=number,
                               relation="exact" if char == chars[left]["detected"] else "corrected"))
            used.add(index)
    ordered = sorted(result, key=lambda item: item["text_start"])
    if image_path is not None and detector is not None:
        from .ocr_geometry import refine_cjk, refine_symbols, refine_cjk_contrast, refine_cjk_word_edges, refine_latin, recover_cjk_line_gaps, recover_measured_line_gaps, recover_cjk_anchored_gaps
        refine_cjk(image_path, report, ordered, line_boxes, detector, word_boundaries)
        refine_symbols(image_path, report, ordered, line_boxes, detector)
        refine_cjk_contrast(image_path, report, ordered, line_boxes, detector)
        refine_cjk_word_edges(image_path, report, ordered, line_boxes, detector)
        refine_latin(image_path, report, ordered, detector, measured, measured_lines)
        recover_cjk_line_gaps(image_path, report, ordered, line_boxes, detector, measured_lines)
        recover_measured_line_gaps(image_path, report, ordered, line_boxes, detector)
        recover_cjk_anchored_gaps(image_path, report, ordered, line_boxes, detector)
        match_order = sorted(range(len(report["matches"])),
                             key=lambda number: report["matches"][number]["text_start"])
        remap = {old: new for new, old in enumerate(match_order)}
        report["matches"] = [report["matches"][number] for number in match_order]
        for char in ordered:
            char["word_index"] = remap[char["word_index"]]
        ordered.sort(key=lambda char: char["text_start"])
        used.update(char["text_start"] for char in ordered)
    rejected, rejected_words = [], set()
    for char in ordered:
        box = char["box"]
        if char.pop("reject_word_geometry", False):
            rejected_words.add(char["word_index"])
        reason = char.pop("geometry_rejection", None)
        if not reason and box[2]-box[0] > 2*(box[3]-box[1]) and any(
                other is not char and box[0] <= other["box"][0] < other["box"][2] <= box[2]
                and box[1] < other["box"][3] and other["box"][1] < box[3] for other in ordered):
            reason = "字符框覆盖其他字符，无法独立定位"
        if reason:
            rejected.append(dict(char, reason=reason))
            rejected_words.add(char["word_index"])
            used.discard(char["text_start"])
    report["rejected_characters"] = rejected
    rejected_indexes = {char["text_start"] for char in rejected}
    report["characters"] = [char for char in ordered if char["text_start"] not in rejected_indexes]
    lines = {}
    for char in report["characters"]:
        line = tuple(report["matches"][char["word_index"]]["line"])
        lines.setdefault(line, []).append(char)
    for index, char in enumerate(report["characters"]):
        char["selection_box"] = list(char["box"])
        line = lines[tuple(report["matches"][char["word_index"]]["line"])]
        # Retain ink rectangles, and use the measured line's vertical envelope
        # for selection. This does not guarantee the PDF reader's line grouping.
        char["selection_box"][1] = min(item["box"][1] for item in line)
        char["selection_box"][3] = max(item["box"][3] for item in line)
        following = report["characters"][index+1] if index+1 < len(report["characters"]) else None
        if (following and report["matches"][following["word_index"]]["line"]
                == report["matches"][char["word_index"]]["line"]
                and following["text_start"] == char["text_end"]
                and following["box"][0] >= char["box"][2]):
            # PDF text advances include the measured inter-character gap.
            # Keep the original ink box separately, without invented equal widths.
            char["selection_box"][2] = following["box"][0]
    if extra_review and image_path is not None and detector is not None:
        from .ocr_extra_review import review_latin
        review_latin(image_path, report, detector, context_review=context_review, edge_review=edge_review)
        used.update(c["text_start"] for c in report["characters"])
    report["character_coverage"] = len(used)/sum(not c.isspace() for c in report["transcript"]) if report["transcript"].strip() else 1
    report["unplaced_characters"] = [{"text": char, "text_start": i, "text_end": i+1}
                                     for i, char in enumerate(report["transcript"]) if not char.isspace() and i not in used]
    report["coordinate_source"] = "tesseract-character-box"
    if image_path is not None and detector is not None:
        from .ocr_geometry import cjk
        for number, match in enumerate(report["matches"]):
            children = [char for char in report["characters"] if char["word_index"] == number]
            if number not in rejected_words and not any(cjk(char) for char in match["detected"]) and not any(
                    char.get("coordinate_source") == "image-ink-confirmed" for char in children
                    ) and not match.get("geometry_rejection"):
                continue
            positions = {char["text_start"] for char in children}
            match["positioned"] = all(index in positions for index in range(match["text_start"], match["text_end"])
                                      if not report["transcript"][index].isspace())
            if match["positioned"] and children:
                if extra_review and number in rejected_words:
                    match.pop("geometry_rejection", None)
                match["original_box"] = match["box"]
                match["box"] = [min(char["box"][0] for char in children), min(char["box"][1] for char in children),
                                max(char["box"][2] for char in children), max(char["box"][3] for char in children)]
            else:
                match["geometry_rejection"] = "词内字符的位置未全部确认"
        query, offsets = normalized(report["transcript"])
        grounded = {index for match in report["matches"] if match.get("positioned", True)
                    for index in range(match["text_start"], match["text_end"])}
        report["matched_characters"] = sum(offset in grounded for offset in offsets)
        report["coverage"] = report["matched_characters"]/len(query) if query else 1
        report["unplaced"] = []
        start = None
        for index in range(len(offsets)+1):
            if index < len(offsets) and offsets[index] not in grounded:
                if start is None:
                    start = offsets[index]
            elif start is not None:
                end = offsets[index-1]+1
                report["unplaced"].append({"text": report["transcript"][start:end], "text_start": start, "text_end": end})
                start = None
        if any(char.get("coordinate_source") == "image-ink-confirmed" for char in report["characters"]):
            report["coordinate_source"] += "+image-ink-confirmed"


def character_pdf(image_path, destination, report, dpi):
    """Place each selectable glyph at its measured rectangle in PDF coordinates."""
    with fitz.open() as document, fitz.open() as glyphs:
        page = document.new_page(width=report["width"]*72/dpi, height=report["height"]*72/dpi)
        page.insert_image(page.rect, filename=str(image_path))
        image_contents = page.get_contents()
        resource_ref = int(document.xref_get_key(page.xref, "Resources")[1].split()[0])
        _, image_resources = document.xref_get_key(resource_ref, "XObject")
        cache = {}
        for char in report["characters"]:
            checkpoint()
            text = char["text"]
            if text not in cache:
                glyph = glyphs.new_page(width=100, height=100)
                glyph.insert_htmlbox(fitz.Rect(10, 10, 90, 90), "<span>"+escape(text)+"</span>",
                                     css="*{margin:0;padding:0;font-size:20pt;line-height:1}", opacity=0)
                spans = [span for block in glyph.get_text("dict")["blocks"] for line in block.get("lines", [])
                         for span in line["spans"] if span["text"] == text]
                if not spans:
                    raise RuntimeError("无法生成该字符的定位文字层：" + text)
                cache[text] = (glyph.number, fitz.Rect(spans[0]["bbox"]))
        # Graft each glyph once. Repeated show_pdf_page calls otherwise create
        # a new wrapper, scan every existing resource, and edit page contents
        # for every occurrence. Keep the original glyph's font and clip.
        forms = {}
        for i, (text, (number, bounds)) in enumerate(cache.items()):
            checkpoint()
            xref = page.show_pdf_page(bounds, glyphs, number, clip=bounds, keep_proportion=False)
            forms[text] = (f"OTGlyph{i}", bounds * ~glyphs[number].transformation_matrix, xref)
        if not forms:
            document.save(destination, garbage=4, deflate=True)
            return
        document.xref_set_key(resource_ref, "XObject", image_resources)
        for name, _, xref in forms.values():
            document.xref_set_key(resource_ref, f"XObject/{name}", f"{xref} 0 R")
        matrix = ~page.transformation_matrix
        placements = []
        for char in report["characters"]:
            checkpoint()
            name, source, _ = forms[char["text"]]
            target = (fitz.Rect(char["selection_box"])*(72/dpi)) * matrix
            sx, sy = target.width/source.width, target.height/source.height
            tx, ty = target.x0-source.x0*sx, target.y0-source.y0*sy
            placements.append(
                f"q {sx:.8f} 0 0 {sy:.8f} {tx:.8f} {ty:.8f} cm "
                f"{source.x0:.8f} {source.y0:.8f} {source.width:.8f} {source.height:.8f} re W n /{name} Do Q\n")
        stream = document.get_new_xref()
        document.update_object(stream, "<<>>")
        document.update_stream(stream, "".join(placements).encode("ascii"))
        document.xref_set_key(page.xref, "Contents", "["+" ".join(f"{ref} 0 R" for ref in [*image_contents, stream])+"]")
        document.save(destination, garbage=4, deflate=True)


def _hocr_word(label, bounds, confidence, children, text=None, partial=False):
    content = "".join('<span class="ocrx_cinfo" title="x_bboxes {}">{}</span>'.format(
        " ".join(map(str, c["box"])), escape(c["text"])) for c in children)
    marker = (' data-partial="true" data-text-start="{}" data-text-end="{}"'.format(
        children[0]["text_start"], children[-1]["text_end"]) if partial else "")
    return '<span class="ocrx_word" id="word_{}"{} title="bbox {}; x_wconf {}">{}</span>'.format(
        label, marker, " ".join(map(str, bounds)), round(confidence), content if text is None else escape(text))


def write_outputs(image_path, base, text, tsv, dpi, output, hocr=None, granularity="character", detector=None,
                  layout_recovery=None, transcription_regions=None, extra_review=False, context_review=False,
                  edge_review=False):
    with Image.open(image_path) as image:
        width, height = image.size
    report = align(text, tsv, width, height, regions=transcription_regions)
    if hocr is not None:
        if transcription_regions is None:
            from .ocr_layout import (recover_detached_blocks, recover_display_lines, recover_layout,
                                     recover_primary_captions, recover_quoted_words)
            recover_primary_captions(image_path, report, tsv, hocr, detector)
            hocr = recover_layout(image_path, report, hocr, detector, dpi)
            if detector is not None:
                recover_detached_blocks(report, tsv)
                recover_quoted_words(report, tsv, hocr)
                recover_display_lines(image_path, report, tsv, hocr, detector)
        measured_characters(report, hocr, image_path, detector,
                            extra_review=extra_review and granularity == "character", context_review=context_review,
                            edge_review=edge_review)
    report["granularity"] = granularity
    if layout_recovery:
        report["layout_recovery"] = layout_recovery
    base.with_suffix(".alignment.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if output in ("both", "searchable"):
        if granularity == "character":
            character_pdf(image_path, base.with_suffix(".pdf"), report, dpi)
            return report
        with fitz.open() as document:
            page = document.new_page(width=width*72/dpi, height=height*72/dpi)
            page.insert_image(page.rect, filename=str(image_path))
            for match in report["matches"]:
                if not match.get("positioned", True):
                    continue
                box = fitz.Rect(match["box"])*(72/dpi)
                # These are word rectangles, not guessed per-character boxes.
                html = '<span style="font-family:sans-serif;font-size:{}pt;line-height:1;white-space:nowrap">{}</span>'.format(
                    max(1, box.height*.8), escape(match["text"]))
                page.insert_htmlbox(box, html, css="*{margin:0;padding:0}", opacity=0)
            document.save(base.with_suffix(".pdf"), garbage=4, deflate=True)
    elif output == "tsv":
        stream = io.StringIO()
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(["level", "page_num", "block_num", "par_num", "line_num", "word_num",
                         "left", "top", "width", "height", "conf", "text"])
        for n, match in enumerate(report["matches"], 1):
            if not match.get("positioned", True):
                continue
            x0, y0, x1, y1 = match["box"]
            writer.writerow([5, 1, *match["line"], n, x0, y0, x1-x0, y1-y0, match["confidence"], match["text"]])
        base.with_suffix(".tsv").write_text(stream.getvalue(), encoding="utf-8")
    elif output == "hocr":
        spans = []
        for n, match in enumerate(report["matches"], 1):
            children = [c for c in report.get("characters", []) if c["word_index"] == n-1]
            if not match.get("positioned", True):
                if (extra_review and granularity == "character" and any(
                        c.get("geometry_verification", {}).get("method") in
                        ("dual-model-8-connected-ink", "dual-model-anchored-context", "dual-model-word-edge")
                        for c in children)):
                    # Do not join confirmed fragments across an unresolved letter.
                    pieces = []
                    for c in children:
                        if not pieces or pieces[-1][-1]["text_end"] != c["text_start"]:
                            pieces.append([])
                        pieces[-1].append(c)
                    for i, piece in enumerate(pieces, 1):
                        bounds = [min(c["box"][0] for c in piece), min(c["box"][1] for c in piece),
                                  max(c["box"][2] for c in piece), max(c["box"][3] for c in piece)]
                        spans.append(_hocr_word(f"{n}_part_{i}", bounds, match["confidence"], piece, partial=True))
                continue
            spans.append(_hocr_word(n, match["box"], match["confidence"], children,
                                    None if granularity == "character" else match["text"]))
        base.with_suffix(".hocr").write_text(
            '<!doctype html><html><head><meta charset="utf-8"></head><body><div class="ocr_page" '
            'id="page_1" title="bbox 0 0 {} {}">{}</div></body></html>'.format(width, height, " ".join(spans)), encoding="utf-8")
    return report
