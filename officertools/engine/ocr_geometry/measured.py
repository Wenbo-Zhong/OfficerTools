"""Recover rejected measured glyphs and punctuation from confirmed line ink."""
import tempfile
import unicodedata
from pathlib import Path

from PIL import Image

from .confirmation import _confirmation_detector, _crop_recognition
from .ink import _components, _ink, cjk


def recover_measured_line_gaps(image_path, report, characters, line_boxes, detector):
    """Recover rejected measured glyphs from unique complete line ink groups.

    The original detector must already have measured the same character in
    that line. Two established ordered glyphs identify the line, and both
    fixed models must independently recognize a single complete candidate.
    This does not infer boxes for missing detector text or move accepted ink.
    """
    languages = detector[1][detector[1].index("-l")+1].split("+")
    cjk_languages = "+".join(name for name in languages if name.startswith(("chi_", "jpn", "kor")))
    symbol_languages = "+".join(name for name in languages if not name.startswith(("chi_", "jpn", "kor")))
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
            normalized = unicodedata.normalize("NFKC", char["detected"])
            is_cjk = cjk(char["detected"])
            is_symbol = (len(normalized) == 1 and normalized.isascii()
                         and not normalized.isalnum() and not normalized.isspace())
            selected_languages = cjk_languages if is_cjk else symbol_languages
            if (not char.get("geometry_rejection") or not char.get("reject_word_geometry")
                    or not (is_cjk or is_symbol) or not selected_languages
                    or char.get("relation") not in ("exact", "corrected")
                    or unicodedata.normalize("NFKC", char["text"])
                    != normalized):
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
                    # Raw-line mode can retain a complete glyph rejected by
                    # single-character segmentation. The source crop and ink
                    # groups stay unchanged, and both models must agree in
                    # the same mode. Check all groupings across both modes.
                    for mode in ((10, 13) if is_cjk else (10, 7, 13)):
                        key = line, first, last, mode, selected_languages
                        if key not in recognition:
                            recognition[key] = [_crop_recognition(
                                gray, box, tool, workspace, mode, selected_languages)
                                for tool in (detector, companion[0])]
                        proof = recognition[key]
                        if any(not 80 <= value["confidence"] <= 100
                               or unicodedata.normalize("NFKC", value["detected"]) != normalized
                               for value in proof):
                            continue
                        candidates.append(dict(box=absolute, detected=char["detected"],
                                               confidence=min(value["confidence"] for value in proof),
                                               primary_confidence=proof[0]["confidence"],
                                               confirmation_confidence=proof[1]["confidence"],
                                               primary_detected=proof[0]["detected"],
                                               confirmation_detected=proof[1]["detected"],
                                               confirmation_model=companion[1], mode=mode))
                        break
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
