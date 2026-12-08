"""All original integer percentages and both handle directions at wide dimensions."""
import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

from tools.verify_original_rotations import OriginalRotation, STYLES
from officertools.engine.slideshow_rotation import polygons

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("originals", type=Path, nargs=3)
parser.add_argument("--output", type=Path, required=True)
parser.add_argument("--summary", type=Path)
options = parser.parse_args()
baseline, sources, failures = None, [], []
sizes = ((1, 1), (2, 2), (9, 7), (65, 49), (1920, 1080), (1080, 1920),
         (3840, 2160), (8192, 8191), (16384, 2160), (32768, 1))
for path in options.originals:
    filename = path.name
    oracle, rows = OriginalRotation(path), []
    for size in sizes:
        for style in STYLES:
            for handle in ((0,) if style < 150 else (0, 1)):
                oracle.handle = handle
                for percent in range(1, 100):
                    row = oracle.draw(style, size, percent)
                    shapes = [call["points"] for call in row["calls"] if call["api"] == "CreatePolygonRgn"]
                    actual, _, _ = polygons(style, *size, percent/100, handle)
                    if [list(map(list, shape)) for shape in actual] != shapes:
                        failures.append(dict(file=filename, size=size, style=style, percent=percent, handle=handle))
                    vertices = [value for shape in shapes for point in shape for value in point]
                    raw = struct.pack("<"+"i"*len(vertices), *vertices)
                    rows.append(dict(size=list(size), original_style=style, progress=percent, handle=handle,
                                     points=len(vertices)//2, sha256=hashlib.sha256(raw).hexdigest()))
    if baseline is None:
        baseline = rows
    elif baseline != rows:
        raise ValueError("Original large geometry differs")
    sources.append(dict(file=filename, sha256=oracle.source_sha256, records=len(rows)))
    print(filename, len(rows), "original vertex records", len(failures), "product differences", flush=True)
report = dict(boundary="Original x87 and integer vertices, not Windows/GDI pixels; all 1..99 percentages",
              sources=sources, failures=len(failures), examples=failures[:20], records=baseline)
options.output.write_text(json.dumps(report, separators=(",", ":")))
if options.summary:
    options.summary.write_text(json.dumps(
        {key: value for key, value in report.items() if key != "records"}, indent=2))
print(json.dumps({key: value for key, value in report.items() if key != "records"}, indent=2))
assert not failures
