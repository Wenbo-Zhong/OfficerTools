"""Check vertical paragraph breaks and unchanged glyphs in frozen Windows exports."""
import argparse
import csv
import io
import os
from pathlib import Path
import sys
import tempfile

import fitz
from lxml import html
from PIL import Image

from .candidate_dicom import _execute
from .candidate_ocr import LAUNCHER, MAIN, SOURCE, digest, inventory, read, save


PDF = "tools/识别/PDFOCR.exe"


def fingerprint(root):
    manifest = read(root/"SHA256SUMS.json")
    hashes = inventory(root, read(SOURCE/"docs/assets/ocr-regression.json"))
    hashes[PDF] = digest(root/PDF)
    assert hashes[PDF] == manifest[PDF]
    return hashes


def check_output(source, out, fmt, current):
    data, = out.glob("*.vertical.json")
    report = read(data)
    chars = report["characters"]
    lines = report["transcript"].splitlines()
    assert (out/"ocr.txt").read_text("utf8").splitlines()[1:] == lines
    for char in chars:
        assert report["transcript"][char["text_start"]:char["text_end"]] == char["text"]
        assert lines[char["column"]-1][char["number"]-1] == char["text"]
    if fmt == "both":
        layout, = out.glob("*.pdf")
        with fitz.open(layout) as doc, Image.open(source) as raw:
            assert len(doc) == 1 and doc[0].get_pixmap(dpi=300).samples == raw.convert("RGB").tobytes()
            if current:
                assert doc[0].get_text().splitlines() == lines
                assert all(doc[0].search_for(line) for line in lines)
    elif fmt == "hocr":
        layout, = out.glob("*.hocr")
        dom = html.fromstring(layout.read_text("utf8"))
        assert [n.text_content() for n in dom.find_class("ocr_line")] == lines
        boxes = [list(map(int, n.get("title").split()[1:])) for n in dom.find_class("ocrx_cinfo")]
        assert boxes == [c["box"] for c in chars]
    else:
        layout, = out.glob("*.tsv")
        with layout.open(encoding="utf8") as stream:
            records = list(csv.DictReader(stream, delimiter="\t"))
        assert ["".join(r["text"] for r in records if int(r["line_num"]) == i)
                for i in range(1, len(lines)+1)] == lines
        boxes = [[int(r["left"]), int(r["top"]), int(r["left"])+int(r["width"]),
                  int(r["top"])+int(r["height"])] for r in records]
        assert boxes == [c["box"] for c in chars]
    return report, dict(lines=lines, placed=len(chars), report=digest(data), output=digest(layout))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--previous", type=Path, help="Optional c3d9ec8 reference build")
    args = parser.parse_args()
    if sys.platform != "win32" or not __debug__:
        parser.error("Use Windows Python without -O.")
    builds = {"current": args.package.resolve(strict=True)}
    if args.previous:
        builds["previous"] = args.previous.resolve(strict=True)
    if any(args.evidence.resolve().is_relative_to(p) for p in builds.values()):
        parser.error("Keep evidence outside the packages.")
    args.evidence.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="segments-", dir=args.evidence.resolve()))
    print(work, flush=True)
    sys.path.insert(0, str(SOURCE/"tests"))
    from test_ocr_vertical_segments import sample

    image, pdf = work/"分段.png", work/"竖排.pdf"
    sample().save(image, dpi=(300, 300))
    page, buffer = sample(three=True), io.BytesIO()
    page.save(buffer, "PNG")
    with fitz.open() as doc:
        target = doc.new_page(width=page.width*72/300, height=page.height*72/300)
        target.insert_image(target.rect, stream=buffer.getvalue())
        doc.save(pdf)
    inputs = {p.name: digest(p) for p in (image, pdf)}
    result = {"inputs": inputs}
    env = {k: v for k, v in os.environ.items() if k.upper() in
           {"WINDIR", "SYSTEMROOT", "SYSTEMDRIVE", "COMSPEC", "NUMBER_OF_PROCESSORS"}}
    env.update(APPDATA=str(work/"profile"), LOCALAPPDATA=str(work/"local"), HOME=str(work),
               USERPROFILE=str(work), TMP=str(work), TEMP=str(work), OMP_THREAD_LIMIT="1",
               OPENBLAS_NUM_THREADS="1", PATH=str(Path(os.environ["SystemRoot"])/"System32"))
    current = {}
    for name, root in builds.items():
        info = result[name] = {"files": fingerprint(root)}
        for fmt in ("both", "tsv", "hocr"):
            src, entry, field = (image, LAUNCHER, "files") if fmt == "both" else (pdf, PDF, "file")
            for order in ("vertical-rtl", "vertical-ltr"):
                tag = f"{name}-{fmt}-{order}"
                out = work/tag
                _execute([str(root/entry), "--run", f"--out={out}", f"{field}={src}", "engine=tesseract",
                          "lang=chi_sim", "dpi=300", "output="+fmt, "reading-order="+order], work, tag, env)
                assert digest(src) == inputs[src.name]
                data, info[tag] = check_output(src, out, fmt, name == "current")
                if name == "current":
                    current[fmt, order] = data
                    columns = ([["中国人民银行", "北京上海广州"], ["中华人民共和国"], ["北京上海广州"]]
                               if fmt == "both" else [["中国", "北京", "上海"], ["中国人民银行"]])
                    if order == "vertical-ltr":
                        columns.reverse()
                    assert info[tag]["lines"] == [line for column in columns for line in column]
                    assert info[tag]["placed"] == (25 if fmt == "both" else 12)
                else:
                    revised = current[fmt, order]
                    assert len(info[tag]["lines"]) == (3 if fmt == "both" else 2)
                    for key in ("raw_tsv", "raw_text"):
                        assert data[key] == revised[key]
                    assert data["transcript"].replace("\n", "") == revised["transcript"].replace("\n", "")
                    for key in ("text", "box", "selection_box"):
                        assert [c[key] for c in data["characters"]] == [c[key] for c in revised["characters"]]
                print(tag, "PASS", flush=True)
        assert fingerprint(root) == info["files"]
    if args.previous:
        assert result["previous"]["files"][MAIN] != result["current"]["files"][MAIN]
    save(work/"verified.json", result)


if __name__ == "__main__":
    main()
