"""Confirm clean word ends without cutting a connected pair inside the word."""
from collections import defaultdict
from pathlib import Path
import re
import tempfile

from PIL import ImageOps

from .common import checkpoint
from .ocr_context_review import _read_windows
from .ocr_extra_review import _islands, _overlap, _passes
from .ocr_geometry.crops import _crop_recognitions
from .ocr_geometry.ink import _components, _ink


def _windows(gray, word, chars, occupied):
    """Pick at most one proper prefix and suffix, using geometry only."""
    token = word["text"]
    if (token != word["detected"] or not re.fullmatch(r"[A-Za-z]{3,32}[.,;:-]?", token)
            or word.get("confidence") is None or not 85 <= word["confidence"] <= 100
            or len(chars) != len(token)):
        return
    for i, (char, symbol) in enumerate(zip(chars, token)):
        if (char["text_start"] != word["text_start"]+i or char["text"] != symbol
                or char["detected"] != symbol or char.get("confidence") is None
                or not 95 <= char["confidence"] <= 100):
            return
    x, y, right, bottom = word["box"]
    if not (0 < x < right < gray.width and 0 < y < bottom < gray.height
            and (right-x+2)*(bottom-y+2) <= 262144):
        return
    _, mask = _ink(gray.crop((x-1, y-1, right+1, bottom+1)))
    if mask.getbbox() != (1, 1, right-x+1, bottom-y+1) or _islands(mask, token):
        return  # The ordinary review handles independently partitioned words.
    runs = _components(mask)

    def absolute(box):
        return [box[0]+x-1, box[1]+y-1, box[2]+x-1, box[3]+y-1]

    if not token[-1].isalpha():
        if not runs or "reason" in chars[-1] or chars[-1]["box"] != absolute(runs[-1]):
            return
        token, chars, runs = token[:-1], chars[:-1], runs[:-1]
    if len(runs) >= len(token):
        return
    for side in ("prefix", "suffix"):
        # Leave at least one entire projection run outside the proposed text.
        # The unaccounted-for letters never receive a share of that ink.
        for count in range(min(5, len(runs)-1), 1, -1):
            start = 0 if side == "prefix" else len(token)-count
            region = runs[:count] if side == "prefix" else runs[-count:]
            boxes = [absolute(run) for run in region]
            letters = chars[start:start+count]
            text = token[start:start+count]
            anchors = [i for i, char in enumerate(letters) if "reason" not in char]
            if not anchors or len(anchors) == count:
                continue
            if any(letters[i]["box"] != boxes[i] for i in anchors):
                continue
            if any(not _overlap(char["box"], box) or any(_overlap(box, old) for old in occupied)
                   for char, box in zip(letters, boxes) if "reason" in char):
                continue
            if not all(_islands(ImageOps.expand(mask.crop(run), 1), letter)
                       for run, letter in zip(region, text)):
                continue
            bounds = [boxes[0][0], min(b[1] for b in boxes), boxes[-1][2], max(b[3] for b in boxes)]
            yield dict(text=text, box=bounds, boxes=boxes, start=start, anchors=anchors, side=side)
            break


def review_edges(gray, report, models):
    """Both models must read the full word and reproduce each local ink box."""
    stats = report["extra_review"]
    stats.update(edge_windows=0, edge_added=0)
    groups = defaultdict(list)
    for char in report["rejected_characters"]:
        groups[char["word_index"]].append(char)
    occupied = []
    for char in report["characters"]:
        if char["word_index"] in groups:
            groups[char["word_index"]].append(char)
        occupied.append(char["selection_box"])
    inputs, proposals = [], []
    pixels = 0
    for number, group in groups.items():
        checkpoint()
        word = report["matches"][number]
        x, y, r, b = word["box"]
        pixels += (r-x)*(b-y)
        if pixels > 4194304 or len(inputs) >= 128:
            stats["limited"] = True
            break
        group.sort(key=lambda c: c["text_start"])
        windows = list(_windows(gray, word, group, occupied))
        if windows:
            proposals.extend((len(inputs), number, window) for window in windows)
            inputs.append(word["box"])
    if not proposals:
        return
    with tempfile.TemporaryDirectory(prefix="ocr-edges-") as folder:
        words = list(zip(*(_crop_recognitions(gray, inputs, model, Path(folder), 7, "eng", padding=10)
                           for model in models), strict=True))
    selected = [(n, k, w) for n, k, w in proposals if _passes(words[n], report["matches"][k]["text"])]
    windows = [w for _, _, w in selected]
    stats["edge_windows"] = len(windows)
    pairs = zip(*(_read_windows(gray, windows, model) for model in models), strict=True)
    verified = []
    for (n, k, window), pair in zip(selected, pairs, strict=True):
        if len(pair) != 2 or not all(pair):
            continue
        for i, box in enumerate(window["boxes"]):
            if i in window["anchors"]:
                continue
            char = groups[k][window["start"]+i]
            previous = dict(char)
            previous.pop("word_index")
            proof = dict(method="dual-model-word-edge", previous=previous, word=words[n],
                         context=dict(window, index=i), readings=pair)
            result = dict(char, box=box, selection_box=box.copy(), coordinate_source="image-ink-confirmed",
                          geometry_verification=proof)
            result.pop("reason")
            verified.append(result)
    added = set()
    for char in verified:
        if any(other is not char and (char["text_start"] == other["text_start"] or
               _overlap(char["box"], other["box"])) for other in verified):
            continue
        report["characters"].append(char)
        added.add(char["text_start"])
    report["characters"].sort(key=lambda c: c["text_start"])
    report["rejected_characters"] = [c for c in report["rejected_characters"] if c["text_start"] not in added]
    stats["edge_added"] = len(added)
    stats["added_characters"] += len(added)
