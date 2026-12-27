"""Read a measured substring around ambiguous English glyphs, anchored on known ink."""
from pathlib import Path
import re
import tempfile

from lxml import html

from .common import checkpoint, run_cmd
from .ocr_extra_review import _islands, _overlap
from .ocr_geometry.crops import _options, _save
from .ocr_geometry.ink import _ink


def _window(gray, word, char, box, anchors):
    """Choose one proper substring before recognition. Never shop among OCR replies."""
    token = word["text"]
    x, y, r, b = word["box"]
    _, mask = _ink(gray.crop((x-1, y-1, r+1, b+1)))
    if mask.getbbox() != (1, 1, r-x+1, b-y+1):
        return
    parts = _islands(mask, token)
    if not parts:
        return
    index = char["text_start"]-word["text_start"]
    for size in range(min(4, len(token)-1), 1, -1):
        for start in range(max(0, index-size+1), min(index, len(token)-size)+1):
            group = parts[start:start+size]
            text = token[start:start+size]
            if not text.isalpha() or not all(clean for _, clean in group):
                continue
            if any(first[0][2] > second[0][0] for first, second in zip(group, group[1:])):
                continue
            bounds = (group[0][0][0], min(g[0][1] for g in group),
                      group[-1][0][2], max(g[0][3] for g in group))
            if mask.crop(bounds).histogram()[255] != sum(mask.crop(g).histogram()[255] for g, _ in group):
                continue

            def absolute(rect):
                return [rect[0]+x-1, rect[1]+y-1, rect[2]+x-1, rect[3]+y-1]

            boxes = [absolute(g) for g, _ in group]
            if boxes[index-start] != box:
                continue
            first = word["text_start"]+start
            known = [i for i in range(size) if first+i in anchors]
            if known and all(anchors[first+i] == (char["word_index"], text[i], boxes[i]) for i in known):
                return dict(text=text, box=absolute(bounds), boxes=boxes, index=index-start, anchors=known)


def _reading(page, window):
    """Require one word and exact boxes for every character, including the anchor."""
    words = page.find_class("ocrx_word")
    if len(words) != 1:
        return
    score = re.search(r"\bx_wconf ([\d.]+)", words[0].get("title", ""))
    if not score or not 85 <= float(score[1]) <= 100:
        return
    cells = words[0].find_class("ocrx_cinfo")
    if len(cells) != len(window["text"]):
        return
    origin = window["box"]
    confidence = []
    for node, symbol, box in zip(cells, window["text"], window["boxes"], strict=True):
        m = re.search(r"\bx_bboxes (\d+) (\d+) (\d+) (\d+); x_conf ([\d.]+)", node.get("title", ""))
        if not m or node.text_content() != symbol or not 95 <= float(m[5]) <= 100:
            return
        if [int(m[i+1])-10+origin[i % 2] for i in range(4)] != box:
            return
        confidence.append(float(m[5]))
    return dict(detected=window["text"], boxes=window["boxes"], confidence=float(score[1]),
                character_confidences=confidence)


def _read_windows(gray, windows, detector):
    exe, options = _options(detector, 7, "eng")
    index = options.index("--tessdata-dir")+1
    options[index] = str(Path(options[index]).resolve())
    results = []
    for first in range(0, len(windows), 32):
        group = windows[first:first+32]
        with tempfile.TemporaryDirectory(prefix="ocr-context-") as folder:
            root = Path(folder).resolve()
            names = []
            for i, window in enumerate(group):
                checkpoint()
                name = f"page-{i}.png"
                _save(gray, window["box"], root/name, 10)
                names.append(name)
            (root/"pages.txt").write_text("\n".join(names)+"\n", "utf-8")
            run_cmd([exe, "pages.txt", "batch", *options, "--dpi", "300", "-c", "hocr_char_boxes=1", "hocr"],
                    cwd=str(root))
            pages = html.fromstring((root/"batch.hocr").read_bytes(),
                                    parser=html.HTMLParser(encoding="utf-8")).find_class("ocr_page")
            if len(pages) != len(group):
                raise RuntimeError("英文局部复核未返回完整的逐页结果。")
            for page, window, name in zip(pages, group, names, strict=True):
                if not page.get("title", "").startswith(f'image "{name}";'):
                    raise RuntimeError("英文局部复核的裁图顺序异常。")
                results.append(_reading(page, window))
    return results


def review_context(gray, report, models, candidates, words, isolated, verified):
    """Keep previous results intact. Both models must agree on the word and the local run."""
    anchors = {c["text_start"]: (c["word_index"], c["text"], c["box"]) for c in report["characters"]}
    occupied = [c["selection_box"] for c in report["characters"]]
    # Include conflicting first-pass proposals, even those which were not placed.
    occupied.extend(c["box"] for c in verified)
    choices = []
    for (index, char, box), readings in zip(candidates, isolated, strict=True):
        checkpoint()
        if char["text_start"] in anchors or any(_overlap(box, old) for old in occupied):
            continue
        if all(row["confidence"] >= 85 for row in readings):
            continue  # Do not overrule confident isolated readings.
        word = report["matches"][char["word_index"]]
        window = _window(gray, word, char, box, anchors)
        if window:
            choices.append((char, box, window, words[index], readings))
    windows = [item[2] for item in choices]
    pairs = zip(*(_read_windows(gray, windows, engine) for engine in models), strict=True)
    added = set()
    for (char, box, window, word, prior), pair in zip(choices, pairs, strict=True):
        if len(pair) != 2 or not all(pair):
            continue
        if any(other is not char and _overlap(box, bounds) for other, bounds, *_ in choices):
            continue
        previous = dict(char)
        previous.pop("word_index")
        proof = dict(method="dual-model-anchored-context", word=word, previous=previous,
                     isolated=prior, context=window, readings=pair)
        result = dict(char, box=box, selection_box=box.copy(), coordinate_source="image-ink-confirmed",
                      geometry_verification=proof)
        result.pop("reason")
        report["characters"].append(result)
        added.add(char["text_start"])
    report["characters"].sort(key=lambda c: c["text_start"])
    report["rejected_characters"] = [c for c in report["rejected_characters"] if c["text_start"] not in added]
    report["extra_review"].update(context_windows=len(windows), context_added=len(added))
    report["extra_review"]["added_characters"] += len(added)
