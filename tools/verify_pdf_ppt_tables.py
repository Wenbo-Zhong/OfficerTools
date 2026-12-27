"""Check native table editing and conservative fallbacks through the actual PPTX launcher."""
import argparse
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import zipfile

import fitz
from PIL import Image, ImageChops, ImageFilter, ImageStat
from pptx import Presentation

from officertools.engine.common import Job
from officertools.engine.office import convert_office_file
from .candidate_dicom import _execute
from .verify_pdf_multiply_knockout import digest


def structure(path):
    return [slide.shapes._spTree.xml for slide in Presentation(path).slides]


def edit_cells(path, target, cases):
    with zipfile.ZipFile(path) as archive:
        assert not any(n.startswith("ppt/media/") for n in archive.namelist())
    deck = Presentation(path)
    assert len(deck.slides) == len(cases)
    count = 0
    for slide, kind in zip(deck.slides, cases):
        tables = [s.table for s in slide.shapes if s.has_table]
        assert len(tables) == (2 if kind == "two" else 1)
        assert len(slide.shapes) == len(tables)+2
        for index, table in enumerate(tables):
            merged = kind == "merged" or index == 1
            assert (len(table.rows), len(table.columns)) == (3, 3)
            assert [col.width.pt for col in table.columns] == [120]*3
            assert [row.height.pt for row in table.rows] == [46]*3
            assert table.cell(0, 0).span_width == (2 if merged else 1)
            assert table.cell(1, 0).span_height == (2 if merged else 1)
            assert table.cell(1, 0).text == "00123"
            assert table.cell(0, 0).text == ("项目" if kind == "chinese" else "Name")
            assert table.cell(2, 1).text == ("" if kind == "blank" else "125")
            cell = table.cell(1, 1)
            assert cell.text == "=1+1"
            run, = cell.text_frame.paragraphs[0].runs
            run.text = "9001"
            count += 1
    assert count == 8
    deck.save(target)
    return count


def compare(source, output):
    from test_pdf_font_geometry import PdfFontGeometryTests

    def image(page):
        pix = page.get_pixmap(dpi=300)
        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)

    def outside(left, right):
        low = right.filter(ImageFilter.MinFilter(3))
        high = right.filter(ImageFilter.MaxFilter(3))
        return ImageChops.add(ImageChops.subtract(left, high), ImageChops.subtract(low, left))

    metrics = []
    with fitz.open(source) as original, fitz.open(output) as rendered:
        assert len(original) == len(rendered) == 7
        for i, (page, result) in enumerate(zip(original, rendered)):
            expected, actual = map(PdfFontGeometryTests.characters, (page, result))
            assert [c for c, _ in expected] == [c for c, _ in actual], (i, expected, actual)
            offset = max(math.dist(a, b) for (_, a), (_, b) in zip(expected, actual))
            assert offset < .4, (i, offset)
            first, second = image(page), image(result)
            bounds = ImageChops.difference(first, Image.new("RGB", first.size, "white")).getbbox()
            first, second = first.crop(bounds), second.crop(bounds)
            error = ImageChops.lighter(outside(first, second), outside(second, first))
            adjacent = max(ImageStat.Stat(error).mean)
            raw = max(ImageStat.Stat(ImageChops.difference(first, second)).mean)
            assert adjacent < 1.5 and raw < 6, (i, adjacent, raw)
            row = dict(glyphs=len(expected), origin_pt=offset, mean=raw, one_pixel=adjacent)
            print(output.name, i+1, row, flush=True)
            metrics.append(row)
    return metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path, help="Extracted package or - for the source CLI")
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    if sys.platform != "win32" or not __debug__:
        parser.error("Use Windows Python without -O")
    for package in (args.previous, args.package):
        if package and package != Path("-") and args.evidence.resolve().is_relative_to(package.resolve()):
            parser.error("Keep evidence outside the packages")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
    from test_pdf_ruled_tables import CASES, UNSAFE, fixture
    args.evidence.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="grids-", dir=args.evidence.resolve()))
    print(root, flush=True)
    source, negative, changed = root/"original.pdf", root/"unsafe.pdf", root/"reference.pdf"
    fixture(source)
    fixture(negative, UNSAFE)
    fixture(changed, edited=True)
    inputs = {p.name: digest(p) for p in (source, negative, changed)}
    report = {"inputs": inputs, "negative_pages": len(UNSAFE)}
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("PYTHONHOME", "PYTHONPATH", "TCLLIBPATH")}
    env.update(APPDATA=str(root/"appdata"), LOCALAPPDATA=str(root/"local"), HOME=str(root))

    def export(package, path, label, tables=False):
        cli = package == Path("-")
        command = ([sys.executable, "-m", "officertools", "--tool-exe", "PDF转PowerPoint"] if cli
                   else [str(package/"tools"/"PDF"/"PDF转PowerPoint.exe")])
        runtime = dict(env, PYTHONPATH=os.pathsep.join(sys.path)) if cli else env
        options = ["ppt-tables=1"] if tables else []
        out = root/label
        message = _execute([*command, "--run", "file="+str(path), "ppt-mode=editable",
                            *options, "--out="+str(out)], root, label, runtime)
        if tables:
            assert f"已转换 {8 if path == source else 0} 个可编辑表格" in message, message
        if not cli:
            key = "previous" if package == args.previous else "current"
            report[key+"_sha256"] = digest(package/"办公工具箱.exe")
        return out/(path.stem+".pptx")

    default = export(args.package, source, "default")
    assert not any(s.has_table for slide in Presentation(default).slides for s in slide.shapes)
    if args.previous:
        assert structure(default) == structure(export(args.previous, source, "previous"))
    rejected = export(args.package, negative, "rejected", True)
    legacy = export(args.package, negative, "legacy")
    assert len(structure(rejected)) == len(UNSAFE)
    assert structure(rejected) == structure(legacy)
    current = export(args.package, source, "native", True)
    edited = current.with_stem("changed")
    report["native_tables"] = edit_cells(current, edited, CASES)
    job = Job("office-convert", {}, current.parent)
    for label, path, ref in (("roundtrip", current, source), ("edited", edited, changed)):
        pdf = convert_office_file(job, path, "pdf", path.with_suffix(".pdf"))
        report[label] = compare(ref, pdf)
    assert inputs == {p.name: digest(p) for p in (source, negative, changed)}
    (root/"results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("PASS", flush=True)


if __name__ == "__main__":
    main()
