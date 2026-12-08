"""Capture positive StretchBlt arguments and independent compatibility pixels.

Requires the three verified originals, pefile, Unicorn, Pillow, NumPy and
the separately built Wine COLORONCOLOR oracle. Windows GDI is not run.
"""
import argparse
import ctypes
import hashlib
import json
import struct
from pathlib import Path

import numpy as np
import pefile
from PIL import Image
from unicorn.x86_const import UC_X86_REG_ESP

from tools import verify_original_picshow as original

STYLES = (1, 2, 7, 8, 9, 10, 13, 16, 17, 18, 19, 24, 25, 26, 27, 30, 33, 34,
          35, 36, 37, 38, 47, 48, 49, 50, 51, 52, 56, 131, 132, 135, 136)
KEYS = (
    "expand-from-right", "expand-from-left", "contract-to-left", "contract-to-right",
    "contract-to-middle", "expand-from-middle", "expand-from-sides", "build-towards-right",
    "build-towards-left", "expand-from-bottom", "expand-from-top", "contract-to-top",
    "contract-to-bottom", "contract-to-vertical-middle", "expand-from-vertical-middle",
    "expand-from-top-bottom", "build-towards-bottom", "build-towards-top",
    "expand-from-bottom-right", "expand-from-top-right", "expand-from-top-left",
    "expand-from-bottom-left", "contract-to-top-left", "contract-to-bottom-left",
    "contract-to-bottom-right", "contract-to-top-right", "contract-to-centre",
    "expand-from-centre", "expand-four-quarters", "push-squeeze-right", "push-squeeze-left",
    "push-squeeze-down", "push-squeeze-up",
)
SAMPLING_HASHES = {
    "wine-bitblt.c": "f6e10d740700f1d5acb13731734e45f62b9944542ccfdcc6fa799e9af4769f45",
    "wine-objects.c": "0019d161d596b034bac6d4973f7aa890d24ce8c3f438928dfd6ddd2404b711a3",
    "wine-primitives.c": "34810fb1c6ab0ce58643732f4273ac77d2e75ea983c291c12ac1d4b0fd772acc",
}
WINE_REVISION = "9375e13e1e0d25bed4aa7b3eaf318def8bcc74bd"


class OriginalStretch(original.OriginalEffects):
    def __init__(self, path):
        raw = Path(path).read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        pe = pefile.PE(data=raw)
        table = original.PROFILES[digest]["table"] - pe.OPTIONAL_HEADER.ImageBase
        self.names = {}
        for style, key in zip(STYLES, KEYS):
            pointer, function = struct.unpack("<II", pe.get_data(table+(style-1)*8, 8))
            name = pe.get_string_at_rva(pointer-pe.OPTIONAL_HEADER.ImageBase).decode("cp1252")
            self.names[style] = name
            original.ORIGINAL_NAMES[style] = name
            original.EFFECTS[style] = (key, function)
            original.PROFILES[digest]["functions"][style] = function
        super().__init__(path)

    def _import(self, cpu, address, size, user):
        if self.imports[address] != "StretchBlt":
            return super()._import(cpu, address, size, user)
        arguments = [original.signed(value) for value in struct.unpack(
            "<11I", cpu.mem_read(cpu.reg_read(UC_X86_REG_ESP)+4, 44))]
        if arguments[0] != 0x2002000 or arguments[5] not in (0x2002000, 0x2003000):
            raise ValueError("Unexpected original stretch bitmap identity")
        if arguments[-1] != 0xcc0020 or min(arguments[3], arguments[4], arguments[8], arguments[9]) < 0:
            raise ValueError("Unexpected original stretch operation or negative extent")
        self.calls.append(dict(api="StretchBlt", arguments=arguments, result=1))
        self._return(1, 11)


class Sampling:
    def __init__(self, library, manifest):
        self.manifest = json.loads(Path(manifest).read_text())
        if self.manifest["source_sha256"] != SAMPLING_HASHES or self.manifest["failures"]:
            raise ValueError("Unexpected compatibility oracle source or failed sampling check")
        self.library = ctypes.CDLL(str(Path(library).resolve()))
        self.library.sample_axis.argtypes = [ctypes.c_int]*5 + [ctypes.POINTER(ctypes.c_int)]
        self.library.sample_axis.restype = ctypes.c_int
        self.cache = {}

    def axis(self, source, destination, first, last, horizontal):
        key = source, destination, first, last, horizontal
        if key not in self.cache:
            output = (ctypes.c_int * destination)()
            if not self.library.sample_axis(*key, output):
                raise ValueError(("Empty oracle clip", key))
            self.cache[key] = np.asarray(list(output)[first:last], dtype=np.int64)
        return self.cache[key]

    def pixels(self, row, before, after):
        width, height = row["size"]
        reference = np.array(before, copy=True)
        incoming = np.asarray(after)
        for command in row["calls"]:
            arguments = command["arguments"]
            if command["api"] == "StretchBlt":
                dest, dx, dy, dw, dh, src, sx, sy, sw, sh, operation = arguments
            elif command["api"] == "BitBlt":
                dest, dx, dy, dw, dh, src, sx, sy, operation = arguments
                sw, sh = dw, dh
            else:
                raise ValueError(command)
            if dest != 0x2002000 or operation != 0xcc0020:
                raise ValueError(command)
            if min(dw, dh, sw, sh) <= 0:
                continue
            left, top, right, bottom = max(0, dx), max(0, dy), min(width, dx+dw), min(height, dy+dh)
            if left >= right or top >= bottom:
                continue
            xs = sx + self.axis(sw, dw, left-dx, right-dx, 1)
            ys = sy + self.axis(sh, dh, top-dy, bottom-dy, 0)
            source = incoming if src == 0x2003000 else reference.copy()
            reference[top:bottom, left:right] = source[ys[:, None], xs]
        return reference.tobytes()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("originals", type=Path, nargs=3)
    parser.add_argument("--sampling-library", type=Path, required=True)
    parser.add_argument("--sampling-manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args()
    sampling = Sampling(options.sampling_library, options.sampling_manifest)
    baseline, sources = None, []
    for path in options.originals:
        oracle = OriginalStretch(path)
        records = []
        for width, height in ((2, 2), (9, 7), (31, 19), (19, 31), (64, 48), (65, 49),
                              (403, 201), (201, 403)):
            before, after = original.patterns(width, height)
            for style in STYLES:
                for percent in (0, 1, 2, 10, 25, 33, 49, 50, 51, 67, 75, 90, 98, 99, 100):
                    row = oracle.invoke(style, width, height, percent)
                    row.pop("function")
                    row["sha256"] = hashlib.sha256(sampling.pixels(row, before, after)).hexdigest()
                    records.append(row)
            before.close()
            after.close()
        if baseline is None:
            baseline = records
        elif baseline != records:
            raise ValueError("The shipped originals disagree")
        report = dict(file=path.name, source_sha256=oracle.source_sha256, records=len(records),
                      functions={str(s): hex(oracle.profile["functions"][s]) for s in STYLES},
                      original_names={str(s): oracle.names[s] for s in STYLES})
        sources.append(report)
        print(json.dumps(report), flush=True)
    report = dict(boundary="Original functions, quantization, rectangle order and bitmap identities; "
                           "substituted Win32 return values; independent Wine COLORONCOLOR pixels; "
                           "Windows GDI not executed",
                  sources=sources, sampling_source_sha256=SAMPLING_HASHES, wine_revision=WINE_REVISION,
                  sampling_comparisons=sampling.manifest["comparisons"], records=baseline)
    options.output.write_text(json.dumps(report, indent=2))
    print("matched", len(baseline), "records and compatibility pixel hashes for each of three originals")


if __name__ == "__main__":
    main()
