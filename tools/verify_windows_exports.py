"""Replay synthetic scans, binary DOC and lossless RGB inputs through frozen launchers."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from unittest.mock import patch

import fitz
from PIL import Image
from pydicom.encaps import encapsulate

from officertools.engine.common import Job, Result
from officertools.engine.office import convert_office_file
from .candidate_dicom import _execute


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_scans(run, work):
    # Drive the same fixtures and assertions as the source tests. Only the
    # dispatch boundary changes. Keep the actual input, output and launcher log.
    import test_scan_page_overrides as cases
    methods = (
        "test_controlled_angles_reproduce_both_historical_dimensions",
        "test_singular_manual_crop_keeps_full_page_and_previous_output",
        "test_object_mode_keeps_text_and_does_not_modify_shared_other_page",
        "test_object_quarter_turn_keeps_round_content_and_original_footprint",
        "test_nested_shared_transparent_images_keep_clear_padding",
    )
    with patch.object(cases, "run", run):
        for name in methods:
            case = cases.MixedScanTests(name)
            case.root = work / name
            case.root.mkdir()
            getattr(case, name)()
            print(name, "PASS", flush=True)
    return list(methods)


def check_doc(run, work, component):
    path = work / "中文 路径.pdf"
    with fitz.open() as src:
        for text in ("Not requested", "Selectable title"):
            src.new_page().insert_text((36, 50), text)
        src.save(path)
    for layout in ("flow", "positioned"):
        opts = {"file": str(path), "component": str(component), "word-format": "doc",
                "word-mode": layout, "ranges": "2"}
        job = Job("pdf-to-word", opts, work / layout)
        doc, = run(job).files
        assert doc.suffix == ".doc" and doc.read_bytes()[:8] == bytes.fromhex("D0CF11E0A1B11AE1")
        back = convert_office_file(job, doc, "pdf", work / (layout + ".pdf"))
        with fitz.open(back) as pdf:
            assert len(pdf) == 1 and "Selectable title" in pdf[0].get_text()
            assert "Not requested" not in pdf[0].get_text()
        print(layout, "PASS", flush=True)
    return 2


def check_dicom(run, work, encoder):
    from test_dicom_j2k_color import dataset, sample
    channels = 0
    for bits in range(9, 17):
        frames = [sample(bits, seed) for seed in (113, 223)]
        for mct in (0, 1):
            folder = work / f"彩色-{bits}-{mct}"
            folder.mkdir()
            streams = []
            for index, values in enumerate(frames):
                raw, codestream = folder / f"{index}.rawl", folder / f"{index}.j2k"
                planes = values[0::3] + values[1::3] + values[2::3]
                raw.write_bytes(struct.pack(f"<{len(planes)}H", *planes))
                with (folder / f"{index}-encode.log").open("xb") as log:
                    subprocess.run([encoder, "-i", raw, "-o", codestream, "-F",
                                    f"64,48,3,{bits},u@1x1:1x1:1x1", "-mct", str(mct), "-n", "4"],
                                   stdout=log, stderr=subprocess.STDOUT, check=True, timeout=30)
                streams.append(codestream.read_bytes())
            source = folder / "样本.dcm"
            ds = dataset(folder, bits)
            ds.PhotometricInterpretation = "YBR_RCT" if mct else "RGB"
            ds.NumberOfFrames = len(frames)
            ds.PixelData = encapsulate(streams, fragments_per_frame=2)
            ds["PixelData"].is_undefined_length = True
            ds.save_as(source)
            result = run(Job("dicom-preview", {"file": str(source)}, folder / "png"))
            assert len(result.files) == 2
            for i, values in enumerate(frames, 1):
                with Image.open(folder / "png" / f"样本_{i:03d}.png") as im:
                    assert im.mode == "RGB" and im.size == (64, 48)
                    assert im.tobytes() == bytes(round(v*255/((1 << bits)-1)) for v in values)
                channels += len(values)
            print(folder.name, "PASS", flush=True)
    return channels


def check_stored_png16(run, work):
    """Reuse the exact OpenJPEG fixtures created and checked in 8-bit mode."""
    from test_dicom_j2k_color import sample
    from test_dicom_stored import read_samples
    channels = 0
    for bits in range(9, 17):
        for mct in (0, 1):
            folder = work / f"彩色-{bits}-{mct}"
            opts = {"file": str(folder / "样本.dcm"), "stored-png16": "1"}
            result = run(Job("dicom-preview", opts, folder / "png16"))
            assert len(result.files) == 2 and "16 位 PNG" in result.message
            for i, seed in enumerate((113, 223), 1):
                path = folder / "png16" / f"样本_stored16_{i:03d}.png"
                size, pixels = read_samples(path)
                assert size == (64, 48, 3) and pixels == sample(bits, seed), path
                channels += len(pixels)
            print(folder.name, "16-bit PASS", flush=True)
    assert channels == 294912
    return channels


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--component", required=True, type=Path, help="Local soffice.exe")
    parser.add_argument("--encoder", required=True, type=Path, help="OpenJPEG opj_compress.exe")
    parser.add_argument("--stored-png16", action="store_true",
                        help="Also compare all 16-bit stored samples with the independent encoder inputs")
    args = parser.parse_args()
    package, parent = args.package.resolve(strict=True), args.evidence.resolve()
    if not __debug__ or sys.platform != "win32" or parent.is_relative_to(package):
        parser.error("Use Windows Python without -O and keep evidence outside the package.")
    component, encoder = args.component.resolve(strict=True), args.encoder.resolve(strict=True)
    parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="exports-", dir=parent))
    print(work, flush=True)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
    env = {k: v for k, v in os.environ.items() if k.upper() not in
           {"PYTHONPATH", "PYTHONHOME", "TCLLIBPATH", "TESSDATA_PREFIX", "OFFICERTOOLS_OCR_STAGE"}}
    env.update(PATH=str(Path(os.environ["SystemRoot"]) / "System32"), TEMP=str(work), TMP=str(work),
               HOME=str(work), APPDATA=str(work / "profile"), LOCALAPPDATA=str(work / "local"))
    entries = {"pdf-deskew": "tools/PDF/PDF纠偏.exe", "pdf-to-word": "tools/PDF/PDF转Word.exe",
               "dicom-preview": "tools/格式转换/DICOM转图片.exe"}
    manifest = json.loads((package / "SHA256SUMS.json").read_bytes())
    hashes = {key: digest(package / key) for key in (*entries.values(), "办公工具箱.exe",
                                                    "vendor/Library/bin/ffmpeg.exe")}
    assert all(manifest[key] == value for key, value in hashes.items())

    def run(job):
        before = digest(job.file())
        previous = set(job.outdir.iterdir())
        command = [str(package / entries[job.tool]), "--run",
                   *(f"{k}={v}" for k, v in job.opts.items()), f"--out={job.outdir}"]
        response = _execute(command, job.outdir.parent, job.outdir.name, env)
        assert before == digest(job.file())
        return Result(response, sorted(set(job.outdir.iterdir()) - previous))

    report = dict(binaries=hashes, encoder=digest(encoder), component=digest(component))
    report["scans"] = check_scans(run, work)
    report["doc"] = check_doc(run, work, component)
    report["dicom_channels"] = check_dicom(run, work, encoder)
    if args.stored_png16:
        report["dicom_stored_channels"] = check_stored_png16(run, work)
    (work / "verified.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")


if __name__ == "__main__":
    main()
