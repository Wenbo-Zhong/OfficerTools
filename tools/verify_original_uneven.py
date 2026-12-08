"""Run original unequal strip instructions and their progress-setter gate.

Only bitmap identities and Win32 region/clock interfaces are substituted.
Same-percentage suppression executes the original numeric setter; pixels use
independent SRCCOPY clipping of the collected original rectangle arguments.
This does not verify Windows GDI region acceptance or operating-system timers.
"""
import argparse
import hashlib
import json
import struct
from pathlib import Path

from tools import verify_original_picshow as original
from tools.verify_original_random import RANDOM_PROFILES

STYLES = (*range(100, 110), *range(65, 69), *range(76, 80))
NAMES = (
    "Uneven shred from bottom and right", "Uneven shred from top and right",
    "Uneven shred from bottom and left", "Uneven shred from top and left",
    "Uneven shred from horiz and right", "Uneven shred from horiz and left",
    "Uneven shred from bottom and vert middle", "Uneven shred from top and vert middle",
    "Uneven shred from centre", "Uneven shred to centre",
    "Uneven shred from right", "Uneven shred from left",
    "Uneven shred out from middle (horiz)", "Uneven shred in to middle (horiz)",
    "Unven shred from bottom", "Uneven shred from top",
    "Uneven shred from horizon", "Uneven shred in to horizon",
)
KEYS = (
    "uneven-shred-bottom-right", "uneven-shred-top-right", "uneven-shred-bottom-left",
    "uneven-shred-top-left", "uneven-shred-right-middle", "uneven-shred-left-middle",
    "uneven-shred-bottom-middle", "uneven-shred-top-middle",
    "uneven-shred-from-centre", "uneven-shred-to-centre",
    "uneven-shred-from-right", "uneven-shred-from-left",
    "uneven-shred-horizontal-out", "uneven-shred-horizontal-in",
    "uneven-shred-from-bottom", "uneven-shred-from-top",
    "uneven-shred-vertical-out", "uneven-shred-vertical-in",
)
FUNCTION_START = {
    original.SOURCE_SHA256: (0x67174c, 0x66fd70, 0x67052c),
    "c9bf5df46313a7047fec69bf06a687cb1001150c0fbd8c639f65faa962b106ed": (0x480b5c, 0x47f180, 0x47f93c),
    "6f897e6c8001584bdd1354ebb45f1ba25ad46973e7a909b2b93f5f7b8bf10394": (0x479bd4, 0x4781f8, 0x4789b4),
}


def functions(digest):
    return {style: start+index*0xb0
            for start, styles in zip(FUNCTION_START[digest],
                                     (range(100, 110), range(65, 69), range(76, 80)))
            for index, style in enumerate(styles)}


class OriginalUneven(original.OriginalTiming):
    def __init__(self, path):
        digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
        original.ORIGINAL_NAMES.update(zip(STYLES, NAMES))
        primary = functions(original.SOURCE_SHA256)
        original.EFFECTS.update({number: (key, primary[number]) for number, key in zip(STYLES, KEYS)})
        original.PROFILES[digest]["functions"].update(functions(digest))
        original.REGION_STYLES = tuple(dict.fromkeys(original.REGION_STYLES+STYLES))
        super().__init__(path)
        self.seed_address = RANDOM_PROFILES[digest][1]
        self.paint_calls = 0

    def _skip_paint(self, cpu, address, size, user):
        self.paint_calls += 1
        super()._skip_paint(cpu, address, size, user)

    def draw(self, style, size, percent, seed):
        self.cpu.mem_write(self.seed_address, struct.pack("<I", seed))
        row = self.invoke(style, *size, percent)
        before, after = original.patterns(*size)
        try:
            with original.copy_pixels(before, after, row["calls"], row["rectangles"]) as image:
                digest = hashlib.sha256(image.tobytes()).hexdigest()
        finally:
            before.close()
            after.close()
        return dict(effect=row["effect"], original_style=style, size=list(size), progress=percent,
                    seed_before=seed,
                    seed_after=struct.unpack("<I", self.cpu.mem_read(self.seed_address, 4))[0],
                    rectangles_count=len(row["rectangles"]),
                    rectangles_sha256=hashlib.sha256(json.dumps(
                        row["rectangles"], separators=(",", ":")).encode()).hexdigest(),
                    sha256=digest)

    def sequence(self, style, size, percentages, seed):
        percent, last = 0, self.draw(style, size, 0, seed)
        rows = []
        for next_percent in percentages:
            calls = self.paint_calls
            result = self.update(percent, abs(next_percent-percent), 30, 30,
                                 reverse=next_percent < percent)
            if not result["passed"] or result["actual"]["progress"] != next_percent:
                raise ValueError("Original setter progress differs.")
            changed = self.paint_calls != calls
            if changed != (percent != next_percent):
                raise ValueError("Original same-percent painting gate differs.")
            if changed:
                last = self.draw(style, size, next_percent, seed)
                seed = last["seed_after"]
            rows.append(dict(last, repaint=changed))
            percent = next_percent
        return dict(effect=original.EFFECTS[style][0], size=list(size), initial_seed=rows[0]["seed_before"],
                    percentages=percentages, frames=rows)


def probe(path, oracle_type=OriginalUneven, styles=STYLES,
          sizes=((1, 1), (2, 2), (31, 19), (19, 31), (32, 20), (65, 49), (64, 48),
                 (403, 201), (201, 403)),
          continuous_sizes=((2, 2), (65, 49), (64, 48))):
    oracle = oracle_type(path)
    records, sequences = [], []
    for style in styles:
        for size in sizes:
            before, after = original.patterns(*size)
            import zlib
            crc = zlib.crc32(after.tobytes())
            before.close()
            after.close()
            for seed in (0, 0x12345678, 0xffffffff, crc):
                for percent in (0, 1, 10, 25, 33, 49, 50, 51, 66, 75, 90, 99, 100):
                    row = oracle.draw(style, size, percent, seed)
                    row["seed_kind"] = "bitmap-crc32" if seed == crc else "controlled-seed"
                    records.append(row)
            for percentages in ([0, 1, 1, 10, 25, 25, 49, 50, 50, 75, 99, 100, 100],
                                [0, 50, 50, 0, 50, 25, 100, 50, 99, 1, 0]):
                sequences.append(oracle.sequence(style, size, percentages, crc))
            if size in continuous_sizes:
                sequences.append(oracle.sequence(style, size, list(range(101)), crc))
    return dict(file=Path(path).name, source_sha256=oracle.source_sha256,
                records=records, sequences=sequences)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original", nargs="+", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    reports = []
    for path in args.original:
        report = probe(path)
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
    print("All original rectangles, RGB pixels, seeds and setter gates agree.", flush=True)


if __name__ == "__main__":
    main()
