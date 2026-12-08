"""Capture three shipped rounded-region effects and independent compatibility pixels."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

from tools.verify_original_polygons import OriginalPolygon
from tools.verify_original_picshow import patterns
from tools.verify_rounded_sampling import Rounded, REGION_HASH, WINE_REVISION

STYLES = (58, 59, 69, 70, 80, 81, 82, 83, 84, 85, 153)
KEYS = ("curved-from-left", "curved-from-right", "curved-from-top", "curved-from-bottom",
        "curved-from-top-left", "curved-from-top-right", "curved-from-bottom-left",
        "curved-from-bottom-right", "reveal-ellipse", "close-ellipse", "circular-shred")


def region_pixels(tree, width, height, oracle):
    if tree is None:
        return np.ones((height, width), dtype=np.bool_)
    if "rounded" in tree:
        return np.frombuffer(oracle.mask(tree["rounded"], width, height),
                             dtype=np.uint8).reshape(height, width).astype(np.bool_)
    if "rectangle" in tree:
        output = np.zeros((height, width), dtype=np.bool_)
        left, top, right, bottom = tree["rectangle"]
        if max(0, left) < min(width, right) and max(0, top) < min(height, bottom):
            output[max(0, top):min(height, bottom), max(0, left):min(width, right)] = True
        return output
    left = region_pixels(tree["left"], width, height, oracle)
    right = region_pixels(tree["right"], width, height, oracle)
    if tree["operator"] not in (2, 3):
        raise ValueError("Unexpected rounded-region combination")
    return left | right if tree["operator"] == 2 else left ^ right


def pixels(row, before, after, oracle):
    output = np.array(before, copy=True)
    width, height = row["size"]
    for call in row["calls"]:
        if call["api"] != "BitBlt":
            continue
        if call["arguments"] != [0x2002000, 0, 0, width, height, 0x2003000, 0, 0, 0xcc0020]:
            raise ValueError("Unexpected original rounded copy")
        visible = region_pixels(call.get("region"), width, height, oracle)
        output[visible] = np.asarray(after)[visible]
    return output.tobytes()


def compact(row):
    shapes = [call["arguments"] if call["api"] == "CreateRoundRectRgn" else
              call["arguments"] + [call["arguments"][2]-call["arguments"][0],
                                   call["arguments"][3]-call["arguments"][1]]
              for call in row["calls"] if call["api"] in ("CreateRoundRectRgn", "CreateEllipticRgn")]
    modes = {call["arguments"][-1] for call in row["calls"] if call["api"] == "CombineRgn"}
    rectangles = [call["arguments"] for call in row["calls"] if call["api"] == "CreateRectRgn"]
    if len(modes) > 1 or rectangles not in ([], [[0, 0, *row["size"]]]):
        raise ValueError("Unexpected original rounded composition")
    return {key: row[key] for key in ("effect", "original_style", "size", "progress",
                                     "original_x", "original_y", "sha256")} | dict(
        rounded=shapes, full=bool(rectangles), xor=3 in modes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("originals", type=Path, nargs=3)
    parser.add_argument("--rounded-library", type=Path, required=True)
    parser.add_argument("--rounded-manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args()
    manifest = json.loads(options.rounded_manifest.read_text())
    if (manifest["region_sha256"], manifest["failures"]) != (REGION_HASH, 0):
        raise ValueError("Unexpected or failed rounded-region oracle")
    rounded = Rounded(options.rounded_library)
    baseline, sources = None, []
    for path in options.originals:
        oracle, records = OriginalPolygon(path, STYLES, KEYS), []
        for size in ((1, 1), (2, 2), (9, 7), (31, 19), (19, 31), (64, 48), (65, 49),
                     (403, 201), (201, 403)):
            before, after = patterns(*size)
            for style in STYLES:
                for percent in (0, 1, 2, 10, 25, 33, 49, 50, 51, 67, 75, 90, 98, 99, 100):
                    row = oracle.draw(style, size, percent)
                    row["sha256"] = hashlib.sha256(pixels(row, before, after, rounded)).hexdigest()
                    records.append(compact(row))
            before.close()
            after.close()
        if baseline is None:
            baseline = records
        elif baseline != records:
            raise ValueError("The shipped rounded effects disagree")
        source = dict(file=path.name, sha256=oracle.source_sha256, records=len(records),
                      names=oracle.names,
                      functions={style: hex(oracle.profile["functions"][style]) for style in STYLES})
        sources.append(source)
        print(json.dumps(source), flush=True)
    options.output.write_text(json.dumps(dict(
        boundary="Actual original region calls; substituted Win32; independent Wine rounded-region "
                 "pixels; Windows GDI not run",
        sources=sources, wine_revision=WINE_REVISION, rounded_source_sha256=REGION_HASH,
        rounded_comparisons=manifest["comparisons"], records=baseline), separators=(",", ":")))
    print("matched", len(baseline), "rounded call/pixel records in each of three originals")


if __name__ == "__main__":
    main()
