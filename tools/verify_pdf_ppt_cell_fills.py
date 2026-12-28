"""Verify native table colors and paragraph editing via the actual PPT command."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import zipfile

import fitz
from pptx import Presentation
from pptx.dml.color import RGBColor

from officertools.engine.common import Job
from officertools.engine.office import convert_office_file
from .candidate_dicom import _execute
from .verify_pdf_multiply_knockout import digest
from .verify_pdf_ppt_tables import compare, structure


def edit_cells(source, output, cases, colors, replacement):
    with zipfile.ZipFile(source) as archive:
        assert not any(name.startswith("ppt/media/") for name in archive.namelist())
    deck = Presentation(source)
    assert len(deck.slides) == len(cases)
    count = 0
    for slide, kind in zip(deck.slides, cases):
        assert len(slide.shapes) == 3
        table, = [s.table for s in slide.shapes if s.has_table]
        assert [col.width.pt for col in table.columns] == [120]*3
        assert [row.height.pt for row in table.rows] == [46]*3
        merged = kind in ("merged", "merged-boxes")
        assert table.cell(0, 0).span_width == (2 if merged else 1)
        assert table.cell(1, 0).span_height == (2 if merged else 1)
        assert table.cell(1, 0).text == "00123"
        for (row, col), color in colors(kind).items():
            assert str(table.cell(row, col).fill.fore_color.rgb) == f"{color:06X}"
            count += 1
        if kind == "runs":
            assert [r.text for r in table.cell(0, 0).text_frame.paragraphs[0].runs] == ["Name", "ID"]
        if kind == "lines":
            assert table.cell(0, 0).text == "Name\nExtra"
        cell = table.cell(1, 1)
        assert cell.text == "=1+1"
        run, = cell.text_frame.paragraphs[0].runs
        run.text = "9001"
        cell.fill.fore_color.rgb = RGBColor.from_string(f"{replacement:06X}")
    deck.save(output)
    return count


def check_colors(reference, output, cases, grid):
    # A separate point in every grid slot also checks continuation cells in
    # merged headings and untouched transparent cells against the source PDF.
    worst = 0
    with fitz.open(reference) as before, fitz.open(output) as after:
        assert len(before) == len(after) == len(cases)
        for a, b, kind in zip(before, after, cases):
            p, q = (page.get_pixmap(dpi=144) for page in (a, b))
            for x, y in grid:
                delta = max(abs(u-v) for u, v in zip(p.pixel(x*2, y*2), q.pixel(x*2, y*2)))
                assert delta <= 3, (kind, x, y, delta)
                worst = max(worst, delta)
    return worst


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path, help="Extracted application root or - for the source CLI")
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    if sys.platform != "win32" or not __debug__:
        parser.error("Use Windows Python without -O")
    for package in (args.previous, args.package):
        if package and package != Path("-") and args.evidence.resolve().is_relative_to(package.resolve()):
            parser.error("Keep evidence outside the packages")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
    from test_pdf_ppt_cell_fills import CASES, UNSAFE, EDIT, XS, YS, colors, fixture

    args.evidence.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="colors-", dir=args.evidence.resolve()))
    print(root, flush=True)
    source, negative, changed = root/"original.pdf", root/"unsafe.pdf", root/"reference.pdf"
    fixture(source)
    fixture(negative, UNSAFE)
    fixture(changed, edited=True)
    inputs = {p.name: digest(p) for p in (source, negative, changed)}
    report = {"inputs": inputs, "cases": CASES, "rejected": UNSAFE}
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
            expected = len(CASES) if label == "native" else 0
            assert f"已转换 {expected} 个可编辑表格" in message, message
        if not cli:
            report[label+"_sha256"] = digest(package/"办公工具箱.exe")
        return out/(path.stem+".pptx")

    default = export(args.package, source, "default")
    assert not any(s.has_table for slide in Presentation(default).slides for s in slide.shapes)
    if args.previous:
        previous = export(args.previous, source, "previous", True)
        assert structure(previous) == structure(default)
    rejected = export(args.package, negative, "rejected", True)
    assert len(structure(rejected)) == len(UNSAFE)
    assert structure(rejected) == structure(export(args.package, negative, "legacy"))
    current = export(args.package, source, "native", True)
    edited = current.with_stem("changed")
    report["colored_anchors"] = edit_cells(current, edited, CASES, colors, EDIT)
    job = Job("office-convert", {}, current.parent)
    points = [(x-14, y-10) for x in XS[1:] for y in YS[1:]]
    for label, path, ref in (("roundtrip", current, source), ("edited", edited, changed)):
        pdf = convert_office_file(job, path, "pdf", path.with_suffix(".pdf"))
        report[label] = compare(ref, pdf)
        report[label+"_color_delta"] = check_colors(ref, pdf, CASES, points)
    assert inputs == {p.name: digest(p) for p in (source, negative, changed)}
    (root/"results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("PASS", flush=True)


if __name__ == "__main__":
    main()
