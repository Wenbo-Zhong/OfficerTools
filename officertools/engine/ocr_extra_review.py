"""Optional second pass over rejected English glyphs. Never move accepted ink."""
from collections import defaultdict
import hashlib
from pathlib import Path
import re
import tempfile

from PIL import Image, ImageChops

from .common import checkpoint
from .ocr_geometry.confirmation import _confirmation_detector
from .ocr_geometry.crops import _crop_recognitions
from .ocr_geometry.ink import _ink


def _models(detector):
    """Use the bundled companion only when the two English models differ."""
    executable, options = detector
    if "-l" not in options or "--tessdata-dir" not in options:
        return
    english = list(options)
    index = english.index("-l")+1
    if "eng" not in english[index].split("+"):
        return
    english[index] = "eng"
    primary = executable, english
    companion = _confirmation_detector(primary)
    if not companion:
        return
    secondary, version = companion
    try:
        digests = []
        for _, args in (primary, secondary):
            path = Path(args[args.index("--tessdata-dir")+1])/"eng.traineddata"
            digests.append(hashlib.sha256(path.read_bytes()).hexdigest())
    except OSError:
        return
    if digests[0] != digests[1]:
        return (primary, secondary), version, digests


def _overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _islands(mask, token):
    """Extract whole 8-connected islands, including the dot on a lowercase i/j."""
    remaining = mask.copy()
    pixels = remaining.load()
    parts = []
    expected = len(token)+token.count("i")+token.count("j")
    for _ in range(expected):
        bounds = remaining.getbbox()
        if not bounds:
            return
        x = bounds[0]
        y = next(y for y in range(bounds[1], bounds[3]) if pixels[x, y])
        seed = remaining.copy()
        # The mask is padded with a verified clear ring. Grow diagonally as
        # well, so strokes touching only at a corner cannot become letters.
        stack = [(x, y)]
        pixels[x, y] = 0
        while stack:
            x, y = stack.pop()
            for j in range(y-1, y+2):
                for i in range(x-1, x+2):
                    if pixels[i, j]:
                        pixels[i, j] = 0
                        stack.append((i, j))
        part = ImageChops.difference(seed, remaining)
        parts.append((part.getbbox(), part.histogram()[255]))
    if remaining.getbbox():
        return
    letters = []
    for char in token:
        box, count = parts.pop(0)
        if char in "ij":
            other, size = parts.pop(0)
            top, bottom = sorted((box, other), key=lambda b: b[1])
            if top[3] >= bottom[1] or top[0] >= bottom[2] or bottom[0] >= top[2]:
                return
            box = (min(top[0], bottom[0]), top[1], max(top[2], bottom[2]), bottom[3])
            count += size
        if letters and (box[0] <= letters[-1][0][0] or box[2] <= letters[-1][0][2]):
            return
        # An overhanging neighbour may share columns, never pixels in the
        # proposed crop. Keep only the independent part of such a pair.
        letters.append((box, mask.crop(box).histogram()[255] == count))
    return letters


def _candidates(gray, word, chars, occupied):
    token = word["text"]
    if (token != word["detected"] or not re.fullmatch(r"[A-Za-z]{2,32}[.,]?", token)
            or word.get("confidence") is None or not 85 <= word["confidence"] <= 100
            or len(chars) != len(token)):
        return []
    for offset, (letter, char) in enumerate(zip(token, chars)):
        if (char["text_start"] != word["text_start"]+offset or char["text"] != letter
                or char["detected"] != letter or char.get("confidence") is None
                or not 95 <= char["confidence"] <= 100):
            return []
    x, y, right, bottom = word["box"]
    if not (0 < x < right < gray.width and 0 < y < bottom < gray.height
            and (right-x+2)*(bottom-y+2) <= 262144):
        return []
    _, mask = _ink(gray.crop((x-1, y-1, right+1, bottom+1)))
    if mask.getbbox() != (1, 1, right-x+1, bottom-y+1):
        return []
    parts = _islands(mask, token)
    if not parts:
        return []
    result = []
    for char, ((a, b, c, d), clean) in zip(chars, parts):
        if not clean or "reason" not in char or not char["text"].isalpha():
            continue
        rect = [x+a-1, y+b-1, x+c-1, y+d-1]
        if not _overlap(rect, char["box"]) or any(_overlap(rect, old) for old in occupied):
            continue
        result.append((char, rect))
    return result


def _passes(results, text):
    return len(results) == 2 and all(row["detected"] == text and 85 <= row["confidence"] <= 100
                                     for row in results)


def review_latin(image_path, report, detector, *, context_review=False, edge_review=False):
    """Confirm both the word and the isolated crop with two batch reads."""
    stats = report["extra_review"] = {"reviewed_words": 0, "reviewed_glyphs": 0, "added_characters": 0}
    rejected = report["rejected_characters"]
    if not rejected:
        return
    models = _models(detector)
    if not models:
        stats["reason"] = "缺少两套不同的英文定位与确认模型，保留初次结果"
        return
    pair, version, digests = models
    stats.update(confirmation_model=version, model_sha256=digests)
    words = report["matches"]
    groups = defaultdict(list)
    for char in rejected:
        groups[char["word_index"]].append(char)
    occupied = []
    for char in report["characters"]:
        if char["word_index"] in groups:
            groups[char["word_index"]].append(char)
        occupied.append(char["selection_box"])
    with Image.open(image_path) as image:
        gray = image.convert("L")
    candidates, word_boxes = [], []
    pixels = 0
    for number, chars in groups.items():
        checkpoint()
        word = words[number]
        x, y, r, b = word["box"]
        pixels += (r-x)*(b-y)
        if len(word_boxes) >= 128 or len(candidates) >= 256 or pixels > 4194304:
            stats["limited"] = True
            break
        items = _candidates(gray, word, sorted(chars, key=lambda c: c["text_start"]), occupied)
        if len(candidates)+len(items) > 256:
            stats["limited"] = True
            break
        if items:
            candidates.extend((len(word_boxes), char, rect) for char, rect in items)
            word_boxes.append(word["box"])
    if candidates:
        _review_isolated(gray, report, pair, candidates, word_boxes, context_review)
    if edge_review and not stats.get("limited"):
        from .ocr_edge_review import review_edges
        review_edges(gray, report, pair)


def _review_isolated(gray, report, pair, candidates, word_boxes, context_review):
    words, rejected, stats = report["matches"], report["rejected_characters"], report["extra_review"]
    with tempfile.TemporaryDirectory(prefix="ocr-review-") as folder:
        def read(boxes, mode):
            return list(zip(*(_crop_recognitions(gray, boxes, engine, Path(folder), mode, "eng", padding=10)
                              for engine in pair), strict=True))
        texts = read(word_boxes, 7)
        candidates = [(index, char, box) for index, char, box in candidates
                      if _passes(texts[index], words[char["word_index"]]["text"])]
        letters = read([box for _, _, box in candidates], 10)
    stats.update(reviewed_words=len(word_boxes), reviewed_glyphs=len(letters))
    verified = []
    for (index, char, box), proof in zip(candidates, letters, strict=True):
        if not _passes(proof, char["text"]):
            continue
        previous = dict(char)
        previous.pop("word_index")
        verified.append(dict(char, box=box, selection_box=box.copy(), coordinate_source="image-ink-confirmed",
                             geometry_verification={"method": "dual-model-8-connected-ink",
                                                    "word": texts[index], "glyph": proof, "previous": previous}))
    # Never pick a winner between conflicting proposals or change the earlier
    # glyph's selection advance. Insert the newly verified ink only.
    added = set()
    for char in verified:
        if any(other is not char and _overlap(char["box"], other["box"]) for other in verified):
            continue
        char.pop("reason")
        report["characters"].append(char)
        added.add(char["text_start"])
    report["characters"].sort(key=lambda c: c["text_start"])
    report["rejected_characters"] = [char for char in rejected if char["text_start"] not in added]
    stats["added_characters"] = len(added)
    if context_review:
        from .ocr_context_review import review_context
        review_context(gray, report, pair, candidates, texts, letters, verified)
