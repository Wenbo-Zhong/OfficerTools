"""Run the shipped pivot pixel loop with substituted TBitmap dimension/scanline access.

The x87 SinCos, Trunc, 32-bit products, SmallInt conversion and pixel writes
execute as original instructions. Windows, GDI and a complete application do
not execute. Only verified original hashes from the common probe are accepted.
"""
import argparse
import hashlib
import json
import struct
from pathlib import Path

import capstone
import pefile
from PIL import Image
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import (
    UC_X86_REG_EAX, UC_X86_REG_EBP, UC_X86_REG_EDX, UC_X86_REG_EIP,
    UC_X86_REG_FPCW,
)

from tools.verify_original_picshow import patterns
from tools.verify_original_polygons import OriginalPolygon

STYLES = (120, 121, 122, 123)
KEYS = ("pivot-top-left", "pivot-bottom-left", "pivot-top-right", "pivot-bottom-right")


class OriginalPivot(OriginalPolygon):
    instruction_limit = 8_000_000

    def __init__(self, path):
        super().__init__(path, STYLES, KEYS)
        pe = pefile.PE(str(Path(path).resolve()))
        base = pe.OPTIONAL_HEADER.ImageBase
        decoder = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
        start, following = (self.profile["functions"][style] for style in (120, 121))
        calls = [int(i.op_str, 16)
                 for i in decoder.disasm(pe.get_data(start-base, following-start), start)
                 if i.mnemonic == "call" and i.op_str.startswith("0x")]
        if len(calls) != 1:
            raise ValueError("Unexpected original pivot helper dispatch")
        self.helper = calls[0]
        self.virtual_calls = {}
        for instruction in decoder.disasm(pe.get_data(self.helper-base, 600), self.helper):
            if instruction.mnemonic == "call" and instruction.op_str in (
                    "dword ptr [edx + 0x2c]", "dword ptr [edx + 0x20]"):
                self.virtual_calls[instruction.address] = (
                    "width" if instruction.op_str.endswith("0x2c]") else "height")
                self.cpu.hook_add(UC_HOOK_CODE, self._dimension,
                                  begin=instruction.address, end=instruction.address)
            if instruction.mnemonic == "ret":
                break
        if sorted(self.virtual_calls.values()) != ["height", "width"]:
            raise ValueError("Unexpected original bitmap dimension dispatch")
        self.cpu.reg_write(UC_X86_REG_FPCW, 0x137f)

    def _dimension(self, cpu, address, size, user):
        if cpu.reg_read(UC_X86_REG_EAX) != 0x2003000:
            raise ValueError("Unexpected original bitmap dimension input")
        self.coefficients = list(struct.unpack(
            "<ii", cpu.mem_read(cpu.reg_read(UC_X86_REG_EBP)-0x28, 8)))
        cpu.reg_write(UC_X86_REG_EAX, getattr(self, self.virtual_calls[address]))
        cpu.reg_write(UC_X86_REG_EIP, address+size)

    def _scanline(self, cpu, address, size, user):
        bitmap, row = cpu.reg_read(UC_X86_REG_EAX), cpu.reg_read(UC_X86_REG_EDX)
        if bitmap not in (0x2002000, 0x2003000) or not 0 <= row < self.height:
            raise ValueError("Unexpected original pivot scanline")
        base = 0x2020000 if bitmap == 0x2002000 else 0x2080000
        self._return(base+(self.height-1-row)*self.width*4)

    def draw(self, style, size, percent, before=None, after=None):
        owned = before is None and after is None
        if owned:
            before, after = patterns(*size)
        if before.size != size or after.size != size or size[0]*size[1] > 81920:
            raise ValueError("Pivot probe requires equal RGB images, at most 81920 pixels")
        try:
            self.cpu.mem_write(0x2020000, before.tobytes("raw", "BGRX", 0, -1))
            self.cpu.mem_write(0x2080000, after.tobytes("raw", "BGRX", 0, -1))
            self.coefficients = None
            row = self.invoke(style, *size, percent)
            if percent in (0, 100):
                output = (after if percent else before).tobytes()
            else:
                raw = bytes(self.cpu.mem_read(0x2020000, size[0]*size[1]*4))
                with Image.frombytes("RGB", size, raw, "raw", "BGRX", 0, -1) as image:
                    output = image.tobytes()
            return {key: row[key] for key in ("original_style", "effect", "size", "progress")} | {
                "coefficients": self.coefficients,
                "sha256": hashlib.sha256(output).hexdigest(), "pixels": output}
        finally:
            if owned:
                before.close()
                after.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("originals", type=Path, nargs=3)
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args()
    baseline, sources = None, []
    for path in options.originals:
        oracle, rows = OriginalPivot(path), []
        for size in ((1, 1), (2, 2), (9, 7), (31, 19), (19, 31), (65, 49), (64, 48)):
            for style in STYLES:
                for percent in range(101):
                    row = oracle.draw(style, size, percent)
                    row.pop("pixels")
                    rows.append(row)
        if baseline is None:
            baseline = rows
        elif baseline != rows:
            raise ValueError("The three shipped pivot originals disagree")
        report = dict(file=path.name, sha256=oracle.source_sha256, records=len(rows),
                      names=oracle.names, helper=hex(oracle.helper),
                      virtual_calls={hex(key): value for key, value in oracle.virtual_calls.items()})
        sources.append(report)
        print(json.dumps(report), flush=True)
    options.output.write_text(json.dumps(dict(
        boundary="Original pixel loop, x87 and integer arithmetic; bitmap access substituted; "
                 "Windows/GDI and complete original application not run",
        sources=sources, records=baseline), separators=(",", ":")))
    print("matched", len(baseline), "original pivot pixel records per shipped original")


if __name__ == "__main__":
    main()
