"""Conservative English column crops, with the original page kept for review."""
import csv
from collections import Counter
import difflib
import io
from pathlib import Path
import re
import unicodedata

from PIL import Image, ImageOps

from .common import Cancelled


def _union(a, b):
    return [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]


def _overlap(a, b, axis):
    return min(a[axis+2], b[axis+2]) - max(a[axis], b[axis])


def _blocks(tsv, width, height):
    # Tesseract emits literal double quotes, not CSV-escaped fields.
    blocks = {}
    count = letters = 0
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        if row.get("level") != "5" or not (row.get("text") or "").strip():
            continue
        try:
            key = tuple(int(row[k]) for k in ("block_num", "par_num", "line_num"))
            x, y, w, h = (int(row[k]) for k in ("left", "top", "width", "height"))
            score = float(row["conf"])
        except (KeyError, ValueError, TypeError) as exc:
            raise ValueError("实测词框数据不完整") from exc
        if (row.get("page_num") != "1" or min(key) <= 0 or not 0 <= score <= 100
                or not (0 <= x < x+w <= width and 0 <= y < y+h <= height)):
            raise ValueError("实测词框或置信度超出有效范围")
        count += 1
        letters += len(row["text"])
        if count > 4096 or letters > 24000 or len(row["text"]) > 256:
            raise ValueError("页面词数或词长超过分栏上限")
        box = [x, y, x+w, y+h]
        block = blocks.setdefault(key[0], {"box": box, "rows": {}})
        block["box"] = _union(block["box"], box)
        block["rows"].setdefault(key, []).append((box, row["text"], score))
    if len(blocks) > 24:
        raise ValueError("版面碎块过多")
    return list(blocks.values())


def measured_columns(tsv, width, height):
    """Return disjoint crops in reading order, with original TSV line IDs."""
    blocks = _blocks(tsv, width, height)
    body, notes = [], []
    for block in blocks:
        rows = block["rows"]
        for row in rows.values():
            boxes = sorted(word[0] for word in row)
            height_px = max(b[3] for b in boxes) - min(b[1] for b in boxes)
            if any(b[0]-a[2] > 8*height_px for a, b in zip(boxes, boxes[1:])):
                raise ValueError("实测行内有可能跨栏的过长空白")
        if len(rows) >= 3 and sum(map(len, rows.values())) >= 6:
            body.append(block)
        else:
            notes.append(block)
    if not 2 <= len(body) <= 6:
        raise ValueError("未检测到 2 至 6 个明确的英文正文栏")
    body.sort(key=lambda b: b["box"][0])
    for column in body:
        column["role"] = "column"
    headers, footers = [], []
    for note in notes:
        a = note["box"]
        across = [b for b in body if _overlap(a, b["box"], 0) > 0]
        touching = [b for b in across if _overlap(a, b["box"], 1) > 0]
        if len(touching) == 1:
            # A dropped initial can make the opening line a separate block
            # whose bounds extend down into the next few lines.
            column = touching[0]
            b = column["box"]
            if not (len(across) == 1 and a[1] < b[1] and a[3] <= b[3]
                    and _overlap(a, b, 0) >= .8*max(a[2]-a[0], b[2]-b[0])):
                raise ValueError("短文本块与正文位置冲突")
            column["box"] = _union(a, b)
            column["rows"].update(note["rows"])
        elif a[3] <= min(b["box"][1] for b in across or body):
            note["role"] = "header"
            headers.append(note)
        elif a[1] >= max(b["box"][3] for b in across or body):
            note["role"] = "footer"
            footers.append(note)
        else:
            raise ValueError("跨栏文本的阅读顺序不确定")
    for first, second in zip(body, body[1:]):
        if first["box"][2] >= second["box"][0]:
            raise ValueError("正文栏之间缺少分隔或存在图文环绕")
    boxes = [b["box"] for b in body]
    if min(b[3] for b in boxes)-max(b[1] for b in boxes) < .5*min(b[3]-b[1] for b in boxes):
        raise ValueError("正文栏缺少共同的纵向范围")

    def order(b):
        return b["box"][1], b["box"][0]

    regions = sorted(headers, key=order) + body + sorted(footers, key=order)
    if len(regions) > 12:
        raise ValueError("分区过多")
    for region in regions:
        a = region["box"]
        crop = [max(0, a[0]-12), max(0, a[1]-12), min(width, a[2]+12), min(height, a[3]+12)]
        for other in regions:
            if other is region:
                continue
            b = other["box"]
            if _overlap(a, b, 0) > 0 and _overlap(a, b, 1) > 0:
                raise ValueError("文本区互相重叠")
            for axis in (0, 1):
                if _overlap(a, b, 1-axis) <= -24:
                    continue
                if a[axis+2] <= b[axis]:
                    crop[axis+2] = min(crop[axis+2], (a[axis+2]+b[axis])//2)
                if b[axis+2] <= a[axis]:
                    crop[axis] = max(crop[axis], (a[axis]+b[axis+2]+1)//2)
        region["crop"] = crop
        rows = region.pop("rows")
        keys = sorted(rows, key=lambda key: (min(word[0][1] for word in rows[key]), key))
        region["lines"] = [list(key) for key in keys]
        region["words"] = [{"text": word, "confidence": conf, "line_end": i == len(rows[key])-1}
                           for key in keys for i, (_, word, conf) in enumerate(rows[key])]
    return regions


def _tokens(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"(?<=[a-z])[-‐]\s*\n\s*(?=[a-z])", "", text)
    return re.findall(r"(?<![a-z0-9])[a-z]{2,}(?![a-z0-9])", text)


def _numbers(text):
    # Never use punctuation or digits as word anchors. Preserve numeric
    # separators and signs independently, including versions and amounts.
    return re.findall(r"[+\-−$£€]?\d+(?:[.,:/\-]\d+)*%?", text)


def _verify(region):
    """Validate transcription completeness, never infer boxes from token similarity."""
    text = region["transcript"]
    words = region.pop("words")
    source = "".join(w["text"]+("\n" if w["line_end"] else " ") for w in words)
    high = "".join((w["text"] if w["confidence"] >= 80 else " ")+
                   ("\n" if w["line_end"] else " ") for w in words)
    anchors = _tokens(high)
    detected, observed = _tokens(source), _tokens(text)
    if not text or not observed or len(anchors) < 2:
        return "分区没有正文或可靠英文词不足"
    if _numbers(source) != _numbers(text):
        return "分区数字与实测文字不符"
    if (len(text) > len(source)*1.4+8 or len(text) < len(source)*.65
            or len(observed) > len(detected)*1.25+1):
        return "分区转写长度与实测文字不符"
    matches = difflib.SequenceMatcher(None, anchors, observed, autojunk=False).get_matching_blocks()
    matched = sum(m.size for m in matches)
    region["anchor_count"] = len(anchors)
    region["matched_anchors"] = matched
    if matched < max(2, .85*len(anchors)):
        return "分区高置信英文词的顺序或覆盖不足"
    end = 0
    for match in matches:
        if match.a-end >= 4:
            return "分区连续漏掉多处高置信英文词"
        end = match.a+match.size
    # Include lower-confidence words as a second, independent check on
    # invented output. An insertion must not pass merely by preserving anchors.
    sequence = difflib.SequenceMatcher(None, detected, observed, autojunk=False)
    if sequence.ratio() < .8:
        return "分区转写与实测英文词序差异过大"
    for kind, a, b, i, j in sequence.get_opcodes():
        # A short omitted or invented phrase on a long page can have
        # negligible effect on the overall match rate.
        if kind == "delete" and b-a >= 2:
            return "分区连续漏掉实测英文词"
        if kind == "insert" and j-i >= 2:
            return "分区可能新增未经证实的英文内容"
        if kind == "replace" and max(b-a, j-i) >= 4:
            return "分区连续多个英文词与实测结果不符"
    return None


def transcribe_columns(job, recognizer, image_path, base, tsv, page_text):
    """Only publish a complete set of regions, keeping the whole-page alternative."""
    from .ocr import language

    report = {"mode": "columns", "reading_order": "page", "page_transcript": page_text,
              "transcript": page_text, "regions": None}

    def original(reason):
        report["reason"] = reason
        return page_text, report

    if language(job) != "eng":
        return original("分栏只适用于从左向右的英文正文")
    job.checkpoint()
    with Image.open(image_path) as source:
        try:
            regions = measured_columns(tsv, *source.size)
        except csv.Error:
            return original("实测词框表无法读取")
        except ValueError as exc:
            return original(str(exc))
        image = source.convert("RGB")
    parts, reasons = [], []
    offset = 0
    path = Path(base).with_name(Path(base).name+"-column.png")
    for index, region in enumerate(regions):
        job.checkpoint(job.progress_value, f"英文分区识别 {index+1} / {len(regions)}，保留整页转写")
        ImageOps.expand(image.crop(region["crop"]), 8, "white").save(path)
        try:
            text = recognizer.transcribe(path, "eng").strip()
        except Cancelled:
            raise
        except (OSError, RuntimeError):
            job.checkpoint()
            # Never publish a truncated set of columns or expose server details.
            return original(f"第 {index+1} 区复读失败")
        job.checkpoint()
        region.update(transcript=text, text_start=offset, text_end=offset+len(text))
        offset += len(text)+2
        parts.append(text)
        reason = _verify(region)
        if reason:
            reasons.append(f"第 {index+1} 区{reason}")
    combined = "\n\n".join(parts)
    report["column_transcript"] = combined
    if not reasons and (Counter(_tokens(page_text)) - Counter(_tokens(combined))
                        or Counter(_numbers(page_text)) - Counter(_numbers(combined))):
        reasons.append("整页转写有分区未保留的英文词或数字")
    if reasons:
        report["candidate_regions"] = regions
        return original("，".join(reasons))
    report.update(reading_order="columns-left-to-right", regions=regions, transcript=combined)
    return combined, report
