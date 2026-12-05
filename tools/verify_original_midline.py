"""Compare our geometry against the acquired PdfDeskew arithmetic branch.

Optional verification-only dependencies: unicorn==2.1.4, pefile==2024.8.26.
This does not launch Windows, rotate images, crop pixels or write PDF output.
"""
import argparse
import hashlib
import json
from pathlib import Path
import random
import struct
import sys

import pefile
import unicorn
from unicorn import Uc, UC_ARCH_X86, UC_MODE_32
from unicorn.x86_const import UC_X86_REG_EBP, UC_X86_REG_ESP, UC_X86_REG_FPCW, UC_X86_REG_EIP

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from officertools.engine.scan_geometry import midline_size

SOURCE_SHA256 = "ae2d210799c669b6ade7ec54150d1aa2261c9be882085b9cda293f163975ed0d"


class OriginalArithmetic:
    def __init__(self, binary):
        raw = binary.read_bytes()
        if hashlib.sha256(raw).hexdigest() != SOURCE_SHA256:
            raise ValueError("Only the documented PdfDeskew.exe build is supported.")
        pe = pefile.PE(data=raw)
        self.cpu = Uc(UC_ARCH_X86, UC_MODE_32)
        image = pe.get_memory_mapped_image()
        self.cpu.mem_map(pe.OPTIONAL_HEADER.ImageBase, (len(image) + 4095) & ~4095)
        self.cpu.mem_write(pe.OPTIONAL_HEADER.ImageBase, image)
        self.cpu.mem_map(0x2000000, 0x20000)
        self.ebp = 0x2010000

    def run(self, width, height, angle):
        cpu, ebp = self.cpu, self.ebp
        cpu.reg_write(UC_X86_REG_EBP, ebp)
        cpu.reg_write(UC_X86_REG_ESP, ebp - 0x80)
        # Initial control word in DATA at 0x6c2024. Other runtime writes unknown.
        cpu.reg_write(UC_X86_REG_FPCW, 0x1332)
        cpu.mem_write(ebp - 0x80, bytes(0x100))
        cpu.mem_write(ebp - 8, struct.pack("<i", width))
        cpu.mem_write(ebp - 12, struct.pack("<i", height))
        cpu.mem_write(ebp + 8, struct.pack("<d", angle))
        cpu.emu_start(0x55ba97, 0x55bbb3, timeout=20_000_000)
        if cpu.reg_read(UC_X86_REG_EIP) != 0x55bbb3:
            raise RuntimeError("Original arithmetic exceeded 20 seconds.")
        w, h = (struct.unpack("<i", cpu.mem_read(ebp - offset, 4))[0] for offset in (16, 20))
        return [w, h] if w and h else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--random-cases", type=int, default=2000)
    args = parser.parse_args()
    emulated = OriginalArithmetic(args.binary)
    cases = [(800, 1000, a) for a in (5, -5, 45)]
    cases += [(w, h, a) for w, h in ((10, 15), (25, 25), (50, 30), (97, 131))
              for a in (.0102, .1, 5, 20, 30, 45, 60, 70, 89.9, 90)]
    cases += [(w, h, a) for w in range(1, 21) for h in range(1, 21)
              for a in (30, 60, 90, 45, .1, 5)]
    rng = random.Random(20261203)
    cases += [(rng.randrange(1, 251), rng.randrange(1, 251),
               rng.choice((rng.randrange(1, 900) / 10, 89.999999999, 90, 30, 60)))
              for _ in range(args.random_cases)]
    report = {"source_sha256": SOURCE_SHA256, "unicorn": unicorn.__version__,
              "entry": "0x55ba97", "stop": "0x55bbb3", "fpu_control": "0x1332",
              "scope": "Arithmetic emulation only, not Windows or PDF output verification.", "cases": []}
    for w, h, a in cases:
        original = emulated.run(w, h, a)
        result = midline_size(w, h, a)
        result = list(result) if result else None
        report["cases"].append(dict(input=[w, h, a], original=original,
                                    implementation=result, match=original == result))
    report["total"] = len(report["cases"])
    report["mismatches"] = sum(not case["match"] for case in report["cases"])
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("total", "mismatches")}))
    return bool(report["mismatches"])


if __name__ == "__main__":
    sys.exit(main())
