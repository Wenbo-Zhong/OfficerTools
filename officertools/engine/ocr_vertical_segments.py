"""Distinguish vertical paragraphs by aligned ink and verified, empty gutters."""
from statistics import median

from .common import checkpoint


def _aligned(boxes):
    # All fragments need the same horizontal core. Pairwise coincidences
    # alone could turn a staircase of overlapping columns into one track.
    widest = max(b[2]-b[0] for b in boxes)
    common = min(b[2] for b in boxes)-max(b[0] for b in boxes)
    return (widest >= 8 and 5*common >= 4*widest and
            all(2*(b[3]-b[1]) >= 3*widest for b in boxes))


def _clear(gray, boxes, upper, lower):
    left, right = min(b[0] for b in boxes), max(b[2] for b in boxes)
    if gray is None or 2*(lower-upper) < 3*(right-left):
        return False
    return gray.crop((left, upper, right, lower)).getextrema()[0] >= 245


def _conflict(gaps):
    # A shared horizontal band could indicate two blocks intended to be read
    # across the page first. Never infer a column transition in that case.
    bottom, previous = -1, None
    for top, end, track in sorted(gaps):
        if top < bottom and track != previous:
            return True
        if end > bottom:
            bottom, previous = end, track
    return False


def order_columns(items, rtl, gray):
    tracks = []
    right = -1
    for item in sorted(items, key=lambda item: item["box"][0]):
        box = item["box"]
        if box[0] >= right:
            tracks.append([])
        tracks[-1].append(item)
        right = max(right, box[2])
    if rtl:
        tracks.reverse()
    result, gaps = [], []
    for number, track in enumerate(tracks, 1):
        if len(track) > 1:
            checkpoint()
            track.sort(key=lambda item: item["box"][1])
            boxes = [item["box"] for item in track]
            if (not _aligned(boxes) or
                    any(not _clear(gray, boxes, a[3], b[1]) for a, b in zip(boxes, boxes[1:]))):
                raise ValueError("检测到交叠、错位或间隔不清的竖列，请分别裁取后再识别。")
            gaps.extend((a[3], b[1], number) for a, b in zip(boxes, boxes[1:]))
            for index, item in enumerate(track, 1):
                item.update(track=number, segment=index, segments=len(track))
        result.extend(track)
    if _conflict(gaps):
        raise ValueError("多列在同一位置分段，无法确定跨栏顺序，请分别裁取后再识别。")
    return result


def _bounds(boxes):
    return [min(b[0] for b in boxes), boxes[0][1], max(b[2] for b in boxes), boxes[-1][3]]


def _parts(gray, entry, boxes):
    # PSM 5 often returns a single envelope even across hundreds of white
    # pixels. Partition only an already verified, character-for-character run.
    if (len(boxes) < 4 or len(entry["text"]) != len(boxes) or
            any(not "\u3400" <= c <= "\u9fff" for c in entry["text"])):
        return []
    gaps = [b[1]-a[3] for a, b in zip(boxes, boxes[1:])]
    cutoff = max(1.5*(entry["box"][2]-entry["box"][0]), 2.5*median(gaps))
    cuts = [i for i, gap in enumerate(gaps, 1) if gap >= cutoff]
    if not cuts:
        return []
    ends = [0, *cuts, len(boxes)]
    if any(b-a < 2 for a, b in zip(ends, ends[1:])):
        return []
    groups = [boxes[a:b] for a, b in zip(ends, ends[1:])]
    bounds = [_bounds(group) for group in groups]
    if not _aligned(bounds) or not all(
            _clear(gray, [entry["box"]], a[3], b[1]) for a, b in zip(bounds, bounds[1:])):
        return []
    return groups


def paragraphs(gray, reviewed):
    """Return ordered paragraphs and preserve original detector records for audit."""
    tracks = {}
    gaps, divided = [], {}
    for i, (entry, boxes) in enumerate(reviewed):
        checkpoint()
        if "track" in entry:
            if not boxes:
                raise ValueError("同列分段的字框未全部确认，请分别裁取后再识别。")
            track = entry["track"]
            if track in tracks:
                gaps.append((tracks[track], entry["box"][1], track))
            tracks[track] = entry["box"][3]
            continue
        parts = _parts(gray, entry, boxes)
        if parts:
            divided[i] = parts
            gaps.extend((a[-1][3], b[0][1], -i-1) for a, b in zip(parts, parts[1:]))
    if not divided:
        return reviewed, {"segmentation": "separate-detector-lines"} if tracks else {}
    if _conflict(gaps):
        if tracks:
            raise ValueError("多列在同一位置分段，无法确定跨栏顺序，请分别裁取后再识别。")
        # No separate detector lines to order. Retain the original, already
        # confirmed columns and make no new claim about a section break.
        return reviewed, {"segmentation": "shared-gap-kept-original-columns"}

    results, sources = [], []
    for i, (entry, boxes) in enumerate(reviewed):
        if i not in divided:
            results.append((entry, boxes))
            continue
        sources.append(entry)
        start = 0
        for number, group in enumerate(divided[i], 1):
            end = start+len(group)
            paragraph = dict(line=entry["line"], box=_bounds(group), text=entry["text"][start:end],
                             source_column=len(sources), segment=number, segments=len(divided[i]))
            results.append((paragraph, group))
            start = end
    return results, {"source_columns": sources, "segmentation": "confirmed-ink-gaps"}
