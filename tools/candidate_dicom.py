"""Synthetic Windows DICOM acceptance. Run from the source root with
python -m tools.candidate_dicom <DICOM转图片.exe> <new-evidence-directory>.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess

from PIL import Image
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.encaps import encapsulate
from pydicom.uid import ExplicitVRLittleEndian, ImplicitVRLittleEndian, RLELossless, SecondaryCaptureImageStorage

from officertools.engine.process_control import controller_class


RGB = bytes.fromhex("ff0000 00ff00 0000ff 012345 abcdef 989abc 020304 686766")
YBR = bytes.fromhex("ff8080 008080 8060a4 6ffa0b b750c8 7f0052 7f000e 7f4500")
# Fixed reference values calculated separately at decimal precision. The last
# three samples distinguish the channels of the two colour matrices.
YBR_OLD = bytes.fromhex("ffffff 000000 b27147 0098ff ff9462 3ecc00 00fd00 00ef17")
YBR_STD = bytes.fromhex("ffffff 000000 b27147 0099ff ff9462 3fcc00 00fc00 00ef16")
LUT = bytes.fromhex("ffffff 010203 030201 010101 000200 030003 040506 ffffff")
INDICES = (bytes([0, 1, 2, 3] * 2), bytes([7, 6, 5, 4, 3, 2, 1, 0]))


def _dataset(name, photo="RGB", frames=(RGB,), planar=0):
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = SecondaryCaptureImageStorage
    # A deterministic synthetic identifier, no patient fields or files.
    meta.MediaStorageSOPInstanceUID = "2.25." + str(int.from_bytes(hashlib.sha256(name.encode()).digest()[:16]))
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds = FileDataset(None, {}, file_meta=meta, preamble=bytes(128))
    ds.SOPClassUID, ds.SOPInstanceUID = meta.MediaStorageSOPClassUID, meta.MediaStorageSOPInstanceUID
    ds.is_little_endian, ds.is_implicit_VR = True, False
    ds.Rows, ds.Columns = 2, 4
    ds.SamplesPerPixel = 1 if photo == "PALETTE COLOR" else 3
    ds.PhotometricInterpretation = photo
    ds.BitsAllocated = ds.BitsStored = 8
    ds.HighBit, ds.PixelRepresentation = 7, 0
    if ds.SamplesPerPixel == 3:
        ds.PlanarConfiguration = planar
    if len(frames) > 1:
        ds.NumberOfFrames = len(frames)
    if planar:
        frames = [b"".join(frame[i::3] for i in range(3)) for frame in frames]
    ds.PixelData = b"".join(frames)
    return ds


def _save(ds, path):
    with path.open("xb") as output:
        ds.save_as(output, write_like_original=False)


def make_rgb(path: Path):
    """Create a deterministic uncompressed RGB Part 10 image, 4 by 2."""
    _save(_dataset("rgb"), Path(path))


def _inputs(root):
    make_rgb(root / "彩色.dcm")
    _save(_dataset("planar", frames=(RGB[::-1], RGB), planar=1), root / "双帧.dcm")
    for planar in (0, 1):
        _save(_dataset("ybr" + str(planar), "YBR_FULL", (YBR,), planar), root / f"YBR{planar}.dcm")
    for first in (0, 1):
        ds = _dataset("lut" + str(first), "PALETTE COLOR", INDICES)
        for index in range(3):
            ds.add_new(0x281101 + index, "US", [8, first, 16])
            ds.add_new(0x281201 + index, "OW", struct.pack("<8H", *(257 * v for v in LUT[index::3])))
        _save(ds, root / f"色表{first}.dcm")
    implicit = _dataset("implicit")
    implicit.is_implicit_VR = True
    implicit.file_meta.TransferSyntaxUID = ImplicitVRLittleEndian
    _save(implicit, root / "隐式.dcm")
    slope = _dataset("slope")
    slope.RescaleSlope, slope.RescaleIntercept = "1", "0"
    _save(slope, root / "变换.dcm")
    # One RLE segment per channel. Each row is a literal run of four bytes.
    rle = _dataset("rle", planar=1)
    header = struct.pack("<16I", 3, 64, 74, 84, *([0] * 12))
    rows = b"".join(b"\x03" + rle.PixelData[i:i + 4] for i in range(0, 24, 4))
    rle.file_meta.TransferSyntaxUID = RLELossless
    rle.PixelData = encapsulate([header + rows])
    rle["PixelData"].is_undefined_length = True
    _save(rle, root / "压缩.dcm")


def _palette(first, compatible=False):
    # With first-frame range 0..3 the compatibility table starts at 43,
    # not zero. Both frames share the same transform even with later index 7.
    colors = LUT if not compatible else bytes.fromhex(
        "2b2b2b 80d5ff ffd580 808080 2bd52b ff2bff ffffff ffffff")
    return [b"".join(colors[3 * max(0, i-first):3 * max(0, i-first) + 3] for i in frame)
            for frame in INDICES]


def _execute(command, work, label, env):
    # Restrict timeout cleanup to our own launcher and child process tree.
    control = controller_class()
    log = work / (label + ".log")
    with log.open("xb") as output, subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
            env=env, **control.spawn_options) as process:
        tree = control(process)
        try:
            code = process.wait(timeout=90)
        finally:
            tree.close()
    if code:
        raise RuntimeError(f"{label} exit {code}, see {log}")
    return log.read_text(encoding="utf-8")


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _check(command, work, env):
    if not work.is_dir() or any(work.iterdir()):
        raise ValueError("Use an empty evidence directory")
    src = work / "合成 DICOM"
    src.mkdir()
    _inputs(src)
    before = {p.name: _sha(p) for p in src.iterdir()}
    results = {"inputs": before, "cases": []}

    def batch(label, expected, options, errors):
        # The real queue catches errors per file and returns them in the
        # report. This avoids an uncaught-error dialog in windowed builds.
        names = list(expected) + list(errors)
        out = work / label
        args = ["--run", "--out=" + str(out),
                "file=" + "|".join(str(src / (name + ".dcm")) for name in names), *options]
        report = _execute(command + args, work, label, env)
        record = {"case": label, "options": options, "frames": {}, "rejected": {}}
        for index, name in enumerate(names, 1):
            target = out / f"{index:03d}_{name}"
            files = sorted(target.iterdir())
            frames = expected.get(name, [])
            if [p.name for p in files] != [f"{name}_{n + 1:03d}.png" for n in range(len(frames))]:
                raise AssertionError(f"Unexpected files in {target}: {files}")
            if name in errors:
                message = name + ".dcm：失败，原版彩色兼容仅支持" + errors[name]
                if message not in report:
                    raise AssertionError(f"Missing {message} in {label}.log")
                record["rejected"][name] = errors[name]
            for file, reference in zip(files, frames):
                with Image.open(file) as image:
                    if (image.format, image.size, image.mode, image.tobytes()) != ("PNG", (4, 2), "RGB", reference):
                        raise AssertionError(f"Wrong format, size or pixels in {file}")
                    record["frames"][file.name] = hashlib.sha256(image.tobytes()).hexdigest()
        results["cases"].append(record)

    original = ["display-profile=original-color"]
    encoding = "未压缩显式小端"
    batch("compatible", {"彩色": [RGB], "双帧": [RGB[::-1], RGB], "YBR0": [YBR_OLD],
                         "YBR1": [YBR_OLD], "色表0": _palette(0, True)}, original,
          {"压缩": encoding, "隐式": encoding, "变换": "不带增强", "色表1": "从 0 起"})
    for option in ("scale=125", "fmt=jpeg", "show-overlays=1", "window-width=80", "voi-mode=range", "voi-preset=2"):
        reason = "100% 原尺寸 PNG" if option.startswith(("scale", "fmt", "show-")) else "auto 模式"
        batch(option.split("=")[0], {}, original + [option], {"彩色": reason, "色表0": reason})
    batch("default", {"彩色": [RGB], "双帧": [RGB[::-1], RGB], "YBR0": [YBR_STD],
                      "YBR1": [YBR_STD], "色表0": _palette(0), "压缩": [RGB],
                      "隐式": [RGB], "变换": [RGB], "色表1": _palette(1)}, [], {})
    if before != {p.name: _sha(p) for p in src.iterdir()}:
        raise AssertionError("Input files changed")
    results["frames"] = sum(len(c["frames"]) for c in results["cases"])
    results["rejected"] = sum(len(c["rejected"]) for c in results["cases"])
    results["inputs_unchanged"] = True
    return results


def run(exe: Path, work: Path):
    """Verify a packaged DICOM launcher in an existing empty directory."""
    exe, work = Path(exe).resolve(strict=True), Path(work).resolve(strict=True)
    if exe.name != "DICOM转图片.exe":
        raise ValueError("Expected tools/格式转换/DICOM转图片.exe")
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
    result = _check([str(exe)], work, env)
    result["launcher_sha256"] = _sha(exe)
    result["main_sha256"] = _sha(exe.parents[2] / "办公工具箱.exe")
    (work / "dicom.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("work", type=Path)
    args = parser.parse_args()
    args.work.mkdir(parents=True, exist_ok=True)
    print(json.dumps(run(args.exe, args.work), indent=2, ensure_ascii=False))
