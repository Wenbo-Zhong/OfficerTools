"""Observe DOCX page dimensions before PDF export, without changing the model.

Run this independent diagnostic on Windows. It does not patch any inputs,
export settings or acceptance checks in the vertical text round-trip.
"""
import argparse
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from uuid import uuid4
import xml.etree.ElementTree as ET
import zipfile


FILTERS = ("Office Open XML Text", "MS Word 2007 XML")
TWIPS = (9952, 9953, 9954, 9955, 9978, 9999, 10000, 10001, 10002, 10003, 10004)


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def probe_models(root):
    """Run with the component's bundled interpreter and an isolated local pipe."""
    import uno
    from com.sun.star.beans import PropertyValue
    from com.sun.star.connection import NoConnectException

    def props(**options):
        return tuple(PropertyValue(name, 0, value, 0) for name, value in options.items())

    name = "paper_"+uuid4().hex
    pipe = f"pipe,name={name};urp;StarOffice.ComponentContext"
    command = [str(Path(sys.executable).with_name("soffice.exe")),
               "-env:UserInstallation="+(root/"profile").as_uri(),
               "--headless", "--nologo", "--nodefault", "--norestore", "--nofirststartwizard",
               "--accept="+pipe]
    with subprocess.Popen(command, cwd=root, creationflags=subprocess.CREATE_NO_WINDOW) as proc:
        desktop = None
        try:
            local = uno.getComponentContext()
            resolver = local.ServiceManager.createInstanceWithContext("com.sun.star.bridge.UnoUrlResolver", local)
            for _ in range(300):
                try:
                    context = resolver.resolve("uno:"+pipe)
                    break
                except NoConnectException:
                    if proc.poll() is not None:
                        raise RuntimeError(f"Listener exit {proc.returncode}")
                    time.sleep(.1)
            else:
                raise TimeoutError("Private office pipe did not start")
            services = context.ServiceManager
            desktop = services.createInstanceWithContext("com.sun.star.frame.Desktop", context)
            filters = services.createInstanceWithContext("com.sun.star.document.FilterFactory", context)
            save(root/"filters.json", {
                key: {p.Name: p.Value for p in filters.getByName(key)
                      if p.Name in ("Type", "FilterService", "DocumentService")} for key in FILTERS})
            results = []
            for item in json.loads((root/"cases.json").read_text(encoding="utf-8")):
                path = root/item["input"]
                options = dict(Hidden=True, ReadOnly=True, MacroExecutionMode=0, UpdateDocMode=0)
                if item["filter"]:
                    options["FilterName"] = item["filter"]
                doc = desktop.loadComponentFromURL(path.as_uri(), "_blank", 0, props(**options))
                try:
                    style_name = doc.CurrentController.ViewCursor.PageStyleName
                    style = doc.StyleFamilies.getByName("PageStyles").getByName(style_name)
                    model = dict(name=item["name"], style=style_name, mm100=[style.Width, style.Height],
                                 pages=doc.CurrentController.PageCount,
                                 imported_by=next(p.Value for p in doc.getArgs() if p.Name == "FilterName"))
                    print(json.dumps(model), flush=True)
                    results.append(model)
                    # Persist the read-only observation before any export.
                    save(root/"models.json", results)
                    target = root/(item["name"]+".pdf")
                    doc.storeToURL(target.as_uri(), props(FilterName="writer_pdf_Export", Overwrite=False))
                    assert model["mm100"] == [style.Width, style.Height]
                finally:
                    doc.close(True)
        finally:
            if desktop is not None:
                desktop.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.terminate()


def source_size(path):
    def as_twips(value):
        return Decimal(value[:-2])*20 if value.endswith("pt") else int(value)

    with zipfile.ZipFile(path) as archive:
        xml = ET.fromstring(archive.read("word/document.xml"))
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    sizes = [tuple(as_twips(node.get(ns+axis)) for axis in ("w", "h")) for node in xml.iter(ns+"pgSz")]
    assert len(set(sizes)) == 1
    return list(sizes[0])


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_cases(root, env):
    from docx import Document
    from docx.oxml.ns import qn
    from docx.shared import Twips
    from tools.candidate_dicom import _execute
    from test_pdf_vertical_overlap import fixture
    cases = []

    def register(name, path, size, filter_name=None):
        assert source_size(path) == size
        cases.append(dict(name=name, input=str(path.relative_to(root)), filter=filter_name,
                          twips=size, sha256=digest(path)))

    source = root/"vertical.pdf"
    fixture(source, side=500)
    for flag in ("0", "1"):
        name = "vertical-"+flag
        out = root/name
        args = [sys.executable, "-m", "officertools", "--tool-exe", "PDF转Word", "--run",
                "file="+str(source), "word-mode=positioned", "extended-edit="+flag,
                "dpi=144", "--out="+str(out)]
        _execute(args, root, name, dict(env, PYTHONPATH=os.pathsep.join(sys.path)))
        register(name, out/"vertical.docx", [10000, 10000])
    for w, h in [(10000, 10000), (9978, 9978), (14000, 10000), (14000, 14000),
                 *((width, 14000) for width in TWIPS)]:
        name = f"paper-{w}-{h}"
        doc = Document()
        doc.sections[0].page_width = Twips(w)
        doc.sections[0].page_height = Twips(h)
        doc.add_paragraph("Synthetic page-size control")
        path = root/(name+".docx")
        doc.save(path)
        register(name, path, [w, h])
        if w == h == 10000:
            for i, filter_name in enumerate(FILTERS):
                register("explicit-"+str(i), path, [w, h], filter_name)
    # Independent control using the equivalent positive universal measure.
    doc = Document()
    for attr in ("w:w", "w:h"):
        doc.sections[0]._sectPr.pgSz.set(qn(attr), "500pt")
    doc.add_paragraph("Synthetic page-size control")
    path = root/"points.docx"
    doc.save(path)
    register("points", path, [10000, 10000])
    return cases


def check(root, cases):
    import fitz
    source = root/"vertical.pdf"
    with fitz.open(source) as original:
        assert len(original) == 6 and all(page.rect == fitz.Rect(0, 0, 500, 500) for page in original)
        original_pixels = list(original[0].get_pixmap(dpi=300).irect)[2:]
        save(root/"source.json", dict(sha256=digest(source), pages=len(original),
                                      points=[500, 500], pixels=original_pixels))
    models = json.loads((root/"models.json").read_text(encoding="utf-8"))
    assert len(models) == len(cases)
    report = []
    for item, model in zip(cases, models):
        assert digest(root/item["input"]) == item["sha256"]
        assert model["name"] == item["name"]
        if item["filter"]:
            assert model["imported_by"] == item["filter"]
        raw = [(num*127+36)//72 for num in item["twips"]]
        # Test only the isolated neighbourhood of the 176 mm paper-table
        # entry. The 700 pt control is outside every nearby snapping range.
        predicted = [17600 if abs(n-17600) < 44 else n for n in raw]
        with fitz.open(root/(item["name"]+".pdf")) as pdf:
            assert len(pdf) == model["pages"]
            assert len(pdf) == (6 if item["name"].startswith("vertical-") else 1)
            size = [pdf[0].rect.width, pdf[0].rect.height]
            assert all(page.rect == pdf[0].rect for page in pdf)
            pixels = list(pdf[0].get_pixmap(dpi=300).irect)[2:]
        report.append(dict(**item, model=model, input_mm100=raw, predicted_mm100=predicted,
                           exported_points=size, pixels=pixels))
    save(root/"results.json", report)
    for row in report:
        observed = row["model"]["mm100"]
        assert observed == row["predicted_mm100"], row
        assert all(abs(value*72/2540-pt) < .03 for value, pt in zip(observed, row["exported_points"])), row
    print(f"Verified {len(report)} import observations. This does not certify 500 pt canvas equality.")


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--read-models":
        probe_models(Path(sys.argv[2]).resolve())
        return
    from officertools.engine.office import _soffice
    from tools.candidate_dicom import _execute
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args()
    if not __debug__ or sys.platform != "win32" or not _soffice():
        parser.error("Use Windows Python without -O and an installed conversion component.")
    program = Path(_soffice()).parent
    if not (program/"python.exe").is_file():
        parser.error("The installed component needs its bundled Python.")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"tests"))
    args.evidence.mkdir(exist_ok=True, parents=True)
    root = Path(tempfile.mkdtemp(dir=args.evidence.resolve(), prefix="paper-"))
    print(root, flush=True)
    env = {key: val for key, val in os.environ.items() if key.upper() not in ("PYTHONPATH", "PYTHONHOME")}
    env.update(APPDATA=str(root/"appdata"), LOCALAPPDATA=str(root/"local"), HOME=str(root),
               TEMP=str(root), TMP=str(root), PYTHONDONTWRITEBYTECODE="1")
    versions = (program/"version.ini").read_text(encoding="utf-8").splitlines()
    save(root/"runtime.json", dict(build=next(v[8:] for v in versions if v.startswith("buildid=")),
                                   launcher_sha256=digest(program/"soffice.exe")))
    cases = build_cases(root, env)
    save(root/"cases.json", cases)
    command = [str(program/"python.exe"), "-B", "-u", str(Path(__file__).resolve()), "--read-models", str(root)]
    _execute(command, root, "read-models", env)
    check(root, cases)


if __name__ == "__main__":
    main()
