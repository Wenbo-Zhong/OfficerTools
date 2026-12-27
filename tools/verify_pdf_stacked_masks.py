"""Check stacked axial masks before and after real DOCX and PPTX round trips."""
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
from PIL import Image

from officertools.engine.common import Job
from officertools.engine.office import convert_office_file
from .candidate_dicom import _execute
from .verify_pdf_multiply_knockout import digest, region, stats
from .verify_pdf_path_masks import contents


def edit_gradients(path, pages, edited):
    parts = {}
    shapes = titles = 0
    counts = []
    with zipfile.ZipFile(path) as archive:
        assert not any(name.startswith(("word/media/", "ppt/media/")) for name in archive.namelist())
        names = (["word/document.xml"] if path.suffix == ".docx" else
                 [f"ppt/slides/slide{i+1}.xml" for i in range(pages)])
        for name in names:
            xml = etree.fromstring(archive.read(name))
            assert not xml.xpath('//*[local-name()="pic"]')
            shapes += len(xml.xpath('//*[local-name()="spPr" and *[local-name()="custGeom"]]'))
            for ramp in xml.xpath('//*[local-name()="spPr"]/*[local-name()="gradFill"]'):
                assert int(ramp.find("{*}lin").get("ang")) == 0
                stops = ramp.find("{*}gsLst")
                assert len(stops) >= 172
                counts.append(len(stops))
                alphas = set()
                for stop in stops:
                    color = stop.find("{*}srgbClr")
                    assert color.get("val") == "FF0000"
                    alphas.add(int(color.find("{*}alpha").get("val")))
                    color.set("val", "FF00FF")
                assert len(alphas) >= 170
            for node in xml.xpath('//*[local-name()="t" and text()="Editable title"]'):
                node.text = "title Editable"
                titles += 1
            parts[name] = etree.tostring(xml, xml_declaration=True, encoding="UTF-8", standalone=True)
        assert (shapes, len(counts), titles) == (pages*3, pages, pages), (shapes, counts, titles)
        with zipfile.ZipFile(edited, "x", zipfile.ZIP_DEFLATED) as output:
            for name in archive.namelist():
                output.writestr(name, parts[name] if name in parts else archive.read(name))
    return dict(pictures=0, media=0, custom_shapes=shapes, stops=counts, titles=titles)


def compare(before, after, path):
    from test_pdf_stacked_masks import HOLE, CROP

    error = stats(before, after)
    # Exclude only the fixed two-point borders of the known PDF geometry.
    # Never select flat pixels as this would exclude the ramp itself.
    xs, ys = (20, 200), (80, 220)
    if path == HOLE:
        xs, ys = (*xs, 75, 135), (*ys, 115, 180)
    elif path == CROP:
        xs, ys = (50, 170), (120, 200)
    yy, xx = np.indices((310, 390))
    inside = np.ones((310, 390), dtype=bool)
    for x in xs:
        inside &= abs(xx+30.5-2*x) >= 4
    for y in ys:
        inside &= abs(yy+150.5-2*y) >= 4
    diff = np.abs(np.asarray(before, dtype=np.int16) - np.asarray(after, dtype=np.int16))
    error.update(interior_pixels=int(inside.sum()), interior=int(diff[inside].max()))
    assert error["interior_pixels"] >= 99524, error
    assert error["mean"] < 6 and error["one_pixel"] < 2 and error["interior"] <= 3, error
    return error


def verify_pages(source, references, pdf, edited):
    from test_pdf_stacked_masks import CASES, HOLE

    report = []
    with fitz.open(source) as original, fitz.open(pdf) as output, fitz.open(edited) as changed:
        assert len(original) == len(output) == len(changed) == len(references)
        for index, reference in enumerate(references):
            before, after, alt = (region(doc[index]) for doc in (original, output, changed))
            assert "Editable title" in " ".join(output[index].get_text().split())
            assert "title Editable" in " ".join(changed[index].get_text().split())
            path = CASES[index].get("path")
            for point, modified in (((90, 150), True), ((260, 154), True), ((5, 80), False)):
                delta = max(abs(x-y) for x, y in zip(after.getpixel(point), alt.getpixel(point)))
                assert delta >= 60 if modified else delta <= 1, (index, point, delta)
            if path == HOLE:
                assert after.getpixel((170, 150)) == alt.getpixel((170, 150)) == (0, 255, 0)
            with Image.open(reference) as second:
                checks = {"mupdf": compare(before, after, path),
                          "poppler": compare(second.convert("RGB").crop((30, 150, 420, 460)), after, path)}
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
    from test_pdf_stacked_masks import CASES, FALLBACK, fixture
    args.evidence.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="axial-masks-", dir=args.evidence.resolve()))
    print(root, flush=True)
    source, negative = root/"axial.pdf", root/"negative.pdf"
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
        result["editable"] = edit_gradients(current, len(CASES), edited)
        job = Job("office-convert", {}, current.parent)
        pdfs = [convert_office_file(job, p, "pdf", p.with_suffix(".pdf")) for p in (current, edited)]
        result["roundtrip"] = verify_pages(source, references, *pdfs)
    assert inputs == {p.name: digest(p) for p in (source, negative)}
    (root/"results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("PASS", flush=True)


if __name__ == "__main__":
    main()
