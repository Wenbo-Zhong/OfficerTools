"""Check axial Alpha-mask coverage and edits through both PDF commands."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import fitz

from officertools.engine.common import Job
from officertools.engine.office import convert_office_file
from .candidate_dicom import _execute
from .verify_pdf_gray_masks import edit_shapes
from .verify_pdf_multiply_knockout import digest
from .verify_pdf_path_masks import contents
from .verify_pdf_enhanced import recolor, check_pages, check_edit_points


def check_holes(original, edited):
    """Edited paint must not leak outside the support or into clip holes."""
    with fitz.open(original) as before, fitz.open(edited) as after:
        for index, x, y in ((0, 160, 150), (1, 160, 150), (2, 160, 150), (3, 80, 90),
                            (5, 24, 150), (6, 85, 150), (12, 70, 150), (13, 135, 150), (14, 165, 150)):
            for document in (before, after):
                pixel = document[index].get_pixmap(dpi=144).pixel(2*x, 2*y)
                assert pixel == (0, 255, 0), (index, x, y, pixel)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path, help="Extracted package or - for the source CLI")
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--pdftoppm", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__ or sys.platform != "win32":
        parser.error("Use Windows Python without -O")
    for package in (args.previous, args.package):
        if package and package != Path("-") and args.evidence.resolve().is_relative_to(package.resolve()):
            parser.error("Keep evidence outside the packages")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
    from test_pdf_alpha_shading import fixture, CASES as cases, FALLBACK as rejected, EXPECTED
    args.evidence.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="alpha-shading-", dir=args.evidence.resolve()))
    print(root, flush=True)
    source, negative, changed = root/"original.pdf", root/"negative.pdf", root/"magenta.pdf"
    fixture(source, cases)
    fixture(negative, rejected)
    recolor(source, changed, False)
    inputs = {p.name: digest(p) for p in (source, negative, changed)}
    references = {}
    for ref in (source, changed):
        subprocess.run([args.pdftoppm, "-r", "144", "-png", ref, root/ref.stem], check=True, timeout=60)
        references[ref] = sorted(root.glob(ref.stem+"-*.png"))
        assert len(references[ref]) == len(cases)
    report = {"case": "alpha-shading", "inputs": inputs, "pdftoppm_sha256": digest(args.pdftoppm)}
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
                assert "软蒙版" in message, message
                result[label] = contents(original, pages)
        if args.previous:
            assert result["previous"] == result["default"]
        current, message = export(args.package, source, "extended", True)
        edited = current.with_stem("edited")
        assert "透明图片" not in message, message
        assert f"蒙版合成后的可见区域已导出为 {sum(map(len, EXPECTED))} 个可编辑图形。" in message, message
        result["editable"] = edit_shapes(current, edited, EXPECTED)
        job = Job("office-convert", {}, current.parent)
        for label, path, ref, title in (("roundtrip", current, source, "Editable title"),
                                        ("edited", edited, changed, "title Editable")):
            pdf = convert_office_file(job, path, "pdf", path.with_suffix(".pdf"))
            result[label] = check_pages("overlap", cases, ref, references[ref], pdf, title)
        check_holes(current.with_suffix(".pdf"), edited.with_suffix(".pdf"))
        check_edit_points("overlap", current.with_suffix(".pdf"), edited.with_suffix(".pdf"))
    assert inputs == {p.name: digest(p) for p in (source, negative, changed)}
    (root/"results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("PASS", flush=True)


if __name__ == "__main__":
    main()
