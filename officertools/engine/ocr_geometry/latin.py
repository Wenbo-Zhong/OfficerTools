"""Confirm Latin ink clusters and recover words from exact same-page evidence."""
import tempfile
import unicodedata
from pathlib import Path

from PIL import Image

from .confirmation import _confirm_components, _crop_recognition, _crop_recognitions
from .ink import _components, _ink
from .latin_words import latin_run as _latin_run, measured_partition, plain_word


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

    evidence = _crop_recognitions(gray, runs, detector, workspace, 10, languages)
    tokens = [comparable(row["detected"]) for row in evidence]
    independent = [bool(token) and token.isascii() and all(char.isprintable() and not char.isspace() for char in token)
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
                # A detached terminal mark can need the preceding three
                # letters (fox.) while every complete ink run remains intact.
                limit = 4 if not expected[end-1].isalnum() else 3
                if not anchors or end-start > limit:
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


def _overlaps(a, b):
    return max(a[0], b[0]) < min(a[2], b[2]) and max(a[1], b[1]) < min(a[3], b[3])


def _partial_updates(characters, chars, region, verification):
    """Require a verified glyph and keep unrelated primary measurements."""
    updates = []
    for index, (char, evidence) in enumerate(zip(chars, verification)):
        if evidence is None or (unicodedata.normalize("NFKC", char["text"]).casefold()
                                != unicodedata.normalize("NFKC", char["detected"]).casefold()):
            continue
        box = evidence["box"]
        bounds = [box[0]+region[0], box[1]+region[1], box[2]+region[0], box[3]+region[1]]
        if any(other["word_index"] != char["word_index"] and "geometry_rejection" not in other
               and _overlaps(bounds, other["box"]) for other in characters):
            continue
        updates.append((index, char, evidence, bounds))
    return updates if any("geometry_rejection" in char or char["box"] != bounds
                          for _, char, _, bounds in updates) else []


def refine_latin(image_path, report, characters, detector, measured=None, measured_lines=None):
    """Resolve overlapping Latin boxes only when independent ink crops agree.

    A single projection run is never subdivided. Ambiguous glyphs need an
    anchored crop of at most three glyphs (four for plain ASCII words), or an
    identical ink bitmap of a confirmed character elsewhere on the same page.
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
        pending, confirmed_ink, missing, partial = [], [], [], []

        def accept(chars, region, mask, verification):
            for char, evidence in zip(chars, verification):
                box = evidence["box"]
                confirmed_ink.append((char, mask.crop(box)))
                char.pop("geometry_rejection", None)
                char.setdefault("original_box", char["box"])
                char["box"] = [box[0]+region[0], box[1]+region[1], box[2]+region[0], box[3]+region[1]]
                char["coordinate_source"] = "image-ink-confirmed"
                char["geometry_verification"] = {key: value for key, value in evidence.items() if key != "box"}

        for number, chars in by_word.items():
            match = report["matches"][number]
            partition, indices = measured_partition(match, chars, measured)
            text = match["detected"]
            if len(partition) < 2 or not _latin_run(text):
                continue
            overlaps = [(left, right) for left, right in zip(partition, partition[1:])
                        if left["box"][2] > right["box"][0]
                        and max(left["box"][1], right["box"][1]) < min(left["box"][3], right["box"][3])]
            if not overlaps:
                continue
            for pair in overlaps:
                for char in pair:
                    char["geometry_rejection"] = "相邻字符框重叠且无法由独立笔画识别确认"
            region = match.get("original_box", match["box"])
            gray, mask = _ink(image.crop(region))
            runs = _components(mask)
            if len(runs) != len(partition):
                proof = _confirm_latin_clusters(gray, runs, text, detector, workspace, "+".join(languages))
                if proof is not None:
                    for evidence in proof:
                        start, end = evidence["text_start"], evidence["text_end"]
                        if end-start != 1:
                            for char in partition[start:end]:
                                char["geometry_rejection"] = "多个字符共享连续笔画，未生成独立字框"
                            continue
                        if start not in indices:
                            continue
                        char = partition[start]
                        if "geometry_rejection" in char or not char["detected"].isalnum():
                            accept([char], region, mask, [evidence])
                continue
            plain = plain_word(text)
            verification = _confirm_components(
                gray, runs, text, detector, workspace, "+".join(languages),
                context_length=4 if plain and text.isascii() else 3, modes=(7,), partial=True)
            selected = None if verification is None else [verification[index] for index in indices]
            if verification is None or any(row is None for row in verification):
                if len(partition) == len(chars):
                    pending.append((chars, region, mask, runs))
                # A detached quote or ligature can offset a coincidental run
                # count. Keep partial confirmation to plain words/numbers and
                # their terminal periods/commas, with one full run per glyph.
                if selected is not None and plain:
                    partial.append((chars, region, mask, selected))
                continue
            accept(chars, region, mask, selected)

        # A corrected transcript may contain a glyph omitted by the primary
        # character mapping. Recover it only from an exact complete-word ink
        # proof; the original transcript supplies identities, never widths.
        for number, match in enumerate(report["matches"]):
            text = match.get("text")
            if not text:
                continue  # Direct geometry callers may supply measured words only.
            chars = by_word.get(number, [])
            if text == match["detected"] and len(chars) == len(text):
                continue  # The same complete partition was checked above.
            positions = {char["text_start"] for char in chars if "geometry_rejection" not in char}
            missing_positions = any(index not in positions
                                    for index in range(match["text_start"], match["text_end"]))
            if not missing_positions or len(text) < 2 or not plain_word(text):
                continue
            match["geometry_rejection"] = "词内字符的位置未全部确认"
            region = match.get("original_box", match["box"])
            gray, mask = _ink(image.crop(region))
            runs = _components(mask)
            if len(runs) != len(text):
                continue
            proof = _confirm_components(
                gray, runs, text, detector, workspace, "+".join(languages),
                context_length=4 if text.isascii() else 3, modes=(7,), partial=True)
            if proof is None:
                continue
            if any(row is None for row in proof):
                # A measured b can be valid even when a raw "ii" overlaps it
                # and the transcript's ü cannot yet be confirmed. Keep only
                # existing, independently identified glyphs; add no missing
                # records and keep the whole word unpositioned.
                selected = [proof[char["text_start"]-match["text_start"]] for char in chars]
                partial.append((chars, region, mask, selected))
                continue
            bounds = [[row["box"][0]+region[0], row["box"][1]+region[1],
                       row["box"][2]+region[0], row["box"][3]+region[1]] for row in proof]
            if any(other["word_index"] != number and "geometry_rejection" not in other
                   and any(_overlaps(other["box"], box) for box in bounds) for other in characters):
                continue
            existing = {char["text_start"]: char for char in chars}
            recovered = []
            for offset, letter in enumerate(text):
                index = match["text_start"]+offset
                char = existing.get(index)
                if char is None:
                    char = dict(text=letter, text_start=index, text_end=index+1,
                                word_index=number, box=list(region), relation="image-confirmed")
                    characters.append(char)
                elif char["detected"] != letter:
                    char.setdefault("original_detected", char["detected"])
                char["detected"] = letter
                char.pop("reject_word_geometry", None)
                recovered.append(char)
            by_word[number] = recovered
            accept(recovered, region, mask, proof)
            match.pop("geometry_rejection", None)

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
            if (len(chars) < 2 or not _latin_run(text)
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

        # Retain every previous complete-word and same-image confirmation.
        # A newly confirmed subset may correct shifted raw hOCR boxes, while
        # the unconfirmed remainder still prevents whole-word positioning.
        for chars, region, mask, verification in partial:
            if not any("geometry_rejection" in char for char in chars):
                continue
            updates = _partial_updates(characters, chars, region, verification)
            selected = {index for index, _, _, _ in updates}
            for index, char in enumerate(chars):
                if index not in selected and any(
                        _overlaps(char["box"], bounds) for _, _, _, bounds in updates):
                    char["geometry_rejection"] = "原始字符框与已确认的其他字形重叠"
            for _, char, evidence, _ in updates:
                accept([char], region, mask, [evidence])
        # A confirmed partition can move one glyph beside an unchanged raw
        # box. Recheck the final rectangles so that the raw neighbour cannot
        # still cover the newly measured ink (including trailing punctuation).
        for number, chars in by_word.items():
            for left, right in zip(chars, chars[1:]):
                a, b = left["box"], right["box"]
                if (max(a[0], b[0]) < min(a[2], b[2]) and max(a[1], b[1]) < min(a[3], b[3])
                        and not any(char.get("geometry_rejection") for char in (left, right))
                        and not all(char.get("coordinate_source") == "image-ink-confirmed"
                                    for char in (left, right))):
                    for char in (left, right):
                        char.setdefault("geometry_rejection", "相邻字符框重叠且无法由独立笔画识别确认")
