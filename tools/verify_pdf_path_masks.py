"""Check layered path masks before and after real DOCX and PPTX round trips."""
import argparse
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
from PIL import Image, ImageFilter

from officertools.engine.common import Job
from officertools.engine.office import convert_office_file
from .candidate_dicom import _execute
from .verify_pdf_multiply_knockout import digest, region, stats


def contents(path, pages, edited=None):
    """Count image *placements*, including shared media, on fallback pages."""
    parts = {}
    pictures = shapes = colors = titles = 0
    with zipfile.ZipFile(path) as archive:
        media = [name for name in archive.namelist() if name.startswith(("word/media/", "ppt/media/"))]
        names = (["word/document.xml"] if path.suffix == ".docx" else
                 [f"ppt/slides/slide{i+1}.xml" for i in range(pages)])
        for name in names:
            xml = etree.fromstring(archive.read(name))
            pictures += len(xml.xpath('//*[local-name()="pic"]'))
            shapes += len(xml.xpath('//*[local-name()="spPr" and *[local-name()="custGeom"]]'))
            for node in xml.xpath('//*[local-name()="solidFill"]/*[local-name()="srgbClr" and @val="FF0000"]'):
                assert node.find("{*}alpha") is not None
                node.set("val", "FF00FF")
                colors += 1
            for node in xml.xpath('//*[local-name()="t" and text()="Editable title"]'):
                node.text = "title Editable"
                titles += 1
            parts[name] = etree.tostring(xml, xml_declaration=True, encoding="UTF-8", standalone=True)
        result = dict(pictures=pictures, media=len(media), custom_shapes=shapes, red_fills=colors, titles=titles)
        if edited is None:
            assert pictures == pages and media and titles == pages and shapes == 2*pages, (path, result)
        else:
            assert not pictures and not media and (shapes, colors, titles) == (52, 32, pages), result
            with zipfile.ZipFile(edited, "x", zipfile.ZIP_DEFLATED) as output:
                for name in archive.namelist():
                    output.writestr(name, parts[name] if name in parts else archive.read(name))
    return result


def compare(before, after):
    error = stats(before, after)
    # For non-rectangular partitions identify interiors from the reference
    # alone. The export cannot alter which pixels count. Require a constant
    # reference across the entire two-point neighbourhood at 144 dpi.
    low = np.asarray(before.filter(ImageFilter.MinFilter(9)))
    high = np.asarray(before.filter(ImageFilter.MaxFilter(9)))
    inside = np.all(low == high, axis=2)
    diff = np.abs(np.asarray(before, dtype=np.int16) - np.asarray(after, dtype=np.int16))
    error.update(interior_pixels=int(inside.sum()), interior=int(diff[inside].max()))
    assert error["interior_pixels"] >= 99524, error
    assert error["mean"] < 6 and error["one_pixel"] < 2 and error["interior"] <= 3, error
    return error


def verify_pages(source, references, pdf, edited):
    report = []
    with fitz.open(source) as original, fitz.open(pdf) as output, fitz.open(edited) as changed:
        assert len(original) == len(output) == len(changed) == len(references)
        for index, reference in enumerate(references):
            before, after, alt = (region(doc[index]) for doc in (original, output, changed))
            assert "Editable title" in " ".join(output[index].get_text().split())
            assert "title Editable" in " ".join(changed[index].get_text().split())
            for point, modified in (((50, 250), True), ((194, 160), True), ((350, 60), True), ((50, 70), False)):
                delta = max(abs(x-y) for x, y in zip(after.getpixel(point), alt.getpixel(point)))
                assert delta >= 60 if modified else delta <= 1, (index, point, delta)
            if index in (2, 9):
                assert after.getpixel((100, 190)) == alt.getpixel((100, 190)) == (0, 255, 0)
            with Image.open(reference) as second:
                checks = {"mupdf": compare(before, after),
                          "poppler": compare(second.convert("RGB").crop((30, 150, 420, 460)), after)}
            print(pdf.name, index+1, checks, flush=True)
            report.append(checks)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path, help="Extracted package or - for the source CLI")
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--previous", type=Path, help="Optional earlier package for the same inputs")
    parser.add_argument("--pdftoppm", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__ or sys.platform != "win32":
        parser.error("Use Windows Python without -O")
    for package in (args.previous, args.package):
        if package and package != Path("-") and args.evidence.resolve().is_relative_to(package.resolve()):
            parser.error("Keep evidence outside the packages")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
    from test_pdf_path_masks import CASES, FALLBACK, fixture
    args.evidence.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="path-masks-", dir=args.evidence.resolve()))
    print(root, flush=True)
    source, negative = root/"paths.pdf", root/"negative.pdf"
    fixture(source)
    fixture(negative, FALLBACK)
    inputs = {p.name: digest(p) for p in (source, negative)}
    subprocess.run([args.pdftoppm, "-r", "144", "-png", source, root/"reference"], check=True, timeout=60)
    references = sorted(root.glob("reference-*.png"))
    assert len(references) == len(CASES)
    report = {"inputs": inputs}
    if args.previous:
        report["previous_sha256"] = digest(args.previous/"办公工具箱.exe")
    if args.package != Path("-"):
        report["main_sha256"] = digest(args.package/"办公工具箱.exe")
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("PYTHONHOME", "PYTHONPATH", "TCLLIBPATH")}
    env.update(APPDATA=str(root/"appdata"), LOCALAPPDATA=str(root/"local"), HOME=str(root))
    for suffix, name, mode in (("docx", "PDF转Word", "word-mode=positioned"),
                               ("pptx", "PDF转PowerPoint", "ppt-mode=editable")):
        def export(package, path, label):
            cli = package == Path("-")
            command = ([sys.executable, "-m", "officertools", "--tool-exe", name] if cli
                       else [str(package/"tools"/"PDF"/(name+".exe"))])
            out = root/(suffix+"-"+label)
            runtime = dict(env, PYTHONPATH=os.pathsep.join(sys.path)) if cli else env
            text = _execute([*command, "--run", "file="+str(path), mode, "dpi=144",
                             "--out="+str(out)], root, out.name, runtime)
            return out/(path.stem+"."+suffix), text

        result = report[suffix] = {}
        if args.previous:
            old, message = export(args.previous, source, "previous")
            assert "软蒙版" in message, message
            result["previous"] = contents(old, len(CASES))
        fallback, message = export(args.package, negative, "fallback")
        assert "软蒙版" in message, message
        result["fallback"] = contents(fallback, len(FALLBACK))
        current, message = export(args.package, source, "current")
        assert "透明图片" not in message, message
        edited = current.with_stem("edited")
        result["editable"] = contents(current, len(CASES), edited)
        job = Job("office-convert", {}, current.parent)
        pdfs = [convert_office_file(job, p, "pdf", p.with_suffix(".pdf")) for p in (current, edited)]
        result["roundtrip"] = verify_pages(source, references, *pdfs)
    assert inputs == {p.name: digest(p) for p in (source, negative)}
    (root/"results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("PASS", flush=True)


if __name__ == "__main__":
    main()
