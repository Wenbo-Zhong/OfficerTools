"""Check native shapes, local fallbacks and actual Office edits through both PDF commands."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import fitz
from PIL import Image

from officertools.engine.common import Job
from officertools.engine.office import convert_office_file
from officertools.engine.pdf_blend import SUPPORTED_MODES
from .candidate_dicom import _execute
from .verify_pdf_gray_masks import edit_shapes
from .verify_pdf_multiply_knockout import digest, inspect_package, region
from .verify_pdf_path_masks import compare, contents
from .verify_pdf_stacked_masks import compare as compare_ramp, edit_gradients


def samples(kind):
    if kind == "overlap":
        from test_pdf_overlap_masks import fixture, CASES, REJECT
        return fixture, CASES, REJECT
    if kind == "ramps":
        from test_pdf_multi_ramps import fixture, CASES, FALLBACK
        return fixture, CASES, FALLBACK
    from test_pdf_knockout_paths import fixture, CASES, FALLBACK, TRAPEZOID, SLOPE
    if kind == "blends":
        assert len(SUPPORTED_MODES) == 15
        cases = [(TRAPEZOID, SLOPE, "/Normal", "/"+mode, alpha, second)
                 for mode in SUPPORTED_MODES for alpha, second in ((1, .5), (.6, .75))]
        return fixture, cases, FALLBACK
    return fixture, CASES, FALLBACK


def recolor(source, target, group):
    """Build an independent edited PDF reference, retaining the PDF mask or group."""
    with fitz.open(source) as doc:
        for page in doc:
            if group:
                stream, = (xref for xref, name, *_ in page.get_xobjects() if name == "G")
            else:
                stream, = page.get_contents()
            data = doc.xref_stream(stream)
            assert data.count(b"1 0 0 rg") == 1
            doc.update_stream(stream, data.replace(b"1 0 0 rg", b"1 0 1 rg"))
        # Synthetic input omits a trailer ID. Avoid introducing a random one.
        doc.save(target, no_new_id=True)


def edit_document(kind, original, edited, pages, message):
    assert "透明图片" not in message, message
    if kind == "overlap":
        from test_pdf_overlap_masks import EXPECTED
        assert len(EXPECTED) == pages
        assert f"蒙版合成后的可见区域已导出为 {sum(map(len, EXPECTED))} 个可编辑图形。" in message, message
        return edit_shapes(original, edited, EXPECTED)
    if kind == "ramps":
        assert f"蒙版合成后的可见区域已导出为 {pages} 个可编辑图形。" in message, message
        result = edit_gradients(original, pages, edited)
        assert result["stops"] == [256]*pages
        return result
    assert "交叠后的色块" in message, message
    return inspect_package(original, edited, pages=pages)


def check_pages(kind, cases, source, references, converted, title):
    checks = []
    with fitz.open(source) as original, fitz.open(converted) as output:
        assert len(original) == len(output) == len(references) == len(cases)
        for index, reference in enumerate(references):
            assert title in " ".join(output[index].get_text().split())
            after = region(output[index])
            with Image.open(reference) as image:
                a, b = region(original[index]), image.convert("RGB").crop((30, 150, 420, 460))
                if kind == "ramps":
                    path = cases[index].get("path")
                    checks.append(dict(mupdf=compare_ramp(a, after, path), poppler=compare_ramp(b, after, path)))
                else:
                    checks.append(dict(mupdf=compare(a, after), poppler=compare(b, after)))
            print(converted.name, index+1, checks[-1], flush=True)
    return checks


def check_edit_points(kind, original, edited):
    if kind == "ramps":
        points = (((90, 150), True), ((260, 154), True), ((5, 80), False))
    elif kind == "overlap":
        points = (((42, 150), True), ((5, 80), False))
    else:
        # The knockout and the blue-only region must not reveal the red paint.
        points = (((50, 250), True), ((170, 150), False), ((320, 80), False), ((50, 70), False))
    with fitz.open(original) as before, fitz.open(edited) as after:
        assert len(before) == len(after)
        for i in range(len(before)):
            a, b = region(before[i]), region(after[i])
            for point, modified in points:
                delta = max(abs(x-y) for x, y in zip(a.getpixel(point), b.getpixel(point)))
                assert delta >= 60 if modified else delta <= 1, (i, point, delta)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path, help="Extracted package or - for the source CLI")
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--case", choices=("overlap", "ramps", "knockout", "blends"), required=True)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--pdftoppm", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__ or sys.platform != "win32":
        parser.error("Use Windows Python without -O")
    for package in (args.previous, args.package):
        if package and package != Path("-") and args.evidence.resolve().is_relative_to(package.resolve()):
            parser.error("Keep evidence outside the packages")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
    fixture, cases, rejected = samples(args.case)
    group = args.case in ("knockout", "blends")
    args.evidence.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix=args.case+"-", dir=args.evidence.resolve()))
    print(root, flush=True)
    source, negative, changed = root/"original.pdf", root/"negative.pdf", root/"magenta.pdf"
    fixture(source, cases)
    fixture(negative, rejected)
    recolor(source, changed, group)
    inputs = {p.name: digest(p) for p in (source, negative, changed)}
    references = {}
    for ref in (source, changed):
        subprocess.run([args.pdftoppm, "-r", "144", "-png", ref, root/ref.stem], check=True, timeout=60)
        references[ref] = sorted(root.glob(ref.stem+"-*.png"))
        assert len(references[ref]) == len(cases)
    report = {"case": args.case, "inputs": inputs, "pdftoppm_sha256": digest(args.pdftoppm)}
    if group:
        report["cases"] = [case[2:] for case in cases]
    for label, package in (("previous", args.previous), ("current", args.package)):
        if package and package != Path("-"):
            report[label+"_sha256"] = digest(package/"办公工具箱.exe")
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("PYTHONHOME", "PYTHONPATH", "TCLLIBPATH")}
    env.update(APPDATA=str(root/"appdata"), LOCALAPPDATA=str(root/"local"), HOME=str(root))
    for suffix, name, mode in (("docx", "PDF转Word", "word-mode=positioned"),
                               ("pptx", "PDF转PowerPoint", "ppt-mode=editable")):
        def export(package, path, label, extended=False):
            cli = package == Path("-")
            command = ([sys.executable, "-m", "officertools", "--tool-exe", name] if cli
                       else [str(package/"tools"/"PDF"/(name+".exe"))])
            out = root/(suffix+"-"+label)
            runtime = dict(env, PYTHONPATH=os.pathsep.join(sys.path)) if cli else env
            options = ["extended-edit=1"] if extended else []
            text = _execute([*command, "--run", "file="+str(path), mode, "dpi=144",
                             *options, "--out="+str(out)], root, out.name, runtime)
            return out/(path.stem+"."+suffix), text

        result = report[suffix] = {}
        for label, package, path, pages in (("previous", args.previous, source, len(cases)),
                                           ("default", args.package, source, len(cases)),
                                           ("fallback", args.package, negative, len(rejected))):
            if package:
                original, message = export(package, path, label, path == negative)
                assert ("透明度组" if group else "软蒙版") in message, message
                result[label] = contents(original, pages)
        if args.previous:
            assert result["previous"] == result["default"]
        current, message = export(args.package, source, "extended", True)
        edited = current.with_stem("edited")
        result["editable"] = edit_document(args.case, current, edited, len(cases), message)
        job = Job("office-convert", {}, current.parent)
        for label, path, ref, title in (("roundtrip", current, source, "Editable title"),
                                        ("edited", edited, changed, "title Editable")):
            pdf = convert_office_file(job, path, "pdf", path.with_suffix(".pdf"))
            result[label] = check_pages(args.case, cases, ref, references[ref], pdf, title)
        check_edit_points(args.case, current.with_suffix(".pdf"), edited.with_suffix(".pdf"))
    assert inputs == {p.name: digest(p) for p in (source, negative, changed)}
    (root/"results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("PASS", flush=True)


if __name__ == "__main__":
    main()
