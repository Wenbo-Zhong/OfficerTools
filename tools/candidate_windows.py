"""Run synthetic acceptance tests against the unmodified Windows launchers.

Run from the source tree with python -m tools.candidate_windows --help.
Nothing is installed. Each run uses a fresh evidence directory.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path, PureWindowsPath
import shutil
import sys
import tempfile
import wave
import xml.etree.ElementTree as ET
import zipfile

import fitz
from PIL import Image

from officertools.catalog import BY_ID
from . import candidate_chm, candidate_dicom


TOOLS = {"watermark": "pdf-remove-watermark", "chm": "chm-to-pdf",
         "photo": "dup-photos", "psk": "slideshow", "dicom": "dicom-preview"}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def hashes(root):
    return {p.relative_to(root).as_posix(): digest(p) for p in sorted(root.rglob("*")) if p.is_file()}


def make_psk(path, complete):
    root = ET.Element("PhotoSlideshow")
    configs = ET.SubElement(root, "Configs")
    for field, value in (("DisplayInterval", "1"), ("ProgressStep", "3"),
                         ("ProgressInterval", "30"), ("MusicLoop", "-1")):
        ET.SubElement(configs, field).text = value
    if complete:
        ET.SubElement(configs, "ExactTiming").text = "-1"
    images = ET.SubElement(root, "Images")
    for effect in ("Slide A", "Slide B"):
        ref = r"C:\Synthetic\透明.png"
        ET.SubElement(images, "Image", NewImage=ref, NewImageName=ref).text = effect
    music = ET.SubElement(root, "Musics")
    ET.SubElement(music, "Music", NewMusicName="missing.wav").text = "甲/轨道.wav"
    ET.SubElement(music, "Music", NewMusicName="乙/轨道.wav").text = "乙/轨道.wav"
    data = io.BytesIO()
    Image.new("RGBA", (80, 60), (120, 80, 40, 128)).save(data, "PNG")
    with zipfile.ZipFile(path, "x") as project:
        project.writestr("photo_slideshow.xml", ET.tostring(root, encoding="utf-8"))
        project.writestr("透明.png", data.getvalue())
        for name, frames in (("甲", 800), ("乙", 1600)):
            data = io.BytesIO()
            with wave.open(data, "wb") as silence:
                silence.setparams((1, 2, 8000, 0, "NONE", ""))
                silence.writeframes(bytes(2 * frames))
            project.writestr(name + "/轨道.wav", data.getvalue())


def make_inputs(case, src):
    if case == "watermark":
        # Same synthetic streams as the source suite, with a second Form placement.
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
        try:
            from test_watermark_matching import stream_fixture
        finally:
            sys.path.pop(0)
        stream_fixture(src / "marks.pdf", masks=True, repeat_form=True)
        with fitz.open(src / "marks.pdf") as original, fitz.open() as many:
            for _ in range(100):
                many.insert_pdf(original)
            many.save(src / "cancel.pdf")
        # Odd dimensions exercise padding. Share the same image between
        # pages so accidentally replacing the document-wide xref is visible.
        image = Image.new("RGB", (201, 149), "white")
        image.paste("red", (60, 52, 71, 60))
        image.paste((38, 54, 107), (12, 14, 26, 81))
        data = io.BytesIO()
        image.save(data, "PNG")
        with fitz.open() as scan:
            first = scan.new_page(width=201, height=149)
            xref = first.insert_image(first.rect, stream=data.getvalue())
            first.insert_text((20, 125), "Retain text")
            second = scan.new_page(width=201, height=149)
            second.insert_image(second.rect, xref=xref)
            scan.save(src / "scan.pdf")
    elif case == "chm":
        candidate_chm.make_chm(src / "book.chm")
    elif case == "dicom":
        candidate_dicom.make_rgb(src / "rgb.dcm")
    elif case == "photo":
        photos = src / "photos"
        photos.mkdir()
        for name, size, value in (("A", (240, 260), 100), ("B", (315, 210), 110),
                                  ("C", (240, 260), 120)):
            Image.new("RGB", size, (value,) * 3).save(photos / (name + ".png"))
    elif case == "psk":
        make_psk(src / "sample.psk", True)
        make_psk(src / "partial.psk", False)


def check_psk(folder):
    imported = folder / "sample-导入"
    project = json.loads((imported / "project.json").read_text("utf-8"))
    settings = project["settings"]
    keys = ("transition-timing", "transition-step", "transition-delay", "transition-exact")
    assert [settings[k] for k in keys] == ["step", "3", "30", "1"]
    assert len(project["files"]) == len(project["music"]) == 2
    with zipfile.ZipFile(folder / "inputs/sample.psk") as src:
        tracks = [src.read(name + "/轨道.wav") for name in ("甲", "乙")]
    assert [(imported / name).read_bytes() for name in project["music"]] == tracks
    with zipfile.ZipFile(folder / "exported.psk") as exported:
        xml = ET.fromstring(exported.read("photo_slideshow.xml"))
        nodes = xml.findall("Musics/Music")
        assert len(nodes) == 2
        for node, track in zip(nodes, tracks):
            assert node.text == node.get("NewMusicName")
            assert exported.read(PureWindowsPath(node.text).name) == track
        slides = xml.findall("Images/Image")
        assert [s.text for s in slides] == ["Slide A", "Slide B"]
        for slide in slides:
            raw = exported.read(PureWindowsPath(slide.get("NewImageName")).name)
            with Image.open(io.BytesIO(raw)) as picture:
                assert picture.convert("RGBA").getpixel((0, 0)) == (120, 80, 40, 128)
    with zipfile.ZipFile(folder / "timed.psk") as exported:
        xml = ET.fromstring(exported.read("photo_slideshow.xml"))
        clock = ("ProgressStep", "ProgressInterval", "ExactTiming")
        assert [xml.findtext("Configs/" + k) for k in clock] == ["7", "51", "0"]
    reopened = folder / "timed-导入"
    timed = json.loads((reopened / "project.json").read_text("utf-8"))
    assert [timed["settings"][k] for k in keys] == ["step", "7", "51", "0"]
    assert len(timed["files"]) == 2
    assert [(reopened / name).read_bytes() for name in timed["music"]] == tracks
    return {"step": {k: settings[k] for k in keys}, "slides": 2, "silent_tracks": 2,
            "reopened_step": {k: timed["settings"][k] for k in keys}}


def check_repair(src, out):
    preview, = out.glob("*.png")
    repaired, = out.glob("*.pdf")
    with fitz.open(src) as before, fitz.open(repaired) as after, Image.open(preview) as pair:
        assert len(before) == len(after) == 2
        assert before[0].get_images()[0][0] == before[1].get_images()[0][0]
        assert before[1].get_pixmap().samples == after[1].get_pixmap().samples
        assert before[0].get_text() == after[0].get_text() == "Retain text\n"

        def image(doc):
            pix = fitz.Pixmap(doc, doc[0].get_images()[0][0])
            assert (pix.width, pix.height, pix.n) == (201, 149, 3)
            return Image.frombytes("RGB", (201, 149), pix.samples)

        original, result = image(before), image(after)
        assert original.getpixel((65, 56)) == (255, 0, 0)
        assert min(result.getpixel((65, 56))) > 230
        # 64 px context around [56,48,75,64), clamped at the top left.
        assert pair.size == (278, 128) and pair.mode == "RGB"
        assert pair.crop((0, 0, 139, 128)).tobytes() == original.crop((0, 0, 139, 128)).tobytes()
        assert pair.crop((139, 0, 278, 128)).tobytes() == result.crop((0, 0, 139, 128)).tobytes()
        box = (56, 48, 75, 64)
        result.paste(original.crop(box), box)
        assert result.tobytes() == original.tobytes()
    return {"rect": [56, 48, 19, 16], "preview_sha256": digest(preview),
            "pdf_sha256": digest(repaired), "outside_and_unselected_unchanged": True}


def check_marks(src, out):
    pdf, = out.glob("*.pdf")
    with fitz.open(src) as before, fitz.open(pdf) as after:
        assert len(before) == len(after) == 2
        # B has a different soft mask. C has a different compression stream.
        # Both must be unchanged, while A, D and both placements of Form A vanish.
        a, b = before[0].get_pixmap(), after[0].get_pixmap()
        for xy in ((60, 30), (20, 70)):
            assert a.pixel(*xy) == b.pixel(*xy) != (255, 255, 255)
        for xy in ((20, 30), (60, 70), (100, 30), (100, 70)):
            assert a.pixel(*xy) != b.pixel(*xy) == (255, 255, 255)
        assert set(after[1].get_pixmap().samples) == {255}
    return {"removed": 5, "preserved_distinct_streams": 2}


def run_case(case, package, folder, seven):
    folder.mkdir()
    src = folder / "inputs"
    src.mkdir()
    make_inputs(case, src)
    before = hashes(src)
    tool = BY_ID[TOOLS[case]]
    exe = package / "tools" / tool.category / (tool.exe + ".exe")
    assert exe.is_file(), exe
    # Tcl's test library lives in this case only. No hook or test flag in
    # the application, no change to the user's environment or file dialogs.
    driver = folder / "tk-test"
    driver.mkdir()
    shutil.copyfile(Path(__file__).with_name("candidate_ui.tcl"), driver / "controls.tcl")
    (driver / "tclIndex").write_text(
        "# Tcl autoload index file, version 2.0\n"
        "if {[info exists ::env(OT_CANDIDATE_CASE)] && ![namespace exists ::qa]} {\n"
        "    source -encoding utf-8 [file join $dir controls.tcl]\n}\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in
           ("PYTHONPATH", "PYTHONHOME", "TCLLIBPATH", "TCL_LIBRARY", "TK_LIBRARY")}
    env.update(APPDATA=str(folder / "profile"), LOCALAPPDATA=str(folder / "local"),
               HOME=str(folder), TEMP=str(folder), TMP=str(folder),
               OT_CANDIDATE_CASE=folder.as_posix(), OT_CANDIDATE_TEST=case,
               OT_CANDIDATE_TITLE=tool.name,
               TCLLIBPATH="{" + driver.as_posix() + "}")
    if case == "chm":
        # Resolve only the supplied 7-Zip build. Never fall back to hh.exe.
        env["PATH"] = str(seven.parent)
        assert Path(shutil.which("7z", path=env["PATH"])).samefile(seven)
        assert not shutil.which("hh", path=env["PATH"])
    elif case == "watermark":
        # No PATH fallback to a development or system copy of FFmpeg.
        # The frozen application must resolve vendor/Library/bin itself.
        ffmpeg = package / "vendor/Library/bin/ffmpeg.exe"
        assert ffmpeg.is_file(), ffmpeg
        env["PATH"] = str(folder / "empty-path")
        Path(env["PATH"]).mkdir()
        assert not shutil.which("ffmpeg", path=env["PATH"])
        ffmpeg_digest = digest(ffmpeg)
    run = candidate_dicom._execute
    run([str(exe)], folder, "launcher", env)
    log = (folder / "controls.log").read_text("utf-8")
    if not log.endswith("PASS\n"):
        raise AssertionError(log)
    del env["TCLLIBPATH"]
    out = folder / "profile/OfficerTools/output" / tool.id
    if case == "watermark":
        details = check_marks(src / "marks.pdf", out)
        details["scan_repair"] = check_repair(src / "scan.pdf", folder / "repair")
        assert digest(ffmpeg) == ffmpeg_digest
        details["scan_repair"]["ffmpeg_sha256"] = ffmpeg_digest
        legacy = folder / "legacy"
        pdf = str(src / "marks.pdf")
        text = run([str(exe), "--run", "--out=" + str(legacy), "file=" + pdf,
                    "match=stream-md5", "sample-pdf=" + pdf, "sample-page=2.0",
                    "sample-index=1.0"], folder, "legacy", env)
        assert "找到 5 个图片水印" in text and not list(legacy.glob("*.pdf")), text
        assert len(list(legacy.glob("*.txt"))) == 1
        details["legacy_preview"] = True
    elif case == "chm":
        details = {"toc": candidate_chm.verify_chm(out / "book.pdf", True, "验收目录")}
        standard = folder / "default"
        report = run([str(exe), "--run", "--out=" + str(standard),
                      "file=" + str(src / "book.chm")], folder, "default", env)
        assert "missing.htm" in report and "已跳过" in report
        details["default"] = candidate_chm.verify_chm(standard / "book.pdf", False)
        details["7z_sha256"] = digest(seven)
    elif case == "photo":
        text = (out / "similar-photos.txt").read_text("utf-8")
        assert "A.png" in text and "B.png" in text and "C.png" not in text, text
        details = {"first_group": ["A", "B"], "score": "96.1%"}
    elif case == "psk":
        details = check_psk(folder)
    else:
        png, = out.glob("*.png")
        with Image.open(png) as image:
            assert image.tobytes() == candidate_dicom.RGB
        batch = folder / "batch"
        batch.mkdir()
        result = candidate_dicom.run(exe, batch)
        details = {key: result[key] for key in ("frames", "rejected", "inputs_unchanged")}
    assert hashes(src) == before
    return {"exe": exe.relative_to(package).as_posix(), "sha256": digest(exe),
            "inputs": before, "inputs_unchanged": True, "result": details}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path, help="Path to the extracted OfficerTools folder")
    parser.add_argument("evidence", type=Path, help="Parent folder for a new isolated run")
    parser.add_argument("--seven", type=Path, help="Path to open-source 7z.exe (required for CHM)")
    parser.add_argument("--only", choices=TOOLS, nargs="+", default=list(TOOLS))
    args = parser.parse_args()
    if not __debug__ or sys.platform != "win32":
        parser.error("Use Windows Python without -O")
    seven = args.seven.resolve(strict=True) if args.seven else None
    if "chm" in args.only and (not seven or seven.name.lower() != "7z.exe"):
        parser.error("Provide --seven pointing to 7z.exe")
    package = args.package.resolve(strict=True)
    main_exe = package / "办公工具箱.exe"
    parent = args.evidence.resolve()
    if parent.is_relative_to(package):
        parser.error("Keep evidence outside the package")
    parent.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="run-", dir=parent))
    print(root, flush=True)
    report = {"main_sha256": digest(main_exe), "cases": {}, "errors": {}}
    for case in args.only:
        try:
            report["cases"][case] = run_case(case, package, root / case, seven)
            print(case, "PASS", flush=True)
        except Exception as exc:
            report["errors"][case] = str(exc)
            print(case, repr(exc), flush=True)
    (root / "acceptance.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    if report["errors"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
