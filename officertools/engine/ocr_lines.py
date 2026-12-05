"""Optional Qwen transcription of measured rows, retaining the page reference."""
import csv
import difflib
import io
from pathlib import Path

from PIL import Image, ImageOps


def measured_rows(tsv, width, height):
    """Keep detector reading order and include every detected word rectangle."""
    rows = {}
    for record in csv.DictReader(io.StringIO(tsv), delimiter="\t"):
        if record.get("level") not in ("4", "5"):
            continue
        if record["level"] == "5" and not record.get("text", "").strip():
            continue
        try:
            key = tuple(int(record[name]) for name in ("block_num", "par_num", "line_num"))
            x, y, w, h = (int(record[name]) for name in ("left", "top", "width", "height"))
            page = int(record["page_num"])
        except (KeyError, TypeError, ValueError) as exc:
            raise RuntimeError("实测文本行数据不完整，请改用 Qwen 整页识别。") from exc
        if page != 1 or not all(n > 0 for n in key) or not (
                0 <= x < x+w <= width and 0 <= y < y+h <= height):
            raise RuntimeError("实测文本行超出图片或缺少有效编号，请改用 Qwen 整页识别。")
        row = rows.setdefault(key, {"line": list(key), "box": [x, y, x+w, y+h], "words": 0,
                                    "word_boxes": []})
        row["box"] = [min(row["box"][0], x), min(row["box"][1], y),
                      max(row["box"][2], x+w), max(row["box"][3], y+h)]
        row["words"] += record["level"] == "5"
        if record["level"] == "5":
            row["word_boxes"].append([x, y, x+w, y+h])
    result = [row for row in rows.values() if row["words"]]
    if not result:
        raise RuntimeError("没有检测到可裁取的文本行，请检查定位语言和页面分割方式，或改用 Qwen 整页识别。")
    for index, row in enumerate(result):
        a = row["box"]
        words = sorted(row["word_boxes"])
        if any(right[0]-left[2] > 8*(a[3]-a[1]) for left, right in zip(words, words[1:])):
            raise RuntimeError("实测文本行内有过长空白间隔，可能混入多栏正文；请改用 Qwen 整页识别，或分别裁取各栏。")
        for other in result[index+1:]:
            b = other["box"]
            if max(a[0], b[0]) < min(a[2], b[2]) and max(a[1], b[1]) < min(a[3], b[3]):
                raise RuntimeError("实测文本行互相重叠，无法独立裁取；请调整页面分割方式，或改用 Qwen 整页识别。")
        # Add margin without including another measured row. The ink bounds
        # remain separate from this crop and never become glyph coordinates.
        # Preserve horizontal context on single-column pages. Tight line ends
        # encourage the model to complete cropped prose with invented words.
        crop = [0, max(0, a[1]-4), width, min(height, a[3]+4)]
        for other in result:
            if other is row:
                continue
            b = other["box"]
            if b[2] <= a[0] and b[1] < crop[3] and crop[1] < b[3]:
                crop[0] = max(crop[0], (b[2]+a[0]+1)//2)
            if b[0] >= a[2] and b[1] < crop[3] and crop[1] < b[3]:
                crop[2] = min(crop[2], (a[2]+b[0])//2)
            if b[3] <= a[1] and b[0] < crop[2] and crop[0] < b[2]:
                crop[1] = max(crop[1], (b[3]+a[1]+1)//2)
            if b[1] >= a[3] and b[0] < crop[2] and crop[0] < b[2]:
                crop[3] = min(crop[3], (a[3]+b[1])//2)
        row["crop"] = crop
    return result


def transcribe_rows(job, recognizer, image_path, base, tsv, page_text):
    """Retain both transcriptions; never hide text found only on the full page."""
    with Image.open(image_path) as source:
        image = source.convert("RGB")
    rows = measured_rows(tsv, *image.size)
    parts, offset = [], 0
    path = Path(base).with_name(Path(base).name+"-line.png")
    from .ocr import language
    for index, row in enumerate(rows):
        job.checkpoint(job.progress_value,
                       "逐行识别 {} / {}；保留整页参考文本".format(index+1, len(rows)))
        ImageOps.expand(image.crop(row["crop"]), 8, "white").save(path)
        text = recognizer.transcribe(path, language(job)).strip()
        job.checkpoint()
        if not text:
            raise RuntimeError("第 {} 个实测文本行没有识别正文，未保存不完整的逐行结果；请改用整页识别或检查裁图。".format(index+1))
        row.update(transcript=text, text_start=offset, text_end=offset+len(text))
        parts.append(text)
        offset += len(text)+1
    text = "\n".join(parts)
    compact = lambda value: "".join(value.split())
    reference, result = compact(page_text), compact(text)
    differences = [{"kind": kind, "page_text": reference[a:b], "line_text": result[c:d]}
                   for kind, a, b, c, d in difflib.SequenceMatcher(
                       None, reference, result, autojunk=False).get_opcodes() if kind != "equal"]
    return text, {"mode": "lines", "reading_order": "tesseract-tsv",
                  "page_transcript": page_text, "transcript": text, "lines": rows,
                  "page_line_differences": differences,
                  "notice": "逐行结果可能遗漏检测不到的正文；整页参考文本完整保留，请对照原图和两份转写校对。"}
