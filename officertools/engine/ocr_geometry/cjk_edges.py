"""Recheck complete CJK ink against full-line and contrast evidence."""
import tempfile
import unicodedata
from pathlib import Path

from PIL import Image

from .confirmation import _confirmation_detector, _crop_recognition
from .ink import _components, _ink, cjk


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
