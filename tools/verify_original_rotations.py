"""Original rotation/sweep vertices with substituted allocation and bitmap handles."""
import argparse
import hashlib
import json
import struct
import zlib
from pathlib import Path

import capstone
import pefile
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_EAX, UC_X86_REG_EIP, UC_X86_REG_FPCW

from tools.verify_original_polygons import OriginalPolygon
from tools.verify_original_polygons import pixels, compact
from tools.verify_original_picshow import patterns
from tools.verify_polygon_sampling import Winding, WINE_REVISION, REGION_HASH, LIST_HASH

STYLES = (144, 145, 150, 151, 152)
KEYS = ("sweep-clockwise", "sweep-anticlockwise", "rotating-box", "rotating-star", "spiral-box")


class OriginalRotation(OriginalPolygon):
    def __init__(self, path):
        super().__init__(path, STYLES, KEYS)
        pe = pefile.PE(str(Path(path).resolve()))
        base = pe.OPTIONAL_HEADER.ImageBase
        decoder = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
        self.handle = 0
        self.virtual_calls = []
        for style in (150, 151, 152):
            start = self.profile["functions"][style]
            following = struct.unpack("<II", pe.get_data(self.profile["table"]-base+style*8, 8))[1]
            calls = [i for i in decoder.disasm(pe.get_data(start-base, following-start), start)
                     if i.mnemonic == "call" and i.op_str == "dword ptr [edx + 0x64]"]
            if len(calls) != 1:
                raise ValueError("Unexpected original bitmap handle dispatch")
            address = calls[0].address
            self.virtual_calls.append(address)
            self.cpu.hook_add(UC_HOOK_CODE, self._handle, begin=address, end=address)
        start = self.profile["functions"][144]
        following = self.profile["functions"][145]
        calls = [int(i.op_str, 16)
                 for i in decoder.disasm(pe.get_data(start-base, following-start), start)
                 if i.mnemonic == "call" and i.op_str.startswith("0x")]
        slice_function = calls[2]
        instructions = []
        for instruction in decoder.disasm(pe.get_data(slice_function-base, 512), slice_function):
            instructions.append(instruction)
            if instruction.mnemonic == "ret" and instruction.op_str == "0x1c":
                break
        calls = [int(i.op_str, 16) for i in instructions
                 if i.mnemonic == "call" and i.op_str.startswith("0x")]
        self.slice_function, self.allocate, self.free = slice_function, calls[0], calls[-1]
        self.cpu.hook_add(UC_HOOK_CODE, self._allocate, begin=self.allocate, end=self.allocate)
        self.cpu.hook_add(UC_HOOK_CODE, self._free, begin=self.free, end=self.free)
        # Retain x87 extended precision and nearest/even rounding.
        self.cpu.reg_write(UC_X86_REG_FPCW, 0x137f)

    def _handle(self, cpu, address, size, user):
        if cpu.reg_read(UC_X86_REG_EAX) != 0x2003000:
            raise ValueError("Unexpected original bitmap handle input")
        cpu.reg_write(UC_X86_REG_EAX, self.handle)
        cpu.reg_write(UC_X86_REG_EIP, address+size)

    def _allocate(self, cpu, address, size, user):
        size = cpu.reg_read(UC_X86_REG_EAX)
        if not 8 <= size <= 808:
            raise ValueError(("Unexpected original sweep allocation", size))
        cpu.mem_write(0x2080000, b"\0"*size)
        self._return(0x2080000)

    def _free(self, cpu, address, size, user):
        if cpu.reg_read(UC_X86_REG_EAX) != 0x2080000:
            raise ValueError("Unexpected original sweep allocation release")
        self._return(0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("originals", type=Path, nargs=3)
    parser.add_argument("--winding-library", type=Path, required=True)
    parser.add_argument("--winding-manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args()
    manifest = json.loads(options.winding_manifest.read_text())
    if (manifest["region_sha256"], manifest["list_sha256"], manifest["failures"]) != (
            REGION_HASH, LIST_HASH, 0):
        raise ValueError("Unexpected winding oracle")
    winding = Winding(options.winding_library)
    baseline, sources = None, []
    for path in options.originals:
        oracle, records = OriginalRotation(path), []
        for size in ((1, 1), (2, 2), (9, 7), (31, 19), (19, 31), (64, 48), (65, 49),
                     (403, 201), (201, 403)):
            before, after = patterns(*size)
            crc = zlib.crc32(after.tobytes())
            for style in STYLES:
                for handle in ((0,) if style in (144, 145) else (0, 1, crc)):
                    oracle.handle = handle
                    for percent in (0, 1, 2, 10, 25, 33, 49, 50, 51, 67, 75, 90, 98, 99, 100):
                        row = oracle.draw(style, size, percent)
                        row["sha256"] = hashlib.sha256(pixels(row, before, after, winding)).hexdigest()
                        records.append(compact(row) | dict(
                            handle=handle, identity="bitmap-crc32" if handle == crc else "controlled-handle"))
            before.close()
            after.close()
        if baseline is None:
            baseline = records
        elif baseline != records:
            raise ValueError("The shipped rotation/sweep originals disagree")
        report = dict(file=path.name, sha256=oracle.source_sha256, records=len(records),
                      virtual_handle_calls=[hex(address) for address in oracle.virtual_calls],
                      slice_function=hex(oracle.slice_function), allocation=hex(oracle.allocate),
                      release=hex(oracle.free), names=oracle.names,
                      functions={style: hex(oracle.profile["functions"][style]) for style in STYLES})
        sources.append(report)
        print(json.dumps(report), flush=True)
    options.output.write_text(json.dumps(dict(
        boundary="Original x87 trigonometry, nearest/even rounding and polygon vertices; allocation/"
                 "handle/Win32 shell substituted; Wine winding pixels; Windows GDI not run",
        sources=sources, wine_revision=WINE_REVISION, winding_source_sha256=REGION_HASH,
        x87_control_word="0x137f", records=baseline), separators=(",", ":")))
    print("matched", len(baseline), "rotation/sweep vertex and compatibility pixel records in each original")


if __name__ == "__main__":
    main()
