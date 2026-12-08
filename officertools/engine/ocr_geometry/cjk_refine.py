"""Confirm measured CJK fragments and recover a sole anchored CJK line."""
import tempfile
import unicodedata
from pathlib import Path

from PIL import Image

from .confirmation import _alternate_partition, _confirmation_detector, _confirmed_partition
from .ink import _bounded_region, cjk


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
