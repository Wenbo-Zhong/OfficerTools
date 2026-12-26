"""Add missing words from uniquely anchored measured lines without reordering."""
import copy
import csv
import io
import re
import tempfile
from collections import Counter
from pathlib import Path

from lxml import html
from PIL import Image

from .common import checkpoint, run_cmd
from .ocr_geometry.confirmation import _confirmation_detector
from .ocr_geometry.crops import _crop_recognition
from .ocr_geometry.ink import _components, _ink


def _overlaps(left, right):
    return max(left[0], right[0]) < min(left[2], right[2]) and max(left[1], right[1]) < min(left[3], right[3])


def _measured_caption(rows, measured):
    """Require one intact hOCR line with glyphs contained in their TSV words."""
    words = []
    for text, box, _ in rows:
        nodes = measured.get(box, ())
        if len(nodes) != 1:
            return False
        node = nodes[0]
        chars = node.find_class("ocrx_cinfo")
        if [char.text_content() for char in chars] != list(text):
            return False
        for char in chars:
            bounds = re.search(r"\bx_bboxes\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)", char.get("title", ""))
            if not bounds:
                return False
            a, b, c, d = map(int, bounds.groups())
            if not (box[0] <= a < c <= box[2] and box[1] <= b < d <= box[3]):
                return False
        words.append(node)
    line = next((node for node in words[0].iterancestors()
                 if "ocr_line" in node.classes or "ocrx_line" in node.classes), None)
    return line is not None and line.find_class("ocrx_word") == words


def _display_crops(image, node, box, token, spaced, score):
    """Require every hOCR glyph to match an independent ink component."""
    x, y, right, bottom = box
    if not (0 <= x < right <= image.width and 0 <= y < bottom <= image.height
            and (right-x)*(bottom-y) <= 262144):
        return
    gray, mask = _ink(image.crop(box))
    runs = _components(mask)
    glyphs = node.find_class("ocrx_cinfo")
    if len(runs) != len(token) or len(glyphs) != len(token):
        return
    for char, glyph, (a, b, c, d) in zip(token, glyphs, runs):
        title = glyph.get("title", "")
        bounds = re.search(r"\bx_bboxes\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)", title)
        confidence = re.search(r"\bx_conf\s+(\d+(?:\.\d+)?)(?=;|\s|$)", title)
        if (glyph.text_content() != char or not bounds or not confidence
                or not 95 <= float(confidence[1]) <= 100
                or tuple(map(int, bounds.groups())) != (x+a, y+b, x+c, y+d)):
            return
    # A spaced heading can contain a separator read as a letter when read
    # together. Re-read each measured part, including the separator itself.
    parts = list(re.finditer(r"[A-Z0-9]+|[^A-Z0-9]", token)) if spaced else []
    if len(parts) == 3 and all(len(piece[0]) >= 3 for piece in (parts[0], parts[2])):
        return [(piece[0], (runs[piece.start()][0], min(r[1] for r in runs[piece.start():piece.end()]),
                            runs[piece.end()-1][2], max(r[3] for r in runs[piece.start():piece.end()])),
                 gray, 90) for piece in parts]
    if score >= 85:
        return [(token, (0, 0, *gray.size), gray, 85)]


def recover_display_lines(image_path, report, tsv, hocr, detector):
    """Confirm unique suffixes of otherwise unplaced headings and captions.

    A damaged line prefix is never assigned. All accepted words must have
    physical TSV and hOCR evidence, literal transcript offsets, and two
    independent readings of the original pixels.
    """
    from .ocr_alignment import normalized

    if not detector or "ocr_header" not in hocr and "ocr_caption" not in hocr:
        return
    options = detector[1]
    if (not report["unplaced"] or "--psm" not in options or options[options.index("--psm")+1] != "3"
            or "-l" not in options or "eng" not in options[options.index("-l")+1].split("+")):
        return
    root = html.fromstring(hocr.encode("utf-8"), parser=html.HTMLParser(encoding="utf-8"))
    special = root.find_class("ocr_caption") + root.find_class("ocr_header")
    if not special:
        return
    # measured_characters indexes by word bounds. An ambiguous duplicate
    # must not replace the verified word when the final map is assembled.
    measured = Counter()
    for word in root.find_class("ocrx_word"):
        bounds = re.search(r"\bbbox\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)", word.get("title", ""))
        if bounds:
            measured[tuple(map(int, bounds.groups()))] += 1
    records, all_words = {}, []
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t"):
        if row.get("level") != "5" or not row.get("text", "").strip():
            continue
        try:
            line = tuple(int(row[k]) for k in ("block_num", "par_num", "line_num"))
            x, y, w, h = (int(row[k]) for k in ("left", "top", "width", "height"))
            score = float(row["conf"])
        except (KeyError, ValueError, TypeError):
            return
        box = (x, y, x+w, y+h)
        if box in records:
            return
        records[box] = (line, row["text"], score)
        all_words.append(row["text"])
    text = report["transcript"]
    query, offsets = normalized(text)
    source = normalized("".join(all_words))[0]
    occupied = {tuple(m["line"]) for m in report["matches"]}
    candidates = []
    for node in special:
        words = node.find_class("ocrx_word")
        if not 2 <= len(words) <= 24:
            continue
        suffix = []
        for word in reversed(words):
            bounds = re.search(r"\bbbox\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)", word.get("title", ""))
            if not bounds:
                break
            box = tuple(map(int, bounds.groups()))
            if box not in records or measured[box] != 1:
                break
            line, token, score = records[box]
            # Leading folios are often fused with an adjacent ornament. A
            # number may end an alphabetic title, never anchor its beginning.
            if token.isdecimal() and suffix and not suffix[0][2].isdecimal():
                break
            if (line in occupied or not 0 <= score <= 100
                    or not re.fullmatch(r"[A-Z0-9]+(?:[-&/][A-Z0-9]+)?", token)
                    or len(token) > 32 or suffix and (suffix[0][0] != line or box[2] >= suffix[0][1][0])):
                break
            suffix.insert(0, (line, box, token, score, word))
        if not suffix:
            continue
        literal = "".join(row[2] for row in suffix)
        if sum(c.isalpha() for c in literal) < 10 or len(literal) > 128:
            continue
        key = literal.lower()
        start = query.find(key)
        if (start < 0 or query.find(key, start+1) >= 0
                or source.find(key) < 0 or source.find(key) != source.rfind(key)):
            continue
        indexes = offsets[start:start+len(key)]
        first, last = indexes[0], indexes[-1]+1
        if ((first and not text[first-1].isspace()) or text[last:].lstrip(" \t")[:1] not in ("", "\r", "\n")
                or re.sub(r"[ \t]+", "", text[first:last]) != literal):
            continue
        if any(_overlaps(box, other) for _, box, *_ in suffix for other in records if other != box):
            continue
        if max(row[1][1] for row in suffix) >= min(row[1][3] for row in suffix):
            continue
        if len(candidates) >= 16:
            return
        candidates.append((suffix, indexes))
    if not candidates:
        return
    companion = _confirmation_detector(detector)
    if not companion:
        return
    with Image.open(image_path) as image, tempfile.TemporaryDirectory(prefix="ocr-display-") as temp:
        for suffix, indexes in candidates:
            checkpoint()
            if any(max(indexes[0], m["text_start"]) < min(indexes[-1]+1, m["text_end"])
                   or any(_overlaps(row[1], m["box"]) for row in suffix) for m in report["matches"]):
                continue
            confirmed, offset = [], 0
            for line, box, token, score, node in suffix:
                first = indexes[offset]
                offset += len(token)
                end = indexes[offset-1]+1
                value = text[first:end]
                if value != token and not re.fullmatch(r"\S(?:[ \t]+\S)+", value):
                    break
                crops = _display_crops(image, node, box, token, value != token, score)
                if not crops:
                    break
                evidence = []
                for part, region, gray, minimum in crops:
                    readings = [_crop_recognition(gray, region, tool, Path(temp), 7, "eng")
                                for tool in (detector, companion[0])]
                    if any(r["detected"] != part or not minimum <= r["confidence"] <= 100 for r in readings):
                        break
                    evidence.append(dict(text=part, region=list(region), readings=readings))
                if len(evidence) != len(crops):
                    break
                confirmed.append(dict(text=value, detected=token, text_start=first, text_end=end,
                                      box=list(box), line=list(line), confidence=score, relation="exact",
                                      layout_source="tesseract-display-line", crop_readings=evidence,
                                      confirmation_model=companion[1]))
            else:
                report["matches"].extend(confirmed)


def recover_primary_captions(image_path, report, tsv, hocr, detector):
    """Place an isolated primary line skipped by global reading-order alignment.

    The whole line must be unique on both sides. Validate every primary word
    crop with both models before admitting any part of a detached caption.
    """
    from .ocr_alignment import normalized

    if not detector or not report["unplaced"]:
        return
    options = detector[1]
    if ("--psm" not in options or options[options.index("--psm")+1] != "3"
            or "-l" not in options or "eng" not in options[options.index("-l")+1].split("+")):
        return
    lines, blocks = {}, Counter()
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t"):
        if row.get("level") != "5" or not row.get("text", "").strip():
            continue
        try:
            line = tuple(int(row[k]) for k in ("block_num", "par_num", "line_num"))
            x, y, w, h = (int(row[k]) for k in ("left", "top", "width", "height"))
            confidence = float(row["conf"])
        except (KeyError, ValueError, TypeError):
            return
        if line not in lines:
            blocks[line[0]] += 1
        lines.setdefault(line, []).append((row["text"], (x, y, x+w, y+h), confidence))
    tokens = {key: normalized("".join(word for word, _, _ in rows))[0] for key, rows in lines.items()}
    occurrences = Counter(tokens.values())
    occupied = {match["line"][0] for match in report["matches"]}
    text = report["transcript"]
    query = normalized(text)[0]
    candidates = []
    for line, rows in lines.items():
        checkpoint()
        token = tokens[line]
        if (blocks[line[0]] != 1 or line[0] in occupied or occurrences[token] != 1
                or not 3 <= len(rows) <= 32 or len(token) < 12
                or not all(w.isascii() and w.isalpha() for w, _, _ in rows)):
            continue
        start = query.find(token)
        if start < 0 or query.find(token, start+1) >= 0:
            continue
        pattern = r"(?aim)^[ \t]*" + r"[ \t]+".join("("+w+")" for w, _, _ in rows) + r"[ \t]*\r?$"
        hit = re.search(pattern, text)
        if not hit:
            continue
        if (any(not (0 <= a < c <= report["width"] and 0 <= b < d <= report["height"]
                     and 0 <= score <= 100) for _, (a, b, c, d), score in rows)
                or any(a[1][2] > b[1][0] for a, b in zip(rows, rows[1:]))
                or any(max(hit.start(), m["text_start"]) < min(hit.end(), m["text_end"])
                       or any(_overlaps(box, m["box"]) for _, box, _ in rows) for m in report["matches"])):
            continue
        candidates.append((line, rows, hit))
    if not candidates:
        return
    companion = _confirmation_detector(detector)
    if not companion:
        return
    root = html.fromstring(hocr.encode("utf-8"), parser=html.HTMLParser(encoding="utf-8"))
    measured = {}
    for node in root.find_class("ocrx_word"):
        bounds = re.search(r"\bbbox\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)", node.get("title", ""))
        if bounds:
            measured.setdefault(tuple(map(int, bounds.groups())), []).append(node)
    with Image.open(image_path) as image, tempfile.TemporaryDirectory(prefix="ocr-caption-") as temporary:
        for line, rows, hit in candidates:
            if not _measured_caption(rows, measured):
                continue
            if any(_overlaps(box, other) for _, box, _ in rows for key, group in lines.items()
                   if key != line for _, other, _ in group):
                continue
            confirmed = []
            for n, (word, box, score) in enumerate(rows, 1):
                gray, _ = _ink(image.crop(box))
                readings = [_crop_recognition(gray, (0, 0, *gray.size), tool, Path(temporary), 7, "eng")
                            for tool in (detector, companion[0])]
                if any(not 85 <= r["confidence"] <= 100 or not r["detected"].isascii()
                       or r["detected"].lower() != word.lower()
                       for r in readings):
                    break
                confirmed.append(dict(text=hit[n], detected=word, text_start=hit.start(n), text_end=hit.end(n),
                                      box=list(box), line=list(line), confidence=score,
                                      relation="exact" if hit[n] == word else "corrected",
                                      layout_source="tesseract-primary-isolated-line",
                                      line_anchor=[hit.start(1), hit.end(len(rows))],
                                      crop_readings=readings, confirmation_model=companion[1]))
            else:
                report["matches"].extend(confirmed)


_QUOTES = str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'"})
_SPACED_HEADING = re.compile(r"(?m)^[ \t]*([A-Za-z](?:[ \t]+[A-Za-z]){5,23})[ \t]*$")


def comparable_quotes(text):
    """Use printer's quotes as spelling evidence without modifying the transcript."""
    from .ocr_alignment import normalized
    return normalized(text.translate(_QUOTES))[0]


def recover_quoted_words(report, tsv, hocr=None):
    """Recover a measured quoted word only inside a uniquely anchored full line."""
    from .ocr_alignment import normalized

    text = report["transcript"]
    query, offsets = normalized(text.translate(_QUOTES))
    lines, existing = {}, report["matches"]
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t"):
        if row.get("level") != "5" or not row.get("text", "").strip():
            continue
        try:
            line = tuple(int(row[key]) for key in ("block_num", "par_num", "line_num"))
            x, y, w, h = (int(row[key]) for key in ("left", "top", "width", "height"))
            confidence = float(row["conf"])
        except (KeyError, ValueError, TypeError):
            continue
        lines.setdefault(line, []).append((row["text"], [x, y, x+w, y+h], confidence))
    anchors = {(tuple(match["line"]), tuple(match["box"])): match for match in existing}
    glyph_evidence = {}
    if hocr:
        root = html.fromstring(hocr.encode("utf-8"), parser=html.HTMLParser(encoding="utf-8"))
        for node in root.find_class("ocrx_word"):
            bounds = re.search(r"\bbbox\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)", node.get("title", ""))
            if not bounds:
                continue
            boxes, chars = [], []
            for glyph in node.find_class("ocrx_cinfo"):
                title = glyph.get("title", "")
                box = re.search(r"\bx_bboxes\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)", title)
                confidence = re.search(r"\bx_conf\s+([\d.]+)", title)
                char = glyph.text_content()
                if not box or not confidence or len(char) != 1 or not 95 <= float(confidence[1]) <= 100:
                    break
                boxes.append(tuple(map(int, box.groups())))
                chars.append(char)
            else:
                parent = tuple(map(int, bounds.groups()))
                if boxes and all(parent[0] <= a < c <= parent[2] and parent[1] <= b < d <= parent[3]
                                 for a, b, c, d in boxes) and all(a[2] <= b[0] for a, b in zip(boxes, boxes[1:])):
                    glyph_evidence[parent] = "".join(chars)
    added = []
    for line, rows in lines.items():
        checkpoint()
        if len(rows) < 3 or not any(word.translate(_QUOTES) != word for word, _, _ in rows):
            continue
        words = [comparable_quotes(word) for word, _, _ in rows]
        token = "".join(words)
        start = query.find(token)
        if len(token) < 12 or start < 0 or query.find(token, start+1) >= 0 or not all(words):
            continue
        intervals = []
        for word in words:
            intervals.append((offsets[start], offsets[start+len(word)-1]+1))
            start += len(word)
        # Require the measured sequence to land on word boundaries. Exact
        # hyphenated line endings can legitimately be followed by a newline.
        if any((begin and not text[begin-1].isspace()) or
               (end < len(text) and not text[end].isspace()) for begin, end in intervals):
            continue
        confirmed = [i for i, (_, box, _) in enumerate(rows)
                     if (anchor := anchors.get((line, tuple(box))))
                     and (anchor["text_start"], anchor["text_end"]) == intervals[i]]
        if len(confirmed) < 2 or any(a[1][2] > b[1][0] for a, b in zip(rows, rows[1:])):
            continue
        for i, (word, box, confidence) in enumerate(rows):
            begin, end = intervals[i]
            spelling = text[begin:end]
            # Curly quotes can depress word confidence despite separated,
            # confident glyphs. Require extra exact neighboring word anchors.
            confident = 85 <= confidence <= 100 or (
                70 <= confidence < 85 and len(confirmed) >= 3 and glyph_evidence.get(tuple(box)) == word)
            if (not confident or spelling == word
                    or spelling.translate(_QUOTES) != word.translate(_QUOTES)
                    or not any(c in word for c in "“”‘’")
                    or not (0 <= box[0] < box[2] <= report["width"]
                            and 0 <= box[1] < box[3] <= report["height"])):
                continue
            if any(_overlaps(box, old["box"]) or max(begin, old["text_start"]) < min(end, old["text_end"])
                   for old in existing + added):
                continue
            added.append(dict(text=spelling, detected=word, box=box, confidence=confidence,
                              line=list(line), text_start=begin, text_end=end, relation="corrected",
                              similarity=1., layout_source="tesseract-unique-quoted-line"))
    if added:
        existing.extend(added)
        report["layout_quoted_words"] = len(added)


def recover_detached_blocks(report, tsv):
    """Place exact, unique runs of measured lines from an unmatched block."""
    from .ocr_alignment import align, normalized

    blocks = {}
    records = []
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t"):
        if row.get("level") != "5" or not row.get("text", "").strip():
            continue
        try:
            block, paragraph, line = (int(row[key]) for key in ("block_num", "par_num", "line_num"))
            confidence = float(row["conf"])
        except (KeyError, ValueError, TypeError):
            continue
        blocks.setdefault((block, paragraph), {}).setdefault(line, []).append((row, confidence))
        records.append(row)
    text = report["transcript"]
    tokens = [(normalized(match.group())[0], match.start(), match.end())
              for match in re.finditer(r"\S+", text)]
    if not records:
        return
    existing = report["matches"]
    occupied_blocks = {(match["line"][0], match["line"][1]) for match in existing}
    candidates = []
    for key, rows_by_line in blocks.items():
        if key in occupied_blocks or not 3 <= len(rows_by_line) <= 32:
            continue
        lines = list(rows_by_line.values())
        # Match either the whole paragraph or a complete run after an
        # incorrectly recognized boundary row; never align a partial row.
        for size in range(len(lines), 2, -1):
            found = []
            for start in range(len(lines) - size + 1):
                rows = [item for line in lines[start:start+size] for item in line]
                if not 5 <= len(rows) <= 128 or any(not 85 <= confidence <= 100 for _, confidence in rows):
                    continue
                words = [normalized(row["text"])[0] for row, _ in rows]
                if sum(map(len, words)) < 24 or any(not word for word in words):
                    continue
                hits = [i for i, token in enumerate(tokens) if token[0] == words[0]
                        and [item[0] for item in tokens[i:i+len(words)]] == words]
                if len(hits) != 1:
                    continue
                i = hits[0]
                begin, end = tokens[i][1], tokens[i+len(words)-1][2]
                if any(max(begin, old["text_start"]) < min(end, old["text_end"]) for old in existing):
                    continue
                stream = io.StringIO()
                writer = csv.DictWriter(stream, fieldnames=list(records[0]), delimiter="\t")
                writer.writeheader()
                writer.writerows(row for row, _ in rows)
                matches = align(text[begin:end], stream.getvalue(), report["width"], report["height"])["matches"]
                if len(matches) != len(rows) or any(
                        normalized(match["text"])[0] != normalized(row["text"])[0]
                        for match, (row, _) in zip(matches, rows)):
                    continue
                if any(_overlaps(match["box"], other["box"])
                       for n, match in enumerate(matches) for other in existing + matches[:n]):
                    continue
                found.append([dict(match, text_start=match["text_start"]+begin,
                                   text_end=match["text_end"]+begin, line_anchor=[begin, end],
                                   layout_source="tesseract-unique-detached-block") for match in matches])
            if found:
                if len(found) == 1:
                    candidates.extend(found)
                break
    added = [match for i, group in enumerate(candidates)
             if not any(_overlaps(a["box"], b["box"]) or
                        max(a["text_start"], b["text_start"]) < min(a["text_end"], b["text_end"])
                        for j, other in enumerate(candidates) if i != j for a in group for b in other)
             for match in group]
    if added:
        existing.extend(added)
        report["layout_detached_blocks"] = {"added_words": len(added),
                                             "added_lines": len({tuple(match["line"]) for match in added})}


def _spaced_headings(report, lines, measured, occupied):
    """Match an isolated letter-spaced heading with independently measured glyphs."""
    from .ocr_alignment import normalized

    text = report["transcript"]
    query, _ = normalized(text)
    headings = {}
    for match in _SPACED_HEADING.finditer(text):
        heading = match[1]
        token = "".join(heading.split()).lower()
        if query.count(token) == 1:
            headings[token] = match
    candidates = []
    for number, rows in enumerate(lines, 1):
        if len(rows) != 1 or not re.fullmatch(r"[A-Za-z]{6,24}", rows[0]["text"]):
            continue
        row = rows[0]
        heading = headings.get(row["text"].lower())
        if heading is None or "".join(heading[1].split()) != row["text"]:
            continue
        try:
            x, y, w, h = map(int, (row[key] for key in ("left", "top", "width", "height")))
            confidence = float(row["conf"])
        except (KeyError, ValueError, TypeError):
            continue
        box = (x, y, x+w, y+h)
        evidence = measured.get(box)
        if (not evidence or len(evidence[1].find_class("ocrx_word")) != 1
                or not 85 <= confidence <= 100
                or not (0 <= x < box[2] <= report["width"] and 0 <= y < box[3] <= report["height"])):
            continue
        chars, boxes = [], []
        for glyph in evidence[0].find_class("ocrx_cinfo"):
            title = glyph.get("title", "")
            bounds = re.search(r"\bx_bboxes\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)", title)
            score = re.search(r"\bx_conf\s+([\d.]+)", title)
            if not bounds or not score or not 95 <= float(score[1]) <= 100:
                break
            a, b, c, d = map(int, bounds.groups())
            if not (x <= a < c <= box[2] and y <= b < d <= box[3]) or boxes and boxes[-1][2] >= a:
                break
            boxes.append((a, b, c, d))
            chars.append(glyph.text_content())
        else:
            begin, end = heading.span(1)
            if chars != list(row["text"]) or any(
                    _overlaps(box, old["box"]) or max(begin, old["text_start"]) < min(end, old["text_end"])
                    for old in occupied):
                continue
            candidates.append((number, dict(text=heading[1], detected=row["text"], box=list(box),
                               text_start=begin, text_end=end, confidence=confidence, relation="corrected",
                               similarity=1., layout_source="tesseract-sparse-spaced-heading"), evidence))
    return [(number, match, evidence) for number, match, evidence in candidates
            if not any(other is not match and (_overlaps(match["box"], other["box"])
                       or match["text_start"] == other["text_start"]) for _, other, _ in candidates)]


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
    # Duplicates in the image are as ambiguous as repeats in the transcript.
    tokens = [normalized("".join(row["text"] for row in rows))[0] for rows in lines.values()]
    occurrences = Counter(tokens)
    for number, (rows, token) in enumerate(zip(lines.values(), tokens), 1):
        if occurrences[token] != 1:
            continue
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
    headings = _spaced_headings(report, lines.values(), measured, report["matches"]+added)
    if not added and not headings:
        return hocr
    if added:
        report["matches"].extend(added)
        report["layout_supplement"] = {
            "mode": 11, "added_words": len(added), "added_lines": len(wrappers),
            "reason": "unique-measured-line-in-transcript",
        }
    for number, match, (word, parent) in headings:
        match["line"] = [block+1, 1, number]
        report["matches"].append(match)
        wrapper = html.Element("div", {"class": "ocr_line", "title": parent.get("title", "")})
        wrapper.append(copy.deepcopy(word))
        wrappers.append(html.tostring(wrapper, encoding="unicode"))
    return "<div>"+hocr+"".join(wrappers)+"</div>"


def recover_layout(image_path, report, hocr, detector, dpi):
    """Probe sparse lines only when an automatic layout left Latin words out."""
    if not detector:
        return hocr
    executable, options = detector
    if "--psm" not in options or options[options.index("--psm")+1] != "3":
        return hocr
    if (not any(re.search(r"[A-Za-z]{3,}", item["text"]) for item in report["unplaced"])
            and not _SPACED_HEADING.search(report["transcript"])):
        return hocr
    options = list(options)
    options[options.index("--psm")+1] = "11"
    with tempfile.TemporaryDirectory(prefix="ocr-layout-") as temporary:
        base = Path(temporary).resolve()/"sparse"
        run_cmd([executable, str(image_path), str(base)]+options+
                ["--dpi", str(dpi), "-c", "hocr_char_boxes=1", "tsv", "hocr"])
        return supplement_lines(report, hocr, base.with_suffix(".tsv").read_text("utf-8"),
                                base.with_suffix(".hocr").read_text("utf-8"))
