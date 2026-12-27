"""Upright Chinese columns with measured glyphs in source image coordinates."""
import csv
import io
import tempfile
from html import escape
from pathlib import Path

from PIL import Image, ImageOps

from . import common
from .common import Job, run_cmd
from .pdf.analysis import otsu


def detectors(job):
    from .ocr import MissingLanguage, engine, language
    if job.opt("reading-order") not in ("vertical-rtl", "vertical-ltr"):
        raise ValueError("阅读顺序应为 auto、vertical-rtl 或 vertical-ltr。")
    lang = language(job)
    if lang in ("chi_sim+eng", "eng+chi_sim"):
        lang = "chi_sim"
    if lang not in ("chi_sim", "chi_tra"):
        raise ValueError("中文竖排请选择简体中文 chi_sim 或繁体中文 chi_tra。")
    detector = engine(Job(job.tool, {"lang": lang, "psm": "7"}, job.outdir))
    exe, args = detector
    data = (Path(args[args.index("--tessdata-dir")+1]) if "--tessdata-dir" in args
            else common.application_root() / "vendor/tesseract/tessdata")
    # Keep the specialized models out of the ordinary detector's automatic
    # sublanguage search. A system install can also keep both in tessdata.
    name = lang + "_vert"
    for root in (data.parent / "vertical", data):
        if (root / (name + ".traineddata")).is_file():
            return (exe, ["--tessdata-dir", str(root), "-l", name, "--oem", "1", "--psm", "5"]), detector
    if "--tessdata-dir" not in args and name in run_cmd([exe, "--list-langs"]).splitlines():
        return (exe, ["-l", name, "--oem", "1", "--psm", "5"]), detector
    raise MissingLanguage(f"缺少中文竖排模型 {name}。请使用含竖排模型的版本或选择普通阅读顺序。")


def columns(tsv, size, rtl):
    """Use PSM 5 line envelopes. Its word/character boxes can span other glyphs."""
    lines, words = {}, {}
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        if row["level"] not in ("4", "5"):
            continue
        key = tuple(int(row[name]) for name in ("block_num", "par_num", "line_num"))
        if row["page_num"] != "1" or min(key) < 1:
            raise ValueError("竖排检测结果的页码或列编号异常。")
        if row["level"] == "5":
            if row["text"].strip():
                words.setdefault(key, []).append(row["text"].strip())
            continue
        x, y, w, h = (int(row[name]) for name in ("left", "top", "width", "height"))
        if key in lines or not (0 <= x < x+w <= size[0] and 0 <= y < y+h <= size[1]):
            raise ValueError("竖排列框重复或超出图像，请检查页面方向。")
        lines[key] = [x, y, x+w, y+h]
    if not words or words.keys() - lines.keys():
        raise ValueError("未检测到完整的中文竖列，请检查朝向、语言或改用普通识别。")
    ordered = sorted(words, key=lambda k: (-lines[k][2] if rtl else lines[k][0], lines[k][1]))
    result = []
    for key in ordered:
        box = lines[key]
        if result:
            prev = result[-1]["box"]
            if min(box[2], prev[2]) > max(box[0], prev[0]):
                raise ValueError("检测到交叠的竖列或多段版面，请分别裁取后再识别。")
        result.append({"line": list(key), "box": box, "raw_words": words[key],
                       "text": "".join(words[key])})
    return result


def ink_boxes(gray, box, count):
    """Require isolated ink runs. Never divide a box by transcript length."""
    x, y, right, bottom = box
    w = right - x
    if count < 2 or w < 8 or bottom-y < w or count*(w+12) > 30000:
        return []
    crop = gray.crop(box)
    threshold = otsu(crop)
    ink = crop.point(lambda value: 255 if value <= threshold else 0)
    runs = []
    for index, present in enumerate(ink.getprojection()[1]):
        if not present:
            continue
        if not runs or index-runs[-1][1] >= max(2, round(w*.18)):
            runs.append([index, index+1])
        else:
            runs[-1][1] = index+1
    if len(runs) != count:
        return []
    boxes = []
    for top, end in runs:
        left, _, last, _ = ink.crop((0, top, w, end)).getbbox()
        if not (.45*w <= end-top <= 1.35*w and last-left >= .35*w):
            return []
        boxes.append([x+left, y+top, x+last, y+end])
    return boxes


def _read(detector, path, single=False):
    exe, args = detector
    opts = list(args)
    if single:
        opts[opts.index("--psm")+1] = "10"
    # Use a fresh output file. Model warnings on stderr are not transcription.
    with tempfile.TemporaryDirectory(prefix="review-", dir=path.parent) as directory:
        stem = Path(directory)/"line"
        run_cmd([exe, str(path), str(stem), *opts, "-c", "tessedit_create_tsv=1"])
        with stem.with_suffix(".tsv").open(encoding="utf-8") as stream:
            words = [row for row in csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
                     if row["level"] == "5" and row["text"].strip()]
    text = "".join(row["text"].strip() for row in words)
    score = float(words[0]["conf"]) if len(words) == 1 else -1
    return text, score


def _resolve(gray, column, boxes, detector, companion, path):
    """A conflicting CJK glyph needs two full readings and two independent crops."""
    original, proposal = column["text"], column["review_text"]
    if not companion or len(proposal) != len(original):
        return False
    changes = [i for i, (a, b) in enumerate(zip(original, proposal)) if a != b]
    if not 0 < len(changes) <= min(4, len(boxes)//3):
        return False
    if any(not ("\u3400" <= c <= "\u9fff") for c in original+proposal):
        return False
    second, version = companion
    column["confirmation_model"] = version
    column["confirmation_text"] = _read(second, path)[0]
    if column["confirmation_text"] != proposal:
        return False
    checks = column["crop_checks"] = []
    for n in changes:
        ImageOps.expand(gray.crop(boxes[n]), 16, 255).save(path, dpi=(300, 300))
        pair = [_read(model, path, single=True) for model in (detector, second)]
        checks.append({"index": n, "box": boxes[n], "readings": pair})
        if not all(value == proposal[n] and 90 <= score <= 100 for value, score in pair):
            return False
    column["original_text"] = original
    column["text"] = proposal
    return True


def _review(gray, column, detector, companion, base):
    text = column["text"]
    boxes = ink_boxes(gray, column["box"], len(text))
    if not boxes:
        column["reason"] = "ambiguous-ink"
        return []
    # Keep both readings even when the models disagree.
    w = column["box"][2] - column["box"][0]
    height = max(w, max(b[3]-b[1] for b in boxes))
    if (w+12)*len(boxes)*height > 20_000_000:
        column["reason"] = "oversized-column"
        return []
    row = Image.new("L", (28+(w+12)*len(boxes), height+44), 255)
    for i, (_, y0, _, y1) in enumerate(boxes):
        glyph = gray.crop((column["box"][0], y0, column["box"][2], y1))
        row.paste(glyph, (14+i*(w+12), 22+(height-glyph.height)//2))
    path = base.with_name(base.name+"-row.png")
    row.save(path, dpi=(300, 300))
    column["review_text"] = _read(detector, path)[0]
    if text != column["review_text"] and not _resolve(gray, column, boxes, detector, companion, path):
        column["reason"] = "readings-differ"
        return []
    return boxes


def _write_layout(base, output, report):
    if output == "tsv":
        with base.with_suffix(".tsv").open("w", encoding="utf-8", newline="") as stream:
            rows = csv.writer(stream, delimiter="\t", lineterminator="\n")
            rows.writerow("level page_num block_num par_num line_num word_num left top width height conf text".split())
            for c in report["characters"]:
                a, b, x, y = c["box"]
                rows.writerow([5, 1, 1, 1, c["column"], c["number"], a, b, x-a, y-b, -1, c["text"]])
    elif output == "hocr":
        page = ['<!doctype html><html><head><meta charset="utf-8"></head><body>',
                '<div class="ocr_page" title="bbox 0 0 {} {}">'.format(report["width"], report["height"])]
        for i, column in enumerate(report["columns"], 1):
            if not column["confirmed"]:
                continue
            bounds = " ".join(map(str, column["box"]))
            page.append(f'<span class="ocr_line" id="line_{i}" title="bbox {bounds}">')
            for c in report["characters"]:
                if c["column"] == i:
                    bounds = " ".join(map(str, c["box"]))
                    page.append(f'<span class="ocrx_word" title="bbox {bounds}">'
                                f'<span class="ocrx_cinfo" title="x_bboxes {bounds}">{escape(c["text"])}</span></span>')
            page.append("</span>")
        base.with_suffix(".hocr").write_text("".join(page)+"</div></body></html>", "utf-8")


def _vertical_codes(doc, page, font, characters):
    # Predefined vertical CMaps may substitute vertical punctuation forms
    # or drop supplementary ideographs. Map the invisible text explicitly.
    codes = {symbol: n for n, symbol in enumerate(dict.fromkeys(c["text"] for c in characters), 1)}
    if len(codes) > 65535:
        raise ValueError("单页包含的不同字符过多，无法保存竖排文字层。")
    ref = page.insert_font(fontname=font, wmode=1)
    doc.xref_set_key(ref, "Encoding", "/Identity-V")
    lines = ["/CIDInit /ProcSet findresource begin", "12 dict begin", "begincmap",
             "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
             "/CMapName /OTVertical def", "/CMapType 2 def", "1 begincodespacerange",
             "<0000> <FFFF>", "endcodespacerange"]
    mappings = [f"<{code:04X}> <{text.encode('utf-16-be').hex()}>" for text, code in codes.items()]
    for start in range(0, len(mappings), 100):
        group = mappings[start:start+100]
        lines.extend([f"{len(group)} beginbfchar", *group, "endbfchar"])
    lines.extend(["endcmap", "CMapName currentdict /CMap defineresource pop", "end", "end"])
    cmap = doc.get_new_xref()
    doc.update_object(cmap, "<<>>")
    doc.update_stream(cmap, "\n".join(lines).encode("ascii"))
    doc.xref_set_key(ref, "ToUnicode", f"{cmap} 0 R")
    return codes


def _vertical_pdf(image, destination, report, dpi):
    """Keep consecutive glyphs in a vertical text run, including for phrase searches."""
    import fitz

    scale = 72/dpi
    with fitz.open() as doc:
        page = doc.new_page(width=report["width"]*scale, height=report["height"]*scale)
        page.insert_image(page.rect, filename=str(image))
        if report["characters"]:
            font = "china-t" if report["model"] == "chi_tra_vert" else "china-s"
            codes = _vertical_codes(doc, page, font, report["characters"])
            stream = [f"BT /{font} 1 Tf 3 Tr"]
            for item in report["characters"]:
                common.checkpoint()
                x0, y0, x1, y1 = item["selection_box"]
                width, height = (x1-x0)*scale, (y1-y0)*scale
                # The default vertical CID origin is centered horizontally,
                # 880 of 1000 units above the bottom of the glyph cell.
                x = (x0+x1)*scale/2
                y = (report["height"]-y0)*scale - .12*height
                code = codes[item["text"]]
                stream.append(f"{width:.8f} 0 0 {height:.8f} {x:.8f} {y:.8f} Tm <{code:04X}> Tj")
            ref = doc.get_new_xref()
            doc.update_object(ref, "<<>>")
            doc.update_stream(ref, ("\n".join(stream)+"\nET\n").encode("ascii"))
            contents = [*page.get_contents(), ref]
            doc.xref_set_key(page.xref, "Contents", "["+" ".join(f"{r} 0 R" for r in contents)+"]")
        doc.save(destination, garbage=4, deflate=True)


def recognize_columns(job, path, base, output, models):
    from .ocr_geometry.confirmation import _confirmation_detector
    (exe, args), reviewer = models
    dpi = int(job.number("dpi", 300))
    run_cmd([exe, str(path), str(base), *args, "--dpi", str(dpi),
             "-c", "tessedit_create_tsv=1", "-c", "tessedit_create_txt=1"])
    raw = base.with_suffix(".tsv").read_text("utf-8")
    order = job.opt("reading-order")
    with Image.open(path) as source:
        gray = source.convert("L")
    items = columns(raw, gray.size, order == "vertical-rtl")
    companion = _confirmation_detector(reviewer)
    chars, offset = [], 0
    for i, col in enumerate(items, 1):
        job.checkpoint()
        boxes = _review(gray, col, reviewer, companion, base)
        col.update(confirmed=bool(boxes), text_start=offset, text_end=offset+len(col["text"]))
        for n, (symbol, box) in enumerate(zip(col["text"], boxes)):
            chars.append({"text": symbol, "box": box, "selection_box": box, "column": i,
                          "number": n+1, "text_start": offset+n, "text_end": offset+n+1})
        offset = col["text_end"]+1
    transcript = "\n".join(item["text"] for item in items)
    report = {"width": gray.width, "height": gray.height, "reading_order": order, "columns": items,
              "model": args[args.index("-l")+1],
              "transcript": transcript, "total_characters": sum(len(item["text"]) for item in items),
              "characters": chars, "raw_text": base.with_suffix(".txt").read_text("utf-8"),
              "raw_tsv": raw, "coordinate_source": "vertical-column-ink-horizontal-review"}
    job.checkpoint()
    if output in ("both", "searchable"):
        _vertical_pdf(path, base.with_suffix(".pdf"), report, dpi)
    else:
        _write_layout(base, output, report)
    return report
