"""Check two synthetic PDF pages using the actual Windows Word and PPT launchers."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

import fitz
from lxml import etree
import numpy as np
from PIL import Image, ImageChops, ImageFilter, ImageStat

from officertools.engine.common import Job
from officertools.engine.office import convert_office_file
from .candidate_dicom import _execute


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fixture(path, mode):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
    try:
        from test_pdf_groups import PdfGroupTests
    finally:
        sys.path.pop(0)
    test = PdfGroupTests()
    test.setUp()
    try:
        test.source.pdf = path
        for opacity, second in ((1., .5), (.6, .75)):
            test.group_page(knockout=True, colorspace="/DeviceRGB", blend=mode,
                            external=opacity, second=second)
        test.source.save()
    finally:
        test.tearDown()


def inspect_package(document, edited=None):
    # Only edit an independent copy. A changed fill must survive a real
    # Office-format import; a text box over a screenshot cannot pass.
    parts = {}
    with zipfile.ZipFile(document) as src:
        media = [n for n in src.namelist() if n.startswith(("ppt/media/", "word/media/"))]
        if edited is None:
            assert media, document
            return {"media": len(media)}
        assert not media, document
        names = (["word/document.xml"] if document.suffix == ".docx" else
                 ["ppt/slides/slide1.xml", "ppt/slides/slide2.xml"])
        count = changes = titles = 0
        for name in names:
            xml = etree.fromstring(src.read(name))
            shapes = xml.xpath('//*[local-name()="spPr" and *[local-name()="custGeom"]]')
            count += len(shapes)
            for shape in shapes:
                for node in shape.xpath('./*[local-name()="solidFill"]/*[local-name()="srgbClr"]'):
                    if node.get("val") == "FF0000":
                        assert node.find("{*}alpha") is not None
                        node.set("val", "FF00FF")
                        changes += 1
            for node in xml.xpath('//*[local-name()="t" and text()="Editable title"]'):
                node.text = "title Editable"
                titles += 1
            parts[name] = etree.tostring(xml, xml_declaration=True, encoding="UTF-8", standalone=True)
        assert (count, changes, titles) == (8, 2, 2), (document, count, changes, titles)
        with zipfile.ZipFile(edited, "x", zipfile.ZIP_DEFLATED) as dst:
            for name in src.namelist():
                dst.writestr(name, parts[name] if name in parts else src.read(name))
    return {"custom_shapes": count, "changed_shapes": changes, "changed_titles": titles, "media": 0}


def region(page):
    pix = page.get_pixmap(dpi=144)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples).crop((30, 150, 420, 460))


def stats(reference, result):
    def outside(a, b):
        low, high = b.filter(ImageFilter.MinFilter(3)), b.filter(ImageFilter.MaxFilter(3))
        return ImageChops.add(ImageChops.subtract(a, high), ImageChops.subtract(low, a))

    error = ImageChops.lighter(outside(reference, result), outside(result, reference))
    shifted = max(ImageStat.Stat(error).mean)
    raw = max(ImageStat.Stat(ImageChops.difference(reference, result)).mean)
    # Every pixel at least two points inside each paint or background partition.
    a, b = (np.asarray(img, dtype=np.int16) for img in (reference, result))
    yy, xx = np.indices(a.shape[:2])
    interior = np.ones(a.shape[:2], dtype=bool)
    for x in (20, 80, 140, 200):
        interior &= abs(xx + 30.5 - 2*x) >= 4
    for y in (80, 120, 180, 220):
        interior &= abs(yy + 150.5 - 2*y) >= 4
    max_inner = int(abs(a-b)[interior].max())
    return {"mean": round(raw, 5), "one_pixel": round(shifted, 5),
            "interior": max_inner, "interior_pixels": int(interior.sum())}


def verify_pages(source, poppler, pdf, edited):
    report = []
    with fitz.open(source) as original, fitz.open(pdf) as office, fitz.open(edited) as changed:
        assert len(original) == len(office) == len(changed) == 2
        for index in range(2):
            before, after, alt = (region(d[index]) for d in (original, office, changed))
            assert "Editable title" in " ".join(office[index].get_text().split())
            assert "title Editable" in " ".join(changed[index].get_text().split())
            for point, expect_change in (((50, 250), True), ((170, 150), False), ((320, 80), False)):
                delta = max(abs(x-y) for x, y in zip(after.getpixel(point), alt.getpixel(point)))
                assert delta >= 60 if expect_change else delta <= 1, (point, delta)
            with Image.open(poppler[index]) as second:
                checks = {"mupdf": stats(before, after),
                          "poppler": stats(second.convert("RGB").crop((30, 150, 420, 460)), after)}
            print(pdf.name, index+1, checks, flush=True)
            for result in checks.values():
                assert result["mean"] < 6 and result["one_pixel"] < 2 and result["interior"] <= 3, result
            report.append(checks)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--pdftoppm", required=True, type=Path)
    args = parser.parse_args()
    if not __debug__ or sys.platform != "win32":
        parser.error("Run on Windows without -O")
    args.evidence.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(dir=args.evidence.resolve(), prefix="verify-"))
    print(root, flush=True)
    source, fallback = root/"multiply.pdf", root/"screen.pdf"
    fixture(source, "/Multiply")
    fixture(fallback, "/Screen")
    inputs = {p.name: digest(p) for p in (source, fallback)}
    subprocess.run([args.pdftoppm, "-r", "144", "-png", source, root/"reference"], check=True)
    references = sorted(root.glob("reference-*.png"))
    assert len(references) == 2
    report = {"inputs": inputs, "main_sha256": digest(args.package/"办公工具箱.exe")}
    if args.previous:
        report["previous_sha256"] = digest(args.previous/"办公工具箱.exe")
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONHOME", "PYTHONPATH", "TCLLIBPATH")}
    env.update(APPDATA=str(root/"appdata"), LOCALAPPDATA=str(root/"local"), HOME=str(root))
    for suffix, name, mode in (("docx", "PDF转Word.exe", "word-mode=positioned"),
                               ("pptx", "PDF转PowerPoint.exe", "ppt-mode=editable")):
        def export(package, path, label):
            exe = package/"tools"/"PDF"/name
            out = root/(suffix+"-"+label)
            message = _execute([str(exe), "--run", "file="+str(path), mode, "dpi=144",
                                "--out="+str(out)], root, out.name, env)
            return out/(path.stem+"."+suffix), message

        result = report[suffix] = {}
        if args.previous:
            old, text = export(args.previous, source, "previous")
            assert "透明度组" in text
            result["previous"] = inspect_package(old)
        negative, text = export(args.package, fallback, "fallback")
        assert "透明度组" in text and "交叠后的色块" not in text, text
        result["fallback"] = inspect_package(negative)
        new, text = export(args.package, source, "current")
        assert "交叠后的色块" in text and "透明图片" not in text, text
        copy = new.with_stem("edited")
        result["editable"] = inspect_package(new, copy)
        job = Job("office-convert", {}, new.parent)
        pdfs = [convert_office_file(job, p, "pdf", p.with_suffix(".pdf")) for p in (new, copy)]
        result["roundtrip"] = verify_pages(source, references, *pdfs)
    assert inputs == {p.name: digest(p) for p in (source, fallback)}
    (root/"results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("PASS", flush=True)


if __name__ == "__main__":
    main()
