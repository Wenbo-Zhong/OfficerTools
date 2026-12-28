"""Check flow-mode DOCX tables before and after editing through the real launcher."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import zipfile

import fitz
from docx import Document
from docx.oxml.ns import qn

from officertools.engine.common import Job
from officertools.engine.office import convert_office_file
from .candidate_dicom import _execute
from .verify_pdf_multiply_knockout import digest


def inspect_tables(path, cases, edited=False):
    from test_pdf_word_cell_styles import grid

    with zipfile.ZipFile(path) as archive:
        assert not any(n.startswith("word/media/") for n in archive.namelist())
    doc = Document(path)
    assert len(doc.tables) == len(doc.sections) == len(cases)
    assert not any(p.text for section in doc.sections for p in section.header.paragraphs)
    assert not any(p.text for p in doc.paragraphs)
    for kind, table in zip(cases, doc.tables):
        assert len(table.columns) == len(table.rows) == 3
        # One element per colored physical cell. A vertical merge has a
        # second, shaded continuation cell in the next row of the DOCX.
        assert len(table._tbl.xpath(".//w:shd")) == 5
        for r, c, box, text, fill in grid(kind, edited):
            cell = table.cell(r, c)
            assert cell.text == text, (kind, r, c, cell.text, text)
            assert cell.width.pt == box[2]-box[0]
            shade = cell._tc.tcPr.find(qn("w:shd"))
            actual = shade.get(qn("w:fill")) if shade is not None else None
            assert actual == (f"{fill:06X}" if fill is not None else None)
    return doc


def check_render(source, rendered, cases, edited):
    from test_pdf_word_cell_styles import grid, rgb, BODY

    def pixel(pix, x, y):
        return pix.pixel(round(x*300/72), round(y*300/72))

    def styles(page):
        return [(ch[0], tuple(round(c*255) for c in span["color"]),
                 span["flags"] & 18, round(span["size"], 3), span["opacity"], span["type"])
                for span in page.get_texttrace() for ch in span["chars"]]

    labels = shaded = characters = 0
    with fitz.open(source) as src, fitz.open(rendered) as dst:
        assert len(src) == len(dst) == len(cases)
        for kind, original, page in zip(cases, src, dst):
            cells = list(grid(kind, edited))
            expected = "".join(label for _, _, _, label, _ in cells).replace("\n", "")
            # Flow mode repositions and rewraps cells. Check all text, including
            # its order, independently from the colored areas and grid lines.
            for p in (original, page):
                assert p.get_text().replace("\n", "") == expected, (kind, p.get_text(), expected)
            assert styles(original) == styles(page), kind
            characters += len(expected)
            assert not page.get_images()
            draws = page.get_drawings()
            lines = [d for d in draws if d["type"] == "s"]
            assert lines and all(tuple(round(v*255) for v in d["color"]) ==
                                 tuple(round(v*255) for v in rgb(BODY)) and d["width"] == 1 for d in lines)
            # This Writer build emits two /Artifact passes of the cell
            # backgrounds, both before the first glyph. Verify each pass.
            paints = [d for d in draws if d["type"] == "f"]
            first_text = min(t["seqno"] for t in page.get_texttrace())
            assert all(p["seqno"] < first_text and p["fill_opacity"] == 1 for p in paints)
            fills = paints[:len(paints)//2]
            assert [{k: v for k, v in d.items() if k != "seqno"} for d in fills] == [
                {k: v for k, v in d.items() if k != "seqno"} for d in paints[len(fills):]]
            assert len(fills) == sum(fill is not None for *_, fill in cells)
            reference = original.get_pixmap(dpi=300)
            actual = page.get_pixmap(dpi=300)
            for r, c, box, label, fill in cells:
                x, y, right, bottom = box
                if label:
                    labels += 1
                if fill is None:
                    continue
                shaded += 1
                center = ((x+right)/2, (y+bottom)/2)
                paint, = [d for d in fills if d["rect"].contains(center)]
                assert tuple(round(v*255) for v in paint["fill"]) == tuple(round(v*255) for v in rgb(fill))
                assert abs(paint["rect"].width - (right-x)) < .4
                # Retain all colored slots, including a vertical continuation.
                for top in range(int(y), int(bottom), 20):
                    point = right - 20, min(top+10, bottom-10)
                    assert pixel(reference, *point) == pixel(actual, *point), (kind, r, c, point)
    return dict(pages=len(cases), labels=labels, characters=characters, colored_anchors=shaded)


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
    from test_pdf_word_cell_styles import CASES, UNSAFE, EDIT, NARROW, fixture

    args.evidence.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="word-grid-", dir=args.evidence.resolve()))
    print(root, flush=True)
    source, negative, changed = root/"tables.pdf", root/"unsafe.pdf", root/"reference.pdf"
    fixture(source)
    fixture(negative, UNSAFE)
    fixture(changed, edited=True)
    narrow = root/"narrow.pdf"
    fixture(narrow, NARROW)
    inputs = {p.name: digest(p) for p in (source, negative, changed, narrow)}
    report = {"inputs": inputs, "negative_pages": len(UNSAFE)}
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("PYTHONHOME", "PYTHONPATH", "TCLLIBPATH")}
    env.update(APPDATA=str(root/"appdata"), LOCALAPPDATA=str(root/"local"), HOME=str(root))

    def export(package, path, label):
        cli = package == Path("-")
        command = ([sys.executable, "-m", "officertools", "--tool-exe", "PDF转Word"] if cli
                   else [str(package/"tools"/"PDF"/"PDF转Word.exe")])
        runtime = dict(env, PYTHONPATH=os.pathsep.join(sys.path)) if cli else env
        out = root/label
        message = _execute([*command, "--run", "file="+str(path), "--out="+str(out)], root, label, runtime)
        if label == "current":
            assert f"已保留 {len(CASES)} 个可编辑表格" in message, message
        elif label == "unsafe":
            assert "个可编辑表格的底色" not in message, message
        if not cli:
            report[label+"_sha256"] = digest(package/"办公工具箱.exe")
        return out/(path.stem+".docx")

    rejected = Document(export(args.package, negative, "unsafe"))
    assert len(rejected.tables) == len(UNSAFE)
    assert all("w:shd" not in table._tbl.xml for table in rejected.tables)
    if args.previous:
        old = Document(export(args.previous, source, "previous"))
        assert len(old.tables) == len(CASES)
        assert all("w:shd" not in table._tbl.xml for table in old.tables)
        report["previous_header_duplicates"] = sum(bool(p.text) for s in old.sections for p in s.header.paragraphs)
        assert report["previous_header_duplicates"] > 0
        baseline = Document(export(args.previous, negative, "previous-unsafe"))
        assert [t._tbl.xml for t in rejected.tables] == [t._tbl.xml for t in baseline.tables]
    current = export(args.package, source, "current")
    doc = inspect_tables(current, CASES)
    for table in doc.tables:
        cell = table.cell(1, 1)
        cell.paragraphs[0].runs[0].text = "9001"
        cell._tc.tcPr.find(qn("w:shd")).set(qn("w:fill"), f"{EDIT:06X}")
    edited = current.with_stem("changed")
    doc.save(edited)
    inspect_tables(edited, CASES, True)
    job = Job("office-convert", {}, current.parent)
    for key, path, ref in (("roundtrip", current, source), ("edited", edited, changed)):
        pdf = convert_office_file(job, path, "pdf", path.with_suffix(".pdf"))
        report[key] = check_render(ref, pdf, CASES, path == edited)
        print(key, report[key], flush=True)
    small = export(args.package, narrow, "narrow")
    back = convert_office_file(job, small, "pdf", small.with_suffix(".pdf"))
    with fitz.open(narrow) as src, fitz.open(back) as dst:
        assert len(src) == len(dst) == len(NARROW)
        for width, original, page in zip(NARROW, src, dst):
            expected = [v for i in range(3) for v in (f"Sale{i}", "X" if width < 32 else "RULE", "EUR")]
            for p in (original, page):
                assert p.get_text().split() == expected, (width, p.get_text(), expected)
            rules = sorted(d["rect"].x0 for d in page.get_drawings()
                           if d["type"] == "s" and d["rect"].width == 0)
            assert len(rules) == 4 and rules[2]-rules[1] == width
            middle = [w for w in page.get_text("words") if w[4] == expected[1]]
            assert len(middle) == 3 and all(rules[1]+.5 <= w[0] < w[2] <= rules[2]-.5 for w in middle)
    report["narrow_columns_pt"] = NARROW
    assert inputs == {p.name: digest(p) for p in (source, negative, changed, narrow)}
    (root/"results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("PASS", flush=True)


if __name__ == "__main__":
    main()
