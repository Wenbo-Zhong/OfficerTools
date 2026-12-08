"""Run shipped GetScanLine pointer arithmetic for both signed DIB heights.

Bitmap realization and handle/type queries are substituted; the original
row validation, signed-height branch, stride function and pointer arithmetic
execute. This does not create a real Windows bitmap.
"""
import argparse
import hashlib
import json
import struct
from pathlib import Path

import capstone
import pefile
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_EAX, UC_X86_REG_EDX, UC_X86_REG_EIP, UC_X86_REG_ESP

from tools.verify_original_picshow import OriginalEffects


class OriginalScanline(OriginalEffects):
    def _scanline(self, cpu, address, size, user):
        pass

    def __init__(self, path):
        super().__init__(path)
        pe = pefile.PE(str(path))
        start = self.profile["scanline"]
        decoder = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
        calls = []
        raw = bytearray()
        for instruction in decoder.disasm(pe.get_data(start-pe.OPTIONAL_HEADER.ImageBase, 700), start):
            raw.extend(instruction.bytes)
            if instruction.mnemonic == "call" and instruction.op_str.startswith("0x"):
                calls.append(int(instruction.op_str, 16))
            if instruction.mnemonic == "ret":
                break
        if len(calls) != 5:
            raise ValueError("Unexpected original GetScanLine interfaces")
        self.code_sha256 = hashlib.sha256(raw).hexdigest()
        # Realization, bitmap handle and type check. Keep the original stride
        # calculation; the exception branch is never taken for these valid rows.
        self.substitutions = [calls[0], calls[2], calls[3]]
        for address in self.substitutions:
            self.cpu.hook_add(UC_HOOK_CODE, self._interface, begin=address, end=address)

    def _interface(self, cpu, address, size, user):
        self._return(0)

    def pointer(self, width, height, row, negative):
        bitmap, image, bits, stack, stop = 0x200e000, 0x200e100, 0x2080000, 0x20f0000, 0x2001000
        descriptor = image+0x18
        self.cpu.mem_write(bitmap+0x28, struct.pack("<I", image))
        self.cpu.mem_write(descriptor+8, struct.pack("<i", height))
        self.cpu.mem_write(descriptor+0x14, struct.pack("<I", bits))
        header = descriptor+0x18
        self.cpu.mem_write(header+4, struct.pack("<ii", width, -height if negative else height))
        self.cpu.mem_write(header+0xe, struct.pack("<H", 32))
        self.cpu.mem_write(stack, struct.pack("<I", stop))
        self.cpu.reg_write(UC_X86_REG_EAX, bitmap)
        self.cpu.reg_write(UC_X86_REG_EDX, row)
        self.cpu.reg_write(UC_X86_REG_ESP, stack)
        self.cpu.emu_start(self.profile["scanline"], stop, count=1000)
        if self.cpu.reg_read(UC_X86_REG_EIP) != stop:
            raise ValueError("Original GetScanLine did not return")
        actual = self.cpu.reg_read(UC_X86_REG_EAX)
        expected = bits+(row if negative else height-1-row)*width*4
        if actual != expected:
            raise ValueError((width, height, row, negative, hex(actual), hex(expected)))
        return dict(size=[width, height], row=row, negative_height=negative, offset=actual-bits)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("originals", type=Path, nargs=3)
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args()
    baseline, sources = None, []
    for path in options.originals:
        oracle, rows = OriginalScanline(path), []
        for width, height in ((1, 1), (2, 2), (9, 7), (31, 19), (19, 31), (65, 49), (403, 201)):
            for negative in (False, True):
                for row in sorted({0, height//2, height-1}):
                    rows.append(oracle.pointer(width, height, row, negative))
        if baseline is None:
            baseline = rows
        elif baseline != rows:
            raise ValueError("Shipped scanline pointer arithmetic disagrees")
        sources.append(dict(file=path.name, sha256=oracle.source_sha256,
                            scanline=hex(oracle.profile["scanline"]), code_sha256=oracle.code_sha256,
                            substitutions=[hex(a) for a in oracle.substitutions], records=len(rows)))
        print(path.name, len(rows), "original signed-height pointers match", flush=True)
    options.output.write_text(json.dumps(dict(
        boundary=__doc__, sources=sources, records=baseline), indent=2))


if __name__ == "__main__":
    main()
