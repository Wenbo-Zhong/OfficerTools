"""Verify Chinese column order, signed deskew and selective repairs in a Windows package."""
import argparse
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile

import fitz
from lxml import html
from PIL import Image, ImageDraw

from officertools.engine.pdf import _cjk_font
from .candidate_dicom import _execute


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def column_image(words):
    image = Image.new("RGB", (600, 780), "white")
    draw, font = ImageDraw.Draw(image), _cjk_font(68)
    for column, word in enumerate(words):
        for row, symbol in enumerate(word):
            draw.text((456-185*column, 55+94*row), symbol, font=font, fill="black")
    return image


def check_ocr(run, work):
    summaries = []
    for lang, words in (("chi_sim", ["中国人民银行", "中华人民共和国", "北京上海广州"]),
                        ("chi_tra", ["中國人民銀行", "中華人民共和國", "北京上海廣州"])):
        image = column_image(words)
        source = work / (lang+".png")
        image.save(source, dpi=(300, 300))
        for order, expected in (("vertical-rtl", words), ("vertical-ltr", words[::-1])):
            outputs = run("识别/图片OCR", lang+"-"+order, source, files=source, lang=lang,
                          output="both", **{"reading-order": order})
            report = json.loads(next(outputs.glob("*.vertical.json")).read_bytes())
            assert report["model"] == lang+"_vert"
            assert report["transcript"].splitlines() == expected
            assert report["total_characters"] == len(report["characters"]) == 19
            assert report["raw_text"] and report["raw_tsv"]
            with fitz.open(outputs/"ocr_searchable.pdf") as result:
                page = result[0]
                assert page.get_pixmap(dpi=300).samples == image.tobytes()
                assert page.get_text().splitlines() == expected
                assert all(page.search_for(word) for word in expected)
                glyphs = [c for b in page.get_text("rawdict")["blocks"] for line in b.get("lines", [])
                          for span in line["spans"] for c in span["chars"]]
                assert len(glyphs) == 19
                for glyph, entry in zip(glyphs, report["characters"]):
                    bounds = fitz.Rect(glyph["bbox"])*(300/72)
                    ink = fitz.Rect(entry["box"])
                    assert glyph["c"] == entry["text"]
                    assert (bounds & ink).get_area() / ink.get_area() > .95
            summaries.append({"lang": lang, "order": order, "confirmed": 19,
                              "corrected": sum(len(c.get("crop_checks", [])) for c in report["columns"])})
        # Exercise PDF input, including reading order in both structured formats.
        if lang == "chi_sim":
            pdf = work / "原始竖排.pdf"
            with fitz.open() as doc:
                page = doc.new_page(width=144, height=187.2)
                page.insert_image(page.rect, filename=str(source))
                doc.save(pdf)
            for fmt in ("tsv", "hocr"):
                out = run("识别/PDFOCR", fmt, pdf, file=pdf, lang=lang, output=fmt, dpi=300,
                          **{"reading-order": "vertical-rtl"})
                path, = out.glob("*."+fmt)
                if fmt == "tsv":
                    with path.open(encoding="utf-8") as stream:
                        text = "".join(row["text"] for row in csv.DictReader(stream, delimiter="\t"))
                else:
                    root = html.fromstring(path.read_text("utf-8"))
                    text = "".join(root.xpath("//span[@class='ocrx_cinfo']/text()"))
                assert text == "".join(words), (fmt, text)
    return summaries


def check_scan(run, work):
    from test_scan_mixed_projection import mixed, ruled
    src = work / "混排.tiff"
    vertical = ruled(-3.2).transpose(Image.Transpose.ROTATE_90)
    conflict = mixed(-3)
    ruled(4.7).save(src, save_all=True, append_images=[vertical, conflict])
    out = run("PDF/PDF纠偏", "deskew", src, file=src, **{"deskew-method": "mixed-projection"})
    detail = (work/"deskew.log").read_text("utf-8")
    assert "4.7°" in detail and "-3.2°" in detail and "角度冲突" in detail
    with Image.open(next(out.glob("*.tiff"))) as result:
        assert result.n_frames == 3
        result.seek(2)
        assert result.convert("L").tobytes() == conflict.tobytes()

    src = work / "印章.pdf"
    picture = Image.new("RGB", (201, 149), "white")
    picture.paste("blue", (20, 14, 27, 80))
    picture.paste("black", (40, 14, 47, 80))
    picture.paste("red", (60, 52, 71, 60))
    raw = io.BytesIO()
    picture.save(raw, "PNG")
    with fitz.open() as doc:
        page = doc.new_page(width=201, height=149)
        page.insert_image(page.rect, stream=raw.getvalue())
        doc.save(src)
    opts = {"file": src, "match": "scan-repair", "repair-rect": "1,1,199,147", "repair-color": "red"}
    preview = run("PDF/PDF图片水印移除", "stencil", src, **opts)
    assert not list(preview.glob("*.pdf"))
    with Image.open(next(preview.glob("*_repair_mask_*.png"))) as mask:
        assert mask.histogram()[255] == 88 and mask.getbbox() == (60, 52, 71, 60)
    out = run("PDF/PDF图片水印移除", "repair", src, preview=0, **opts)
    with fitz.open(next(out.glob("*.pdf"))) as doc:
        patched = Image.frombytes("RGB", picture.size, doc[0].get_pixmap().samples)
        assert min(patched.getpixel((65, 56))) > 230
        patched.paste("red", (60, 52, 71, 60))
        assert patched.tobytes() == picture.tobytes()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args()
    package, parent = args.package.resolve(strict=True), args.evidence.resolve()
    if not __debug__ or sys.platform != "win32" or parent.is_relative_to(package):
        parser.error("Use Windows Python without -O and a fresh folder outside the package.")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
    parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="columns-", dir=parent))
    print(work, flush=True)
    manifest = json.loads((package/"SHA256SUMS.json").read_bytes())
    env = {k: v for k, v in os.environ.items() if k.upper() not in
           {"PYTHONPATH", "PYTHONHOME", "TCLLIBPATH", "TESSDATA_PREFIX", "OFFICERTOOLS_OCR_STAGE"}}
    env.update(PATH=str(Path(os.environ["SystemRoot"])/"System32"), TEMP=str(work), TMP=str(work),
               HOME=str(work), APPDATA=str(work/"profile"), LOCALAPPDATA=str(work/"local"))
    keys = ["办公工具箱.exe", "vendor/tesseract/vertical/chi_sim_vert.traineddata",
            "vendor/tesseract/vertical/chi_tra_vert.traineddata", "vendor/Library/bin/ffmpeg.exe"]
    checked = {key: digest(package/key) for key in keys}
    assert all(manifest[key] == value for key, value in checked.items())

    def run(tool, name, source, **options):
        key = f"tools/{tool}.exe"
        assert digest(package/key) == manifest[key]
        before, destination = digest(source), work / name
        _execute([str(package/key), "--run", *(f"{k}={v}" for k, v in options.items()),
                  f"--out={destination}"], work, name, env)
        assert before == digest(source)
        print(name, "completed", flush=True)
        return destination

    summaries = check_ocr(run, work)
    check_scan(run, work)
    (work/"verified.json").write_text(json.dumps({"files": checked, "results": summaries,
                                                   "scan_and_repair": True}, indent=2), "utf-8")


if __name__ == "__main__":
    main()
