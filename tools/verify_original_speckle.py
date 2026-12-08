"""Run original directional speckle geometry, pixels, RNG and setter gates.

Only bitmap identities and Win32 interfaces are substituted; the original
effect and CreateSpeckleRgn instructions execute. RGB uses independently
clipped SRCCOPY. Windows region acceptance and OS timing remain unverified.
"""
import argparse
import json
from pathlib import Path

from tools import verify_original_picshow as original
from tools.verify_original_uneven import OriginalUneven, probe

STYLES = (124, 125, 126, 127)
KEYS = ("speckle-from-right", "speckle-from-left", "speckle-from-bottom", "speckle-from-top")
NAMES = ("Speckle appear from right", "Speckle appear from left",
         "Speckle appear from bottom", "Speckle appear from top")
FUNCTION_START = {
    original.SOURCE_SHA256: 0x6729cc,
    "c9bf5df46313a7047fec69bf06a687cb1001150c0fbd8c639f65faa962b106ed": 0x481ddc,
    "6f897e6c8001584bdd1354ebb45f1ba25ad46973e7a909b2b93f5f7b8bf10394": 0x47ae54,
}


class OriginalSpeckle(OriginalUneven):
    def __init__(self, path):
        super().__init__(path)
        original.ORIGINAL_NAMES.update(zip(STYLES, NAMES))
        original.EFFECTS.update({number: (key, FUNCTION_START[original.SOURCE_SHA256]+index*0xb0)
                                 for index, (number, key) in enumerate(zip(STYLES, KEYS))})
        original.PROFILES[self.source_sha256]["functions"].update(
            (number, FUNCTION_START[self.source_sha256]+index*0xb0) for index, number in enumerate(STYLES))
        original.REGION_STYLES = tuple(dict.fromkeys(original.REGION_STYLES+STYLES))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original", nargs="+", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    reports = []
    for path in args.original:
        report = probe(path, OriginalSpeckle, STYLES,
                       ((1, 1), (2, 2), (31, 19), (19, 31), (65, 49), (64, 48),
                        (403, 201), (201, 403), (601, 31), (31, 601), (4001, 31), (31, 4001)),
                       ((2, 2), (65, 49), (64, 48), (601, 31), (31, 601)))
        reports.append(report)
        print(path.name, len(report["records"]), "single draws;",
              len(report["sequences"]), "original gated sequences", flush=True)
    primary = reports[0]
    if any((row["records"], row["sequences"]) != (primary["records"], primary["sequences"])
           for row in reports[1:]):
        raise ValueError("The original programs disagree.")
    args.output.write_text(json.dumps(dict(
        schema=1, sources=[dict(file=row["file"], sha256=row["source_sha256"]) for row in reports],
        records=primary["records"], sequences=primary["sequences"], boundary=__doc__.strip()),
        separators=(",", ":")) + "\n")
    print("Original speckle rectangles, RGB, seeds and setter gates agree.", flush=True)


if __name__ == "__main__":
    main()
