"""Confirm Latin ink clusters and recover words from exact same-page evidence."""
import tempfile
import unicodedata
from pathlib import Path

from PIL import Image

from .confirmation import _confirm_components, _crop_recognition
from .ink import _components, _ink


def _unplaced_latin_words(report, characters, measured, measured_lines):
    """Use two ordered, same-line word anchors to bound one unmatched word."""
    if not measured or not measured_lines:
        return []
    positions = {char["text_start"] for char in characters if "geometry_rejection" not in char}
    occupied = {tuple(match.get("original_box", match["box"])) for match in report["matches"]}
    matches = sorted(report["matches"], key=lambda match: match["text_start"])
    candidates = []
    for left, right in zip(matches, matches[1:]):
        left_box, right_box = left.get("original_box", left["box"]), right.get("original_box", right["box"])
        line = measured_lines.get(tuple(left_box))
        if (left["line"] != right["line"] or line is None
                or measured_lines.get(tuple(right_box)) != line
                or left_box[2] >= right_box[0]
                or any(index not in positions for anchor in (left, right)
                       for index in range(anchor["text_start"], anchor["text_end"])
                       if not report["transcript"][index].isspace())):
            continue
        gap = report["transcript"][left["text_end"]:right["text_start"]]
        text = gap.strip()
        if (not text or not text.isascii() or not text.isalnum()
                or not gap[0].isspace() or not gap[-1].isspace()):
            continue
        start = left["text_end"] + len(gap)-len(gap.lstrip())
        if any(index in positions for index in range(start, start+len(text))):
            continue
        boxes = [box for box in measured if box not in occupied and measured_lines.get(box) == line
                 and left_box[2] <= box[0] < box[2] <= right_box[0]]
        if len(boxes) != 1:
            continue
        box = boxes[0]
        # The measured layout supplies only the region and anchors here.
        # Its misread characters do not prove identities; exact confirmed
        # image ink will be required for every character below.
        candidates.append({"box": list(box), "detected": "".join(c["detected"] for c in measured[box]),
                           "text": text, "text_start": start, "text_end": start+len(text),
                           "line": list(left["line"]), "relation": "image-confirmed",
                           "anchors": [left["text_start"], right["text_start"]]})
    return candidates


def _confirm_latin_clusters(gray, runs, expected, detector, workspace, languages):
    """Locate separated glyphs around a ligature without splitting its ink."""
    if not runs or not len(runs) < len(expected) <= 3*len(runs):
        return None

    def comparable(text):
        return unicodedata.normalize("NFKC", text).casefold()

    evidence = [_crop_recognition(gray, box, detector, workspace, 10, languages) for box in runs]
    tokens = [comparable(row["detected"]) for row in evidence]
    independent = [bool(token) and token.isascii() and token.isalnum()
                   and len(token) <= 3 and row["confidence"] >= (50 if len(token) == 1 else 80)
                   for token, row in zip(tokens, evidence)]
    # Every run consumes complete glyphs. Keep two paths to detect ambiguous
    # allocations; recognition, rather than relative widths, fixes the offsets.
    states = {0: [[]]}
    for index, (token, valid) in enumerate(zip(tokens, independent)):
        following = {}
        for start, paths in states.items():
            for length in ([len(token)] if valid else range(1, 4)):
                end = start+length
                remaining = len(runs)-index-1
                if (end > len(expected) or not remaining <= len(expected)-end <= 3*remaining
                        or valid and comparable(expected[start:end]) != token):
                    continue
                entries = following.setdefault(end, [])
                entries.extend(path+[(start, end)] for path in paths)
                del entries[2:]
        states = following
        if not states:
            return None
    paths = states.get(len(expected), [])
    if len(paths) != 1:
        return None
    allocation = paths[0]
    confirmed, cache = list(independent), {}
    for index, valid in enumerate(independent):
        if valid:
            continue
        for count in (2, 3):
            for first in range(max(0, index-count+1), min(index+1, len(runs)-count+1)):
                last = first+count
                anchors = [number for number in range(first, last) if independent[number]]
                start, end = allocation[first][0], allocation[last-1][1]
                if not anchors or end-start > 3:
                    continue
                boxes = runs[first:last]
                box = [boxes[0][0], min(item[1] for item in boxes),
                       boxes[-1][2], max(item[3] for item in boxes)]
                for mode in (7, 13):
                    key = first, last, mode
                    if key not in cache:
                        cache[key] = _crop_recognition(gray, box, detector, workspace, mode, languages)
                    result = cache[key]
                    if result["confidence"] >= 80 and comparable(result["detected"]) == comparable(expected[start:end]):
                        evidence[index] = dict(result, context=expected[start:end],
                                               anchor="".join(expected[allocation[n][0]:allocation[n][1]]
                                                              for n in anchors), mode=mode)
                        confirmed[index] = True
                        break
                if confirmed[index]:
                    break
            if confirmed[index]:
                break
    if not all(confirmed):
        return None
    return [dict(row, box=box, text_start=start, text_end=end,
                 method="confirmed-unsplit-ink-cluster")
            for row, box, (start, end) in zip(evidence, runs, allocation)]


def refine_latin(image_path, report, characters, detector, measured=None, measured_lines=None):
    """Resolve overlapping Latin boxes only when independent ink crops agree.

    A single projection run is never subdivided. Ambiguous glyphs need an
    anchored crop of at most three glyphs, or an identical ink bitmap of a
    confirmed instance of that character elsewhere on the same page.
    """
    languages = detector[1][detector[1].index("-l")+1].split("+")
    languages = [name for name in languages if not name.startswith(("chi_", "jpn", "kor"))]
    if not languages:
        return
    by_word = {}
    for char in characters:
        by_word.setdefault(char["word_index"], []).append(char)
    with Image.open(image_path) as image, tempfile.TemporaryDirectory(prefix="ocr-latin-") as temporary:
        workspace = Path(temporary).resolve()
        pending, confirmed_ink, missing = [], [], []

        def accept(chars, region, mask, verification):
            for char, evidence in zip(chars, verification):
                box = evidence["box"]
                confirmed_ink.append((char, mask.crop(box)))
                char.pop("geometry_rejection", None)
                char["original_box"] = char["box"]
                char["box"] = [box[0]+region[0], box[1]+region[1], box[2]+region[0], box[3]+region[1]]
                char["coordinate_source"] = "image-ink-confirmed"
                char["geometry_verification"] = {key: value for key, value in evidence.items() if key != "box"}

        for number, chars in by_word.items():
            text = "".join(char["detected"] for char in chars)
            match = report["matches"][number]
            if (len(chars) < 2 or not text.isascii() or not text.isalnum()
                    or text != match["detected"]):
                continue
            overlaps = [(left, right) for left, right in zip(chars, chars[1:])
                        if left["box"][2] > right["box"][0]
                        and max(left["box"][1], right["box"][1]) < min(left["box"][3], right["box"][3])]
            if not overlaps:
                continue
            for pair in overlaps:
                for char in pair:
                    char["geometry_rejection"] = "相邻字符框重叠且无法由独立笔画识别确认"
            region = match["box"]
            gray, mask = _ink(image.crop(region))
            runs = _components(mask)
            if len(runs) != len(chars):
                proof = _confirm_latin_clusters(gray, runs, text, detector, workspace, "+".join(languages))
                if proof is not None:
                    for evidence in proof:
                        start, end = evidence["text_start"], evidence["text_end"]
                        if end-start != 1:
                            for char in chars[start:end]:
                                char["geometry_rejection"] = "多个字符共享连续笔画，未生成独立字框"
                            continue
                        char = chars[start]
                        if "geometry_rejection" in char:
                            accept([char], region, mask, [evidence])
                continue
            verification = _confirm_components(gray, runs, text, detector, workspace, "+".join(languages),
                                               modes=(7,))
            if verification is None:
                pending.append((chars, region, mask, runs))
                continue
            accept(chars, region, mask, verification)

        for match in _unplaced_latin_words(report, characters, measured, measured_lines):
            region = match["box"]
            _, mask = _ink(image.crop(region))
            runs = _components(mask)
            if len(runs) != len(match["text"]):
                continue
            chars = [dict(text=char, detected=char, text_start=match["text_start"]+offset,
                          text_end=match["text_start"]+offset+1, box=list(region), relation="image-confirmed")
                     for offset, char in enumerate(match["text"])]
            pending.append((chars, region, mask, runs))
            missing.append((chars, match))

        # Thin capital I is often read as | even in an isolated crop. Reuse
        # only already-confirmed image evidence, with exact size and pixels.
        # No scaling, similarity threshold, or synthetic font is involved.
        references = {}
        for char, ink in confirmed_ink:
            references.setdefault((char["detected"], ink.size, ink.tobytes()), char)
        needed = set()
        for chars, _, mask, runs in pending:
            for char, box in zip(chars, runs):
                ink = mask.crop(box)
                key = char["detected"], ink.size, ink.tobytes()
                if not any(candidate in references for candidate in (
                        key, (char["text"], ink.size, ink.tobytes()))):
                    needed.add(key)
        # A correctly separated primary word is not refined above, but its
        # image can still contain the missing reference I. Confirm that whole
        # ink partition independently, without changing its existing records.
        for number, chars in by_word.items():
            if not needed:
                break
            text = "".join(char["detected"] for char in chars)
            match = report["matches"][number]
            if (len(chars) < 2 or not text.isascii() or not text.isalnum()
                    or text != match["detected"] or any("geometry_rejection" in char for char in chars)):
                continue
            region = match["box"]
            gray, mask = _ink(image.crop(region))
            runs = _components(mask)
            if len(runs) != len(chars):
                continue
            keys = []
            for char, box in zip(chars, runs):
                ink = mask.crop(box)
                keys.append((char["detected"], ink.size, ink.tobytes()))
            if not needed.intersection(keys):
                continue
            proof = _confirm_components(gray, runs, text, detector, workspace, "+".join(languages), modes=(7,))
            if proof is None:
                continue
            for char, key, evidence in zip(chars, keys, proof):
                box = evidence["box"]
                reference = dict(char, box=[box[0]+region[0], box[1]+region[1],
                                           box[2]+region[0], box[3]+region[1]],
                                 geometry_verification={k: v for k, v in evidence.items() if k != "box"})
                references.setdefault(key, reference)
                needed.discard(key)
        for chars, region, mask, runs in pending:
            verified = []
            for char, box in zip(chars, runs):
                ink = mask.crop(box)
                reference = next((references[key] for key in (
                    (char["detected"], ink.size, ink.tobytes()),
                    (char["text"], ink.size, ink.tobytes())) if key in references), None)
                if reference is None:
                    break
                verified.append({"box": box, "detected": reference["detected"],
                                 "confidence": reference["geometry_verification"]["confidence"],
                                 "reference_text_start": reference["text_start"],
                                 "reference_box": list(reference["box"]), "method": "identical-confirmed-ink"})
            if len(verified) == len(chars):
                candidate = next((match for selected, match in missing if selected is chars), None)
                if candidate is not None:
                    number = len(report["matches"])
                    report["matches"].append(dict(candidate, confidence=min(
                        evidence["confidence"] for evidence in verified), positioned=True,
                        coordinate_source="image-ink-confirmed"))
                    for char in chars:
                        char["word_index"] = number
                    characters.extend(chars)
                accept(chars, region, mask, verified)
