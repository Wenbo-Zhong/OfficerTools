"""Recover short CJK gaps from complete ink and two independently placed anchors."""
import tempfile
import unicodedata
from pathlib import Path

from PIL import Image

from .confirmation import _confirmation_detector, _crop_recognition, _gap_confirmation_candidates
from .ink import _components, _ink, cjk


def _unique_gap_partition(gray, groups, expected, detector, companion, workspace, languages, *, exact=False):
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
                if any(not 80 <= row["confidence"] <= 100
                       or (row["detected"] != char if exact else
                           unicodedata.normalize("NFKC", row["detected"])
                           != unicodedata.normalize("NFKC", char))
                       for row in validations):
                    continue
                proof = dict(
                    box=box, groups=[first, last],
                    confidence=min(row["confidence"] for row in validations),
                    primary_confidence=validations[0]["confidence"],
                    confirmation_confidence=validations[1]["confidence"],
                    primary_detected=validations[0]["detected"],
                    confirmation_detected=validations[1]["detected"],
                    recognition_languages=selected_languages,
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
    candidates = None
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
            ordered = sorted((char for char in entries if cjk(char["text"])),
                             key=lambda char: char["text_start"])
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
                established = {char["text_start"]: char for char in accepted}
                if (not 1 <= len(expected) <= 3 or "\n" in text[start:end]
                        or all(index in established for index in offsets)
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
                context_gray, context_mask = _ink(image.crop(context))
                ink_bounds = context_mask.getbbox()
                context_mask.close()
                expected_context = left["text"]+expected+right["text"]
                proof = None
                modes = (7, 13) if (len(groups) == len(expected)
                                   and all(box[2]-box[0] <= gray.height*1.6 for box in groups)) else ()
                variants = [(context_gray, None)]
                # Keep antialiased edge pixels for recognition, while measured
                # boxes continue to use the original complete groups at 64.
                # This fixed white-edge threshold is not a character whitelist.
                if modes:
                    if ink_bounds is not None:
                        cropped = context_gray.crop(ink_bounds)
                        variants.append((cropped.point(lambda value: 0 if value <= 224 else 255), 224))
                        cropped.close()
                try:
                    for recognized_image, threshold in variants:
                        for mode in modes:
                            validations = [_crop_recognition(
                                recognized_image, [0, 0, recognized_image.width, recognized_image.height],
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
                                if threshold is not None:
                                    proof["recognition_threshold"] = threshold
                                break
                        if proof is not None:
                            break
                finally:
                    for variant, _ in variants:
                        if variant is not context_gray:
                            variant.close()
                if proof is None:
                    partition = _unique_gap_partition(
                        gray, raw_groups, expected, detector, companion, workspace, "+".join(languages))
                    if partition is None and all(cjk(char) for char in expected):
                        if candidates is None:
                            candidates = _gap_confirmation_candidates(detector)
                        alternatives = []
                        for alternate, verification, version in candidates:
                            language = alternate[1][alternate[1].index("-l")+1]
                            recovered = _unique_gap_partition(
                                gray, raw_groups, expected, alternate, verification, workspace,
                                language, exact=True)
                            if recovered is not None:
                                for item in recovered:
                                    item["primary_model"] = version
                                alternatives.append(recovered)
                        # All successful pairs must agree on the complete ink
                        # partition, as well as on the exact Unicode text.
                        if alternatives and all([item["box"] for item in rows]
                                                == [item["box"] for item in alternatives[0]]
                                                for rows in alternatives[1:]):
                            partition = alternatives[0]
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
                if any(index in established and (
                        established[index].get("coordinate_source") != "image-ink-confirmed"
                        or comparable(established[index]["detected"]) != comparable(text[index])
                        or max(abs(a-b) for a, b in zip(box, established[index]["box"])) > 1)
                       for index, box in zip(offsets, boxes)):
                    continue
                if any(old["text_start"] != index
                       and max(box[0], old["box"][0]) < min(box[2], old["box"][2])
                       and max(box[1], old["box"][1]) < min(box[3], old["box"][3])
                       for index, box in zip(offsets, boxes) for old in accepted):
                    continue
                existing = {char["text_start"]: char for char in characters}
                for index, box, proof in zip(offsets, boxes, proofs):
                    if index in established:
                        continue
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
