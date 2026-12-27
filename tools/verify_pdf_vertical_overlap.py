"""Synthetic positioned Word CLI check, with a real editable round-trip."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import zipfile

import fitz
from lxml import etree
from PIL import Image, ImageChops, ImageFilter, ImageStat

from officertools.engine.common import Job
from officertools.engine.office import convert_office_file
from .candidate_dicom import _execute


def pixels(before, after):
    def image(page):
        pix = page.get_pixmap(dpi=300)
        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)

    def outside(a, b):
        return ImageChops.add(ImageChops.subtract(a, b.filter(ImageFilter.MaxFilter(3))),
                              ImageChops.subtract(b.filter(ImageFilter.MinFilter(3)), a))

    a, b = image(before), image(after)
    bounds = ImageChops.difference(a, Image.new("RGB", a.size, "white")).getbbox()
    assert bounds and a.size == b.size
    a, b = a.crop(bounds), b.crop(bounds)
    shifted = max(ImageStat.Stat(ImageChops.lighter(outside(a, b), outside(b, a))).mean)
    raw = max(ImageStat.Stat(ImageChops.difference(a, b)).mean)
    assert shifted < 1.5 and raw < 6, (before.number, raw, shifted)
    return dict(mean=raw, one_pixel=shifted)


def contents(path, modified=None, *, twips=None):
    with zipfile.ZipFile(path) as archive:
        root = etree.fromstring(archive.read("word/document.xml"))
        if twips is not None:
            paper = root.findall(".//{*}pgSz")
            assert len(paper) == 6 and all(
                node.get("{"+root.nsmap["w"]+"}"+key) == str(twips)
                for node in paper for key in ("w", "h"))
        stats = dict(media=sum(n.startswith("word/media/") for n in archive.namelist()),
                     pictures=len(root.findall(".//{*}pic")),
                     boxes=len(root.findall(".//{*}txbxContent")),
                     hidden=len(root.findall(".//{*}vanish")))
        if modified:
            # Edit a real, already embedded character. Reopening must show
            # the new character at the old position without changing the rest.
            assert not stats["media"] and not stats["hidden"]
            field = next(node for box in root.findall(".//{*}txbxContent")
                         if len(box.findall(".//{*}t")) == 1
                         for node in box.findall(".//{*}t") if node.text == "文")
            field.text = "字"
            with zipfile.ZipFile(modified, "x", zipfile.ZIP_DEFLATED) as output:
                for name in archive.namelist():
                    output.writestr(name, etree.tostring(root, encoding="UTF-8", xml_declaration=True)
                                    if name == "word/document.xml" else archive.read(name))
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path, help="Extracted Windows package or - for source CLI")
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--diagnose-500", action="store_true",
                        help="Run the same strict test on 500 pt paper, including the canvas size check")
    args = parser.parse_args()
    if not __debug__ or sys.platform != "win32":
        parser.error("Use Windows Python without -O")
    if args.package != Path("-") and args.evidence.resolve().is_relative_to(args.package.resolve()):
        parser.error("Keep evidence outside the package")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"tests"))
    from test_pdf_vertical import PdfVerticalTests
    from test_pdf_vertical_overlap import CASES, fixture
    args.evidence.mkdir(exist_ok=True, parents=True)
    prefix = "vertical-500pt-" if args.diagnose_500 else "vertical-176mm-"
    work = Path(tempfile.mkdtemp(prefix=prefix, dir=args.evidence.resolve()))
    print(work, flush=True)
    source, bad = work/"columns.pdf", work/"reject.pdf"
    twips = 10000 if args.diagnose_500 else 9978
    fixture(source, side=twips/20)
    fixture(bad, negative=True)
    inputs = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (source, bad)}
    cli = args.package == Path("-")
    command = ([sys.executable, "-m", "officertools", "--tool-exe", "PDF转Word"] if cli
               else [str(args.package/"tools"/"PDF"/"PDF转Word.exe")])
    env = {k: v for k, v in os.environ.items() if k.upper() not in (
        "PYTHONHOME", "PYTHONPATH", "TCLLIBPATH")}
    env.update(APPDATA=str(work/"appdata"), LOCALAPPDATA=str(work/"local"), HOME=str(work))
    if cli:
        env["PYTHONPATH"] = os.pathsep.join(sys.path)

    def export(path, extended):
        out = work/(path.stem+("-extended" if extended else "-default"))
        _execute([*command, "--run", "file="+str(path), "word-mode=positioned", "dpi=144",
                  *(["extended-edit=1"] if extended else []), "--out="+str(out)], work, out.name, env)
        return out/(path.stem+".docx")

    default = export(source, False)
    extended = export(source, True)
    edited = work/"edited.docx"
    report = dict(inputs=inputs, twips=twips, default=contents(default, twips=twips),
                  extended=contents(extended, edited, twips=twips),
                  rejected_default=contents(export(bad, False)), rejected_extended=contents(export(bad, True)))
    print(report, flush=True)
    assert report["default"]["pictures"] == report["default"]["hidden"] == 6
    assert report["extended"] == dict(media=0, pictures=0, boxes=50, hidden=0)
    assert report["rejected_default"] == report["rejected_extended"]
    job = Job("office-convert", {}, work)
    pdfs = [convert_office_file(job, p, "pdf", p.with_suffix(".pdf")) for p in (default, extended, edited)]
    trace = PdfVerticalTests.trace_chars
    report["pages"] = []
    changes = 0
    with fitz.open(source) as original, fitz.open(pdfs[0]) as old, fitz.open(pdfs[1]) as new, \
            fitz.open(pdfs[2]) as changed:
        assert len(original) == len(old) == len(new) == len(changed) == len(CASES)
        dimensions = {label: dict(points=list(doc[0].rect), pixels=list((doc[0].rect*fitz.Matrix(300/72, 300/72)).irect))
                      for label, doc in (("source", original), ("default", old), ("extended", new), ("edited", changed))}
        (work/"dimensions.json").write_text(json.dumps(dimensions, indent=2), encoding="utf-8")
        print(dimensions, flush=True)
        for n, (lines, spacing) in enumerate(CASES):
            assert old[n].rect == new[n].rect == changed[n].rect
            expected = "".join(text for _, text in lines)
            before, after, alt = trace(original[n]), trace(new[n]), trace(changed[n])
            assert "".join(c for c, _ in before) == "".join(c for c, _ in after) == expected
            old_text = "".join(c for c, _ in trace(old[n]))
            assert old_text == ("" if spacing else "".join(t for _, t in reversed(lines)))
            delta = max(math.dist(a, b) for (_, a), (_, b) in zip(before, after))
            assert delta < .4 and len(alt) == len(after)
            for (a, p), (b, q) in zip(after, alt):
                assert math.dist(p, q) < .4
                if a != b:
                    assert spacing and (a, b) == ("文", "字")
                    assert new[n].get_pixmap(dpi=144).digest != changed[n].get_pixmap(dpi=144).digest
                    changes += 1
            details = dict(page=n+1, text=expected, previous=old_text, origin=delta,
                           paper=list(new[n].rect), **pixels(original[n], new[n]))
            report["pages"].append(details)
            print(details, flush=True)
    assert changes == 1
    assert inputs == {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (source, bad)}
    report["changed_glyphs"] = changes
    (work/"results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("PASS", flush=True)


if __name__ == "__main__":
    main()
