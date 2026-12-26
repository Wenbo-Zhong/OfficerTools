"""Replay the 280 synthetic DCM2JPG colour cases, offline by default."""
import argparse
import csv
import hashlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

import numpy as np
import pydicom
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "docs/assets"
DCM_SHA = "806c1ccab72445b317cca951c9635141d208bf8f1ff17c15cd53d68e86c4e650"
sys.path.insert(0, str(ROOT))

from officertools.engine.common import Job
from officertools.engine.dicom import convert


def cases(archive):
    def sample(stem):
        return pydicom.dcmread(io.BytesIO(archive.read(stem + ".dcm")))

    a = np.random.default_rng(1).integers(0, 256, (256, 256, 3), "uint8")
    for stem, name in (("ybr", "y"), ("ybr", "yp"), ("rgb", "rgb")):
        d = sample(stem)
        d.Rows = d.Columns = 256
        d.PlanarConfiguration = int(name == "yp")
        d.PixelData = (a.transpose(2, 0, 1) if name == "yp" else a).tobytes()
        yield name, d

    for stem in ("ybr", "rgb", "planar", "palette"):
        d = sample(stem)
        first = d.PixelData
        second = bytes(len(first)) if stem != "palette" else bytes(i % 4 for i in first)
        d.NumberOfFrames = 2
        d.PixelData = first + second
        yield "dual" + stem, d
        if stem == "palette":
            d.PixelData = second + first
            yield "reversepalette", d

    for y in (127, 128):
        d = sample("ybr")
        d.Rows = d.Columns = 256
        d.PixelData = bytes(v for cr in range(256) for cb in range(256) for v in (y, cb, cr))
        yield "ties" + str(y), d

    def indexed(table, indices):
        ds = sample("palette")
        for i, channel in enumerate(table):
            ds[0x281101 + i].value = [len(channel), 0, 16]
            ds[0x281201 + i].value = channel.astype("<u2").tobytes()
        ds.PixelData = indices.astype("uint8").tobytes()
        return ds

    x = np.arange(256)
    for i, (count, width, center) in enumerate(
        [(64, 0, 0), (256, 80, 100), (128, 0, 0), (32, 0, 0), (256, 7, 4), (32, 5, 8)], 2
    ):
        table = np.random.default_rng(66).integers(0, 65536, (3, count), dtype="<u2")
        d = indexed(table, x % count)
        if width:
            d.WindowWidth, d.WindowCenter = width, center
        yield "combo" + str(i), d
    table = np.random.default_rng(33).integers(0, 65536, (3, 256), dtype="<u2")
    for i, (low, high) in enumerate([
        (0, 255), (0, 128), (0, 127), (0, 200), (0, 201), (0, 7), (1, 10), (4, 87), (64, 127), (22, 22)
    ]):
        yield "random" + str(i), indexed(table, low + x % (high - low + 1))
    for width in range(2, 256):
        yield "span" + str(width), indexed([x * 257] * 3, x % (width + 1))


def check(data, expected, label):
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("SHA-256 mismatch: " + label)


def verify(folder, original):
    if original:
        data = original.read_bytes()
        check(data, DCM_SHA, original.name)
        (folder / "dcm.dll").write_bytes(data)
    with (ASSETS / "dicom-original-color.csv").open(encoding="utf8", newline="") as f:
        expected = {(r["name"], int(r["frame"])): r for r in csv.DictReader(f)}
    files = frames = pixels = 0
    with zipfile.ZipFile(ASSETS / "dcm1221.zip") as archive:
        for name, ds in cases(archive):
            source = folder / (name + ".dcm")
            ds.save_as(source)
            files += 1
            check(source.read_bytes(), expected[name, 1]["dcm_sha256"], source.name)
            if original:
                subprocess.run([str(folder / "dcm.dll"), "-s", "y", "-f", "b", str(source)],
                               cwd=folder, check=True, timeout=10, capture_output=True)
            result = convert(Job("dicom-preview", {
                "file": str(source), "display-profile": "original-color"}, folder / "out"))
            for i, png in enumerate(result.files, 1):
                row = expected.pop((name, i))
                if original:
                    bmp = folder / (name + (str(i) if len(result.files) > 1 else "") + ".bmp")
                    check(bmp.read_bytes(), row["bmp_sha256"], bmp.name)
                with Image.open(png) as image:
                    check(image.convert("RGB").tobytes(), row["rgb_sha256"], png.name)
                    frames += 1
                    pixels += image.width * image.height
    if expected or (files, frames, pixels) != (280, 285, 399360):
        raise ValueError("Unexpected case count")
    print(f"{files} DICOM files, {frames} frames, {pixels} RGB pixels verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original", type=Path, help="Also re-run the verified Windows dcm.dll")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        verify(Path(temp), args.original)
