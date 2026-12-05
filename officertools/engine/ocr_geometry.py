"""Confirm glyph positions from image ink and independent crop recognition."""
import csv
import io
import hashlib
import json
import tempfile
import unicodedata
from pathlib import Path

from PIL import Image, ImageOps

from .common import checkpoint, run_cmd


def _confirmation_detector(detector):
    """Use the selected detector's bundled companion models, never system data."""
    executable, original_options = detector
    if "--tessdata-dir" not in original_options:
        return None
    options = list(original_options)
    data_index = options.index("--tessdata-dir")+1
    root = Path(options[data_index]).parent / "confirmation"
    manifest = root / "MODELS.json"
    if not manifest.is_file():
        return None
    try:
        metadata = json.loads(manifest.read_text("utf-8"))
        languages = options[options.index("-l")+1].split("+")
        models = metadata["models"]
        for language in languages:
            path = root / (language+".traineddata")
            item = models[language]
            if (path.stat().st_size != item["bytes"]
                    or hashlib.sha256(path.read_bytes()).hexdigest() != item["sha256"]):
                return None
        if not isinstance(metadata["version"], str) or not metadata["version"]:
            return None
    except (OSError, ValueError, KeyError, TypeError):
        return None
    options[data_index] = str(root)
    return (executable, options), metadata["version"]


def _alternate_partition(image, expected, companion, workspace):
    if companion is None:
        return None
    detector, version = companion
    result = _confirmed_partition(image, expected, detector, workspace)
    if result is not None:
        for record in result:
            record["confirmation_model"] = version
    return result


def cjk(char):
    point = ord(char)
    return (0x3400 <= point <= 0x9fff or 0xf900 <= point <= 0xfaff
            or 0x20000 <= point <= 0x323af)


def _ink(image):
    """Otsu mask with foreground polarity inferred from the crop boundary."""
    gray = image.convert("L")
    boundary = list(gray.crop((0, 0, gray.width, 1)).getdata())
    boundary += list(gray.crop((0, gray.height-1, gray.width, gray.height)).getdata())
    boundary.sort()
    if boundary and boundary[len(boundary)//2] < 128:
        gray = ImageOps.invert(gray)
    hist = gray.histogram()
    total = sum(hist)
    moment = sum(i*n for i, n in enumerate(hist))
    weight, first, best, cutoff = 0, 0, -1, 127
    for i, n in enumerate(hist):
        weight += n
        first += i*n
        if not weight or weight == total:
            continue
        score = (first/weight-(moment-first)/(total-weight))**2*weight*(total-weight)
        if score > best:
            best, cutoff = score, i
    return gray, gray.point(lambda value: 255 if value <= cutoff else 0)


def _components(mask):
    """Projection runs can be glyphs or glyph parts; never equal-width cells."""
    runs, start = [], None
    for x in range(mask.width+1):
        present = x < mask.width and mask.crop((x, 0, x+1, mask.height)).getbbox()
        if present and start is None:
            start = x
        elif not present and start is not None:
            bbox = mask.crop((start, 0, x, mask.height)).getbbox()
            runs.append((start, bbox[1], x, bbox[3]))
            start = None
    return runs


def refine_symbols(image_path, report, characters, line_boxes, detector):
    """Confirm complete ASCII symbol ink within its measured line."""
    languages = detector[1][detector[1].index("-l")+1].split("+")
    languages = [name for name in languages if not name.startswith(("chi_", "jpn", "kor"))]
    if not languages:
        return
    with Image.open(image_path) as image, tempfile.TemporaryDirectory(prefix="ocr-symbol-") as temporary:
        workspace = Path(temporary).resolve()
        cached = {}
        for char in characters:
            text = char["detected"]
            if (len(text) != 1 or not text.isascii() or text.isalnum() or text.isspace()
                    or char.get("geometry_rejection") or char.get("reject_word_geometry")):
                continue
            line = tuple(report["matches"][char["word_index"]]["line"])
            region = line_boxes.get(line)
            if region is None:
                continue
            if line not in cached:
                gray, mask = _ink(image.crop(region))
                cached[line] = gray, _components(mask)
            gray, runs = cached[line]
            candidates = []
            raw = char["box"]
            for box in runs:
                absolute = [box[0]+region[0], box[1]+region[1],
                            box[2]+region[0], box[3]+region[1]]
                if min(absolute[2], raw[2]) <= max(absolute[0], raw[0]):
                    continue
                proof = _crop_recognition(gray, box, detector, workspace, 10, "+".join(languages))
                if proof["confidence"] >= 80 and proof["detected"] == text:
                    candidates.append(dict(proof, box=absolute))
            if len(candidates) != 1 or candidates[0]["box"] == raw:
                continue
            proof = candidates[0]
            char["original_box"] = raw
            char["box"] = proof["box"]
            char["coordinate_source"] = "image-ink-confirmed"
            char["geometry_verification"] = {key: value for key, value in proof.items() if key != "box"}
            char["geometry_verification"]["method"] = "complete-independent-symbol-ink"


def refine_cjk_contrast(image_path, report, characters, line_boxes, detector):
    """Verify dark ink independently when a contextual CJK group joined edges.

    Both neighboring symbols must already have complete independently measured
    ink. Both selected models must then recognize every isolated dark group,
    without using the transcript as a recognition whitelist or splitting ink.
    """
    languages = [name for name in detector[1][detector[1].index("-l")+1].split("+")
                 if name.startswith(("chi_", "jpn", "kor"))]
    companion = _confirmation_detector(detector)
    if not languages or companion is None:
        return
    with Image.open(image_path) as image, tempfile.TemporaryDirectory(prefix="ocr-contrast-") as temporary:
        workspace = Path(temporary).resolve()
        index = 0
        while index < len(characters):
            first = index
            item = characters[index]
            index += 1
            if not cjk(item["detected"]):
                continue
            line = tuple(report["matches"][item["word_index"]]["line"])
            while (index < len(characters) and cjk(characters[index]["detected"])
                   and characters[index]["text_start"] == characters[index-1]["text_end"]
                   and tuple(report["matches"][characters[index]["word_index"]]["line"]) == line):
                index += 1
            selected = characters[first:index]
            if (not first or index == len(characters)
                    or not any("context" in char.get("geometry_verification", {}) for char in selected)):
                continue
            neighbors = characters[first-1], characters[index]
            if (neighbors[0]["text_end"] != selected[0]["text_start"]
                    or neighbors[1]["text_start"] != selected[-1]["text_end"]
                    or any(char.get("geometry_verification", {}).get("method")
                           != "complete-independent-symbol-ink"
                           or tuple(report["matches"][char["word_index"]]["line"]) != line
                           for char in neighbors)
                    or any(unicodedata.normalize("NFKC", char["text"])
                           != unicodedata.normalize("NFKC", char["detected"]) for char in selected)):
                continue
            bounds = line_boxes.get(line)
            if bounds is None:
                continue
            region = [neighbors[0]["box"][2], bounds[1], neighbors[1]["box"][0], bounds[3]]
            if not (0 <= region[0] < region[2] <= image.width
                    and 0 <= region[1] < region[3] <= image.height):
                continue
            gray, _ = _ink(image.crop(region))
            groups = _components(gray.point(lambda value: 255 if value <= 64 else 0))
            if len(groups) != len(selected):
                continue
            proof = []
            for char, box in zip(selected, groups):
                validations = [_crop_recognition(gray, box, tool, workspace, 10, "+".join(languages))
                               for tool in (detector, companion[0])]
                if any(not 80 <= value["confidence"] <= 100 or value["detected"] != char["detected"]
                       for value in validations):
                    break
                proof.append(dict(box=[box[0]+region[0], box[1]+region[1],
                                       box[2]+region[0], box[3]+region[1]],
                                  detected=char["detected"],
                                  confidence=min(value["confidence"] for value in validations),
                                  primary_confidence=validations[0]["confidence"],
                                  confirmation_confidence=validations[1]["confidence"],
                                  confirmation_model=companion[1]))
            if len(proof) != len(selected):
                continue
            for char, measured in zip(selected, proof):
                # Keep established edges when the independent proof differs
                # only in antialiasing at one pixel.
                if max(abs(a-b) for a, b in zip(char["box"], measured["box"])) <= 1:
                    continue
                char.setdefault("original_box", char["box"])
                char["box"] = measured["box"]
                char.pop("geometry_rejection", None)
                char.pop("reject_word_geometry", None)
                char["coordinate_source"] = "image-ink-confirmed"
                char["geometry_verification"] = {
                    key: value for key, value in measured.items() if key != "box"}
                char["geometry_verification"].update(
                    method="independent-dark-cjk-ink", threshold=64)


def refine_cjk_word_edges(image_path, report, characters, line_boxes, detector):
    """Recheck cropped word edges against complete groups from their full line.

    A measured word can clip a radical or include the next word's strokes.
    Both fixed models must identify one unique complete grouping intersecting
    the existing rectangle; already confirmed neighboring glyphs cannot move.
    """
    languages = [name for name in detector[1][detector[1].index("-l")+1].split("+")
                 if name.startswith(("chi_", "jpn", "kor"))]
    companion = _confirmation_detector(detector)
    if not languages or companion is None:
        return
    with Image.open(image_path) as image, tempfile.TemporaryDirectory(prefix="ocr-word-edge-") as temporary:
        workspace, cached, recognition = Path(temporary).resolve(), {}, {}
        for char in characters:
            if (not cjk(char["detected"])
                    or char.get("geometry_verification", {}).get("fragment_scope") != "measured-word"
                    or char.get("geometry_rejection") or char.get("reject_word_geometry")
                    or unicodedata.normalize("NFKC", char["text"])
                    != unicodedata.normalize("NFKC", char["detected"])):
                continue
            line = tuple(report["matches"][char["word_index"]]["line"])
            bounds = line_boxes.get(line)
            if bounds is None or not (0 <= bounds[0] < bounds[2] <= image.width
                                      and 0 <= bounds[1] < bounds[3] <= image.height):
                continue
            if line not in cached:
                gray, _ = _ink(image.crop(bounds))
                cached[line] = gray, _components(gray.point(lambda value: 255 if value <= 64 else 0))
            gray, groups = cached[line]
            candidates = []
            for first in range(len(groups)):
                for last in range(first+1, min(first+6, len(groups))+1):
                    selected = groups[first:last]
                    box = [selected[0][0], min(row[1] for row in selected),
                           selected[-1][2], max(row[3] for row in selected)]
                    absolute = [box[0]+bounds[0], box[1]+bounds[1],
                                box[2]+bounds[0], box[3]+bounds[1]]
                    if (box[2]-box[0] > gray.height*1.6
                            or min(absolute[2], char["box"][2]) <= max(absolute[0], char["box"][0])
                            or min(absolute[3], char["box"][3]) <= max(absolute[1], char["box"][1])):
                        continue
                    key = line, first, last
                    if key not in recognition:
                        recognition[key] = [_crop_recognition(
                            gray, box, tool, workspace, 10, "+".join(languages))
                            for tool in (detector, companion[0])]
                    proof = recognition[key]
                    if any(not 80 <= value["confidence"] <= 100
                           or value["detected"] != char["detected"] for value in proof):
                        continue
                    candidates.append(dict(box=absolute, detected=char["detected"],
                                           confidence=min(value["confidence"] for value in proof),
                                           primary_confidence=proof[0]["confidence"],
                                           confirmation_confidence=proof[1]["confidence"],
                                           confirmation_model=companion[1]))
            if len(candidates) != 1:
                continue
            measured = candidates[0]
            box = measured["box"]
            if (max(abs(a-b) for a, b in zip(char["box"], box)) <= 1
                    or any(other is not char
                           and tuple(report["matches"][other["word_index"]]["line"]) == line
                           and not other.get("geometry_rejection") and not other.get("reject_word_geometry")
                           and max(box[0], other["box"][0]) < min(box[2], other["box"][2])
                           and max(box[1], other["box"][1]) < min(box[3], other["box"][3])
                           for other in characters)):
                continue
            char.setdefault("original_box", char["box"])
            char["box"] = box
            char["coordinate_source"] = "image-ink-confirmed"
            char["geometry_verification"] = {key: value for key, value in measured.items() if key != "box"}
            char["geometry_verification"].update(method="complete-independent-line-ink-groups", threshold=64)


def recover_cjk_measured_gaps(image_path, report, characters, line_boxes, detector):
    """Recover rejected measured glyphs from unique complete line ink groups.

    The original detector must already have measured the same character in
    that line. Two established ordered glyphs identify the line, and both
    fixed models must independently recognize a single complete candidate.
    This does not infer boxes for missing detector text or move accepted ink.
    """
    languages = [name for name in detector[1][detector[1].index("-l")+1].split("+")
                 if name.startswith(("chi_", "jpn", "kor"))]
    companion = _confirmation_detector(detector)
    if not languages or companion is None:
        return
    accepted = [char for char in characters
                if not char.get("geometry_rejection") and not char.get("reject_word_geometry")]
    anchors = {}
    for char in accepted:
        if (char.get("coordinate_source") == "image-ink-confirmed"
                and unicodedata.normalize("NFKC", char["text"])
                == unicodedata.normalize("NFKC", char["detected"])):
            line = tuple(report["matches"][char["word_index"]]["line"])
            anchors.setdefault(line, []).append(char)
    with Image.open(image_path) as image, tempfile.TemporaryDirectory(prefix="ocr-measured-gap-") as temporary:
        workspace, cached, recognition = Path(temporary).resolve(), {}, {}
        for char in sorted(characters, key=lambda item: item["text_start"]):
            if (not char.get("geometry_rejection") or not char.get("reject_word_geometry")
                    or not cjk(char["detected"]) or char.get("relation") != "exact"
                    or unicodedata.normalize("NFKC", char["text"])
                    != unicodedata.normalize("NFKC", char["detected"])):
                continue
            line = tuple(report["matches"][char["word_index"]]["line"])
            established = sorted(anchors.get(line, []), key=lambda item: item["text_start"])
            bounds = line_boxes.get(line)
            if (len(established) < 2 or bounds is None
                    or any(left["box"][2] > right["box"][0]
                           for left, right in zip(established, established[1:]))
                    or not (0 <= bounds[0] < bounds[2] <= image.width
                            and 0 <= bounds[1] < bounds[3] <= image.height)):
                continue
            if line not in cached:
                gray, _ = _ink(image.crop(bounds))
                cached[line] = gray, _components(gray.point(lambda value: 255 if value <= 64 else 0))
            gray, groups = cached[line]
            candidates = []
            for first in range(len(groups)):
                for last in range(first+1, min(first+6, len(groups))+1):
                    selected = groups[first:last]
                    box = [selected[0][0], min(row[1] for row in selected),
                           selected[-1][2], max(row[3] for row in selected)]
                    absolute = [box[0]+bounds[0], box[1]+bounds[1],
                                box[2]+bounds[0], box[3]+bounds[1]]
                    if (box[2]-box[0] > gray.height*1.6
                            or min(absolute[2], char["box"][2]) <= max(absolute[0], char["box"][0])
                            or min(absolute[3], char["box"][3]) <= max(absolute[1], char["box"][1])):
                        continue
                    key = line, first, last
                    if key not in recognition:
                        recognition[key] = [_crop_recognition(
                            gray, box, tool, workspace, 10, "+".join(languages))
                            for tool in (detector, companion[0])]
                    proof = recognition[key]
                    if any(not 80 <= value["confidence"] <= 100
                           or value["detected"] != char["detected"] for value in proof):
                        continue
                    candidates.append(dict(box=absolute, detected=char["detected"],
                                           confidence=min(value["confidence"] for value in proof),
                                           primary_confidence=proof[0]["confidence"],
                                           confirmation_confidence=proof[1]["confidence"],
                                           confirmation_model=companion[1]))
            if len(candidates) != 1:
                continue
            measured = candidates[0]
            box = measured["box"]
            same_line = [old for old in accepted
                         if tuple(report["matches"][old["word_index"]]["line"]) == line]
            if (any(max(box[0], old["box"][0]) < min(box[2], old["box"][2])
                    and max(box[1], old["box"][1]) < min(box[3], old["box"][3]) for old in accepted)
                    or any(old["text_end"] <= char["text_start"] and old["box"][2] > box[0]
                           or old["text_start"] >= char["text_end"] and old["box"][0] < box[2]
                           for old in same_line)):
                continue
            char.setdefault("original_box", char["box"])
            char["box"] = box
            char.pop("geometry_rejection", None)
            char.pop("reject_word_geometry", None)
            char["coordinate_source"] = "image-ink-confirmed"
            char["geometry_verification"] = {key: value for key, value in measured.items() if key != "box"}
            char["geometry_verification"].update(
                method="complete-independent-measured-line-gap", threshold=64,
                anchors=[anchor["text_start"] for anchor in established])
            accepted.append(char)


def _unique_gap_partition(gray, groups, expected, detector, companion, workspace, languages):
    """Accept one complete partition, with each glyph read by both fixed models."""
    if not groups or len(groups) > 6*len(expected):
        return None
    latin = "+".join(name for name in detector[1][detector[1].index("-l")+1].split("+")
                     if not name.startswith(("chi_", "jpn", "kor")))
    paths, cached = {0: [[]]}, {}
    for char in expected:
        selected_languages = languages if cjk(char) else latin
        if not selected_languages:
            return None
        following = {}
        for first, candidates in paths.items():
            for last in range(first+1, min(first+6, len(groups))+1):
                selected = groups[first:last]
                box = [selected[0][0], min(row[1] for row in selected),
                       selected[-1][2], max(row[3] for row in selected)]
                if box[2]-box[0] > gray.height*1.6:
                    continue
                key = first, last, selected_languages
                if key not in cached:
                    cached[key] = [_crop_recognition(
                        gray, box, tool, workspace, 10, selected_languages)
                        for tool in (detector, companion[0])]
                validations = cached[key]
                if any(not 80 <= row["confidence"] <= 100 or row["detected"] != char
                       for row in validations):
                    continue
                proof = dict(
                    box=box, groups=[first, last],
                    confidence=min(row["confidence"] for row in validations),
                    primary_confidence=validations[0]["confidence"],
                    confirmation_confidence=validations[1]["confidence"],
                    primary_detected=validations[0]["detected"],
                    confirmation_detected=validations[1]["detected"],
                    confirmation_model=companion[1], mode=10,
                    method="unique-dual-model-complete-gap-partition")
                # Two paths suffice to establish ambiguity, and both remain
                # ambiguous after any common continuation.
                alternatives = following.setdefault(last, [])
                alternatives.extend(path+[proof] for path in candidates)
                del alternatives[2:]
        paths = following
    partitions = paths.get(len(groups), [])
    return partitions[0] if len(partitions) == 1 else None


def recover_cjk_anchored_gaps(image_path, report, characters, line_boxes, detector):
    """Confirm short gaps using complete ink and two established side glyphs.

    The gap has either one complete ink group per glyph, or just one glyph
    containing all its disconnected strokes. Both fixed models must recognize
    the entire bounded context. Otherwise every complete glyph must be read by
    both models, with exactly one partition consuming all the bounded ink.
    """
    languages = [name for name in detector[1][detector[1].index("-l")+1].split("+")
                 if name.startswith(("chi_", "jpn", "kor"))]
    companion = _confirmation_detector(detector)
    if not languages or companion is None:
        return

    def comparable(text):
        return "".join(unicodedata.normalize("NFKC", text).split())

    text = report["transcript"]
    accepted = [char for char in characters
                if not char.get("geometry_rejection") and not char.get("reject_word_geometry")]
    by_line = {}
    for char in accepted:
        line = tuple(report["matches"][char["word_index"]]["line"])
        by_line.setdefault(line, []).append(char)
    with Image.open(image_path) as image, tempfile.TemporaryDirectory(prefix="ocr-anchored-gap-") as temporary:
        workspace = Path(temporary).resolve()
        for line, entries in by_line.items():
            bounds = line_boxes.get(line)
            if bounds is None or not (0 <= bounds[0] < bounds[2] <= image.width
                                      and 0 <= bounds[1] < bounds[3] <= image.height):
                continue
            ordered = sorted(entries, key=lambda char: char["text_start"])
            for left, right in zip(ordered, ordered[1:]):
                if (any(not cjk(anchor["text"])
                        or anchor.get("coordinate_source") != "image-ink-confirmed"
                        or comparable(anchor["text"]) != comparable(anchor["detected"])
                        for anchor in (left, right))
                        or left["box"][2] >= right["box"][0]):
                    continue
                start, end = left["text_end"], right["text_start"]
                offsets = [index for index in range(start, end) if not text[index].isspace()]
                expected = "".join(text[index] for index in offsets)
                if (not 1 <= len(expected) <= 3 or "\n" in text[start:end]
                        or any(not cjk(char) and char not in "，。、；：！？“”‘’（）《》【】…—:,;.!?()[]"
                               for char in expected)):
                    continue
                region = [left["box"][2], bounds[1], right["box"][0], bounds[3]]
                if not 0 <= region[0] < region[2] <= image.width:
                    continue
                gray, _ = _ink(image.crop(region))
                raw_groups = _components(gray.point(lambda value: 255 if value <= 64 else 0))
                groups = raw_groups
                if len(expected) == 1 and 1 < len(groups) <= 6:
                    groups = [[groups[0][0], min(box[1] for box in groups),
                               groups[-1][2], max(box[3] for box in groups)]]
                context = [left["box"][0], bounds[1], right["box"][2], bounds[3]]
                if not 0 <= context[0] < context[2] <= image.width:
                    continue
                context_gray, _ = _ink(image.crop(context))
                expected_context = left["text"]+expected+right["text"]
                proof = None
                modes = (7, 13) if (len(groups) == len(expected)
                                   and all(box[2]-box[0] <= gray.height*1.6 for box in groups)) else ()
                for mode in modes:
                    validations = [_crop_recognition(
                        context_gray, [0, 0, context_gray.width, context_gray.height],
                        tool, workspace, mode, "+".join(languages)) for tool in (detector, companion[0])]
                    if all(80 <= row["confidence"] <= 100
                           and comparable(row["detected"]) == comparable(expected_context)
                           for row in validations):
                        proof = dict(context=expected_context, mode=mode,
                                     confidence=min(row["confidence"] for row in validations),
                                     primary_confidence=validations[0]["confidence"],
                                     confirmation_confidence=validations[1]["confidence"],
                                     confirmation_model=companion[1],
                                     primary_detected=validations[0]["detected"],
                                     confirmation_detected=validations[1]["detected"],
                                     anchors=[left["text_start"], right["text_start"]])
                        break
                if proof is None:
                    partition = _unique_gap_partition(
                        gray, raw_groups, expected, detector, companion, workspace, "+".join(languages))
                    if partition is None:
                        continue
                    groups = [item["box"] for item in partition]
                    proofs = [dict(
                        {key: value for key, value in item.items() if key != "box"},
                        anchors=[left["text_start"], right["text_start"]], threshold=64)
                        for item in partition]
                else:
                    proofs = [dict(proof, method="complete-two-sided-cjk-context", threshold=64)
                              for _ in groups]
                boxes = [[box[0]+region[0], box[1]+region[1], box[2]+region[0], box[3]+region[1]]
                         for box in groups]
                if any(max(box[0], old["box"][0]) < min(box[2], old["box"][2])
                       and max(box[1], old["box"][1]) < min(box[3], old["box"][3])
                       for box in boxes for old in accepted):
                    continue
                existing = {char["text_start"]: char for char in characters}
                for index, box, proof in zip(offsets, boxes, proofs):
                    char = existing.get(index)
                    if char is None:
                        number = next((number for number, match in enumerate(report["matches"])
                                       if match["text_start"] <= index < match["text_end"]), None)
                        if number is None:
                            number = len(report["matches"])
                            report["matches"].append(dict(
                                text=text[index], detected=text[index], text_start=index, text_end=index+1,
                                box=list(box), line=list(line), confidence=proof["confidence"],
                                relation="image-confirmed", positioned=True,
                                coordinate_source="image-ink-confirmed", anchors=proof["anchors"]))
                        char = dict(text=text[index], detected=text[index], text_start=index, text_end=index+1,
                                    word_index=number, relation="image-confirmed")
                        characters.append(char)
                    else:
                        char.setdefault("original_box", char["box"])
                        char.pop("geometry_rejection", None)
                        char.pop("reject_word_geometry", None)
                    char["box"] = box
                    char["coordinate_source"] = "image-ink-confirmed"
                    char["geometry_verification"] = dict(proof)
                    accepted.append(char)


def _crop_recognition(gray, box, detector, workspace, mode, languages=None, padding=None):
    executable, original_options = detector
    options = list(original_options)
    if languages:
        options[options.index("-l")+1] = languages
    options[options.index("--psm")+1] = str(mode)
    path, base = workspace/"glyph.png", workspace/"glyph"
    pad = max(8, round(gray.height*.3)) if padding is None else padding
    ImageOps.expand(gray.crop(box), pad, 255).save(path)
    checkpoint()
    run_cmd([executable, str(path), str(base)]+options+["--dpi", "300", "tsv"])
    rows = csv.DictReader(io.StringIO(base.with_suffix(".tsv").read_text("utf-8")), delimiter="\t")
    words = [row for row in rows if row.get("level") == "5" and row.get("text", "").strip()]
    return {"detected": "".join(row["text"].strip() for row in words),
            "confidence": min((float(row["conf"]) for row in words), default=-1)}


def _confirm_components(gray, runs, expected, detector, workspace, languages, context_length=3,
                        modes=(7, 13), padding_options=(None,)):
    """Confirm a one-component-per-character assignment without splitting ink."""
    if len(runs) != len(expected):
        return None

    def comparable(text):
        return unicodedata.normalize("NFKC", text).casefold()

    verification = [_crop_recognition(gray, box, detector, workspace, 10, languages) for box in runs]
    independent = [result["confidence"] >= 50 and comparable(result["detected"]) == comparable(char)
                   for result, char in zip(verification, expected)]
    confirmed, cache = list(independent), {}
    for index, valid in enumerate(independent):
        if valid:
            continue
        for count in range(2, context_length+1):
            for first in range(max(0, index-count+1), min(index+1, len(runs)-count+1)):
                last = first+count
                anchors = [n for n in range(first, last) if independent[n]]
                if not anchors:
                    continue
                boxes = runs[first:last]
                box = (boxes[0][0], min(b[1] for b in boxes), boxes[-1][2], max(b[3] for b in boxes))
                for mode in modes:
                    for padding in padding_options:
                        key = first, last, mode, padding
                        if key not in cache:
                            arguments = {} if padding is None else {"padding": padding}
                            cache[key] = _crop_recognition(
                                gray, box, detector, workspace, mode, languages, **arguments)
                        result = cache[key]
                        if result["confidence"] >= 80 and comparable(result["detected"]) == comparable(expected[first:last]):
                            verification[index] = dict(result, context=expected[first:last],
                                                       anchor="".join(expected[n] for n in anchors), mode=mode)
                            if padding is not None:
                                verification[index]["padding"] = padding
                            confirmed[index] = True
                            break
                    if confirmed[index]:
                        break
                if confirmed[index]:
                    break
            if confirmed[index]:
                break
    return [dict(result, box=box) for result, box in zip(verification, runs)] if all(confirmed) else None


def _confirmed_partition(image, expected, detector, workspace):
    executable, original_options = detector
    options = list(original_options)
    language_index = options.index("-l")+1
    languages = [name for name in options[language_index].split("+")
                 if name.startswith(("chi_", "jpn", "kor"))]
    if not languages:
        return None
    # English fallback frequently calls isolated 具 "A" or 混 "Et".
    # Use only the already selected CJK models, without a character whitelist.
    options[language_index] = "+".join(languages)
    options[options.index("--psm")+1] = "10"
    gray, mask = _ink(image)
    runs = _components(mask)
    if not runs or len(runs) < len(expected) or len(runs) > 6*len(expected):
        return None
    if len(runs) == len(expected):
        # One extra glyph supplies context for short CJK number phrases.
        # The fixed border retry changes only white padding, keeping every
        # observed ink group and the existing independent-anchor threshold.
        return _confirm_components(gray, runs, expected, detector, workspace, "+".join(languages),
                                   context_length=4, padding_options=(None, 16))
    cache = {}

    def recognize(first, last):
        checkpoint()
        key = first, last
        if key not in cache:
            boxes = runs[first:last]
            box = [boxes[0][0], min(b[1] for b in boxes),
                   boxes[-1][2], max(b[3] for b in boxes)]
            # A broad group is not a single CJK character. Thin individual
            # strokes remain eligible; recognition must confirm their identity.
            if box[2]-box[0] > image.height*1.6:
                cache[key] = None
                return None
            result = _crop_recognition(gray, box, (executable, options), workspace, 10)
            cache[key] = (dict(result, box=box)
                          if len(result["detected"]) == 1 and result["confidence"] >= 50 else None)
        return cache[key]

    # Require one complete, unambiguous ordered partition. Disconnected
    # radicals are merged only when the resulting crop is recognized as the
    # expected glyph. This also prevents a repeated glyph shifting by one slot.
    states, contexts = {0: [[]]}, {}
    for index, char in enumerate(expected):
        following = {}
        remaining = len(expected)-index-1
        for first, paths in states.items():
            for last in range(first+1, min(first+6, len(runs)-remaining)+1):
                candidate = recognize(first, last)
                for path in paths:
                    verified = candidate if candidate is not None and candidate["detected"] == char else None
                    # A detached mark or a CJK glyph can need the preceding
                    # confirmed glyph's context. Keep its own complete ink
                    # group and require an exact anchored recognition.
                    # Keep the full ordered-partition ambiguity check below.
                    if verified is None and path:
                        boxes = runs[first:last]
                        box = [boxes[0][0], min(b[1] for b in boxes), boxes[-1][2], max(b[3] for b in boxes)]
                        anchor = path[-1]["box"]
                        context_box = [anchor[0], min(anchor[1], box[1]), box[2], max(anchor[3], box[3])]
                        for mode in (7, 13):
                            key = tuple(context_box), mode
                            if key not in contexts:
                                contexts[key] = _crop_recognition(gray, context_box, (executable, options), workspace, mode)
                            evidence = contexts[key]
                            expected_context = expected[index-1:index+1]
                            if (evidence["confidence"] >= 80
                                    and unicodedata.normalize("NFKC", evidence["detected"])
                                    == unicodedata.normalize("NFKC", expected_context)):
                                verified = dict(evidence, box=box, context=expected_context,
                                                anchor=expected[index-1], mode=mode)
                                break
                    if verified is not None:
                        entries = following.setdefault(last, [])
                        entries.append(path+[verified])
                        del entries[2:]  # Two paths already establish ambiguity.
        states = following
        if not states:
            return None
    paths = states.get(len(runs), [])
    return paths[0] if len(paths) == 1 else None


def _bounded_region(image, region, selected, boundaries):
    """Clip a fragment away from other measured words at verified blank edges."""
    region = list(region)
    start = min(box[0] for box in selected)
    end = max(box[2] for box in selected)
    for box in boundaries:
        if box[2] <= start:
            region[0] = max(region[0], box[2])
        elif box[0] >= end:
            region[2] = min(region[2], box[0])
    if region[0] >= region[2] or region[1] >= region[3]:
        return region
    _, mask = _ink(image.crop(region))
    mask_left = region[0]
    selected = {tuple(box) for box in selected}
    first_end = min(box[2] for box in selected)
    last_start = max(box[0] for box in selected)
    for box in boundaries:
        if tuple(box) in selected:
            continue
        if last_start <= box[0] < end and region[0] < box[0] < region[2]:
            column = box[0]-mask_left-1
            if not mask.crop((column, 0, column+1, mask.height)).getbbox():
                region[2] = box[0]
        elif start < box[2] <= first_end and region[0] < box[2] < region[2]:
            column = box[2]-mask_left
            if not mask.crop((column, 0, column+1, mask.height)).getbbox():
                region[0] = box[2]
    return region


def refine_cjk(image_path, report, characters, line_boxes, detector, word_boundaries=None):
    """Mutate CJK records with confirmed ink boxes, or an explicit rejection."""
    def fragment(char):
        return cjk(char) or char in "，。、；：！？“”‘’（）《》【】…—:,;.!?()[]"

    companion = _confirmation_detector(detector)
    if companion:
        report["geometry_confirmation_model"] = companion[1]
    with Image.open(image_path) as image, tempfile.TemporaryDirectory(prefix="ocr-glyph-") as temporary:
        workspace = Path(temporary).resolve()
        index = 0
        while index < len(characters):
            first = index
            char = characters[index]
            if not fragment(char["detected"]):
                index += 1
                continue
            line = tuple(report["matches"][char["word_index"]]["line"])
            index += 1
            while (index < len(characters) and fragment(characters[index]["detected"])
                   and characters[index]["text_start"] == characters[index-1]["text_end"]
                   and tuple(report["matches"][characters[index]["word_index"]]["line"]) == line):
                index += 1
            run = characters[first:index]
            if not any(cjk(item["detected"]) for item in run):
                continue
            region = list(line_boxes.get(line, (0, 0, 0, 0)))
            if first and tuple(report["matches"][characters[first-1]["word_index"]]["line"]) == line:
                region[0] = max(region[0], characters[first-1]["box"][2])
            if index < len(characters) and tuple(report["matches"][characters[index]["word_index"]]["line"]) == line:
                region[2] = min(region[2], characters[index]["box"][0])
            # A transcript can omit a detected word. That word has no entry in
            # `characters`, but its ink must not enter the adjacent fragment's
            # independent recognition crop. Bound the crop by the original
            # measured word rectangles, without dividing or inventing boxes.
            matched_boxes = [report["matches"][item["word_index"]]["box"] for item in run]
            boundaries = (word_boundaries or {}).get(tuple(line_boxes.get(line, ())), [])
            region = _bounded_region(image, region, matched_boxes, boundaries)
            region = [max(0, region[0]), max(0, region[1]),
                      min(image.width, region[2]), min(image.height, region[3])]
            confirmed = None
            if region[0] < region[2] and region[1] < region[3]:
                confirmed = _confirmed_partition(image.crop(region), "".join(c["detected"] for c in run),
                                                 detector, workspace)
                if confirmed is None and word_boundaries:
                    # One unrecognizable glyph must not discard independently
                    # verifiable words elsewhere in a long fragment. Each
                    # fallback crop uses existing word boundaries and must
                    # still yield a unique, fully confirmed ink partition.
                    confirmed = [None] * len(run)
                    words = {}
                    for offset, item in enumerate(run):
                        words.setdefault(item["word_index"], []).append((offset, item))
                    groups = []
                    for number, entries in words.items():
                        word = report["matches"][number]["box"]
                        # Overlapping word boxes cannot be safely separated.
                        # Verify their complete cluster in one crop instead.
                        if groups and word[0] < max(box[2] for box in groups[-1][1]):
                            groups[-1][0].extend(entries)
                            groups[-1][1].append(word)
                        else:
                            groups.append((list(entries), [word]))
                    for entries, boxes in groups:
                        left, _, right, _ = _bounded_region(image, region, boxes, boundaries)
                        if left >= right:
                            continue
                        measured = _confirmed_partition(image.crop((left, region[1], right, region[3])),
                                                        "".join(item["detected"] for _, item in entries),
                                                        detector, workspace)
                        if measured is None:
                            measured = _alternate_partition(
                                image.crop((left, region[1], right, region[3])),
                                "".join(item["detected"] for _, item in entries), companion, workspace)
                        if measured is None:
                            continue
                        for (offset, item), measurement in zip(entries, measured):
                            x0, y0, x1, y1 = measurement["box"]
                            confirmed[offset] = dict(measurement, box=[x0+left-region[0], y0,
                                                                      x1+left-region[0], y1],
                                                     fragment_scope="measured-word")
                    if companion and any(item is None for item in confirmed):
                        # A short word crop can lack enough recognition context.
                        # Confirm the whole fragment, filling only gaps whose
                        # ink does not intersect any already accepted box.
                        alternate = _alternate_partition(
                            image.crop(region), "".join(c["detected"] for c in run), companion, workspace)
                        if alternate is not None:
                            retained = [item["box"] for item in confirmed if item is not None]
                            for offset, measurement in enumerate(alternate):
                                box = measurement["box"]
                                overlaps = any(max(box[0], old[0]) < min(box[2], old[2])
                                               and max(box[1], old[1]) < min(box[3], old[3]) for old in retained)
                                if confirmed[offset] is None and not overlaps:
                                    confirmed[offset] = measurement
                elif confirmed is None:
                    confirmed = _alternate_partition(image.crop(region), "".join(c["detected"] for c in run),
                                                     companion, workspace)
            for offset, item in enumerate(run):
                if confirmed is None or confirmed[offset] is None:
                    item["geometry_rejection"] = "无法用独立字符识别确认该中文片段的完整笔画位置"
                    item["reject_word_geometry"] = True
                    continue
                measurement = confirmed[offset]
                x0, y0, x1, y1 = measurement["box"]
                item["original_box"] = item["box"]
                item["box"] = [x0+region[0], y0+region[1], x1+region[0], y1+region[1]]
                item["coordinate_source"] = "image-ink-confirmed"
                item["geometry_verification"] = {key: value for key, value in measurement.items() if key != "box"}


def recover_cjk_line_gaps(image_path, report, characters, line_boxes, detector, measured_lines):
    """Recover one CJK line only after confirming its complete ink partition.

    Two already confirmed glyphs must identify the same sole measured line.
    This deliberately does not infer correspondence for multiple rows or
    mixed Latin text, and never changes an existing accepted rectangle.
    """
    text = report["transcript"]
    if len(text.strip().splitlines()) != 1 or len(line_boxes) != 1:
        return
    offsets = [index for index, char in enumerate(text) if not char.isspace()]
    expected = "".join(text[index] for index in offsets)
    if not expected or any(not cjk(char) and char not in "，。、；：！？“”‘’（）《》【】…—:,;.!?()[]"
                           for char in expected):
        return
    accepted = {char["text_start"]: char for char in characters
                if "geometry_rejection" not in char and not char.get("reject_word_geometry")}
    if all(index in accepted for index in offsets):
        return
    line, region = next(iter(line_boxes.items()))
    if (not measured_lines or any(tuple(bounds) != tuple(region) for bounds in measured_lines.values())
            or any(tuple(match["line"]) != tuple(line) for match in report["matches"])):
        return
    anchors = [char for char in accepted.values() if cjk(char["text"])
               and char.get("coordinate_source") == "image-ink-confirmed"
               and unicodedata.normalize("NFKC", char["text"]) == unicodedata.normalize("NFKC", char["detected"])]
    if len(anchors) < 2:
        return
    with Image.open(image_path) as image, tempfile.TemporaryDirectory(prefix="ocr-cjk-line-") as temporary:
        if not (0 <= region[0] < region[2] <= image.width and 0 <= region[1] < region[3] <= image.height):
            return
        workspace = Path(temporary).resolve()
        proof = _confirmed_partition(image.crop(region), expected, detector, workspace)
        if proof is None:
            proof = _alternate_partition(image.crop(region), expected, _confirmation_detector(detector), workspace)
        if proof is None or len(proof) != len(offsets):
            return
        absolute = [dict(row, box=[row["box"][0]+region[0], row["box"][1]+region[1],
                                  row["box"][2]+region[0], row["box"][3]+region[1]]) for row in proof]
        if any(absolute[offsets.index(char["text_start"])]["box"] != char["box"] for char in anchors):
            return
        missing = [(index, row) for index, row in zip(offsets, absolute) if index not in accepted]
        if any(max(row["box"][0], old["box"][0]) < min(row["box"][2], old["box"][2])
               and max(row["box"][1], old["box"][1]) < min(row["box"][3], old["box"][3])
               for _, row in missing for old in accepted.values()):
            return
        existing = {char["text_start"]: char for char in characters}
        for index, row in missing:
            char = existing.get(index)
            if char is None:
                word_index = next((number for number, match in enumerate(report["matches"])
                                   if match["text_start"] <= index < match["text_end"]), None)
                if word_index is None:
                    word_index = len(report["matches"])
                    report["matches"].append(
                        dict(text=text[index], detected=text[index], text_start=index, text_end=index+1,
                             box=list(row["box"]), line=list(line), confidence=row["confidence"],
                             relation="image-confirmed", positioned=True, coordinate_source="image-ink-confirmed",
                             anchors=[anchor["text_start"] for anchor in anchors]))
                char = dict(text=text[index], detected=text[index], text_start=index, text_end=index+1,
                            word_index=word_index, relation="image-confirmed")
                characters.append(char)
            else:
                char["original_box"] = char["box"]
                char.pop("geometry_rejection", None)
                char.pop("reject_word_geometry", None)
            char["box"] = list(row["box"])
            char["coordinate_source"] = "image-ink-confirmed"
            char["geometry_verification"] = {key: value for key, value in row.items() if key != "box"}
            char["geometry_verification"]["method"] = "complete-anchored-cjk-line"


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
