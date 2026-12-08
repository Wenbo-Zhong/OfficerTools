"""Execute original page reflect instructions around independent signed GDI sampling.

Original integer band geometry, reflect delta generation and RGB writes run
in Unicorn. TBitmap access and heap calls are declared substitutes; StretchBlt
and BitBlt use the separately pinned Wine C clipping/row oracle.
"""
import argparse
import ctypes
import hashlib
import json
import struct
from pathlib import Path

import capstone
import numpy as np
import pefile
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_EAX, UC_X86_REG_ECX, UC_X86_REG_EDX, UC_X86_REG_EIP, UC_X86_REG_ESP

from tools.verify_original_picshow import signed
from tools.verify_original_polygons import OriginalPolygon
from tools.verify_original_pivot import OriginalPivot
from tools.verify_original_stretch import SAMPLING_HASHES

STYLES = (14, 15, 31, 32)
KEYS = ("unroll-left", "unroll-right", "unroll-top", "unroll-bottom")


class OriginalCurl(OriginalPolygon):
    instruction_limit = 8_000_000
    _scanline = OriginalPivot._scanline
    draw = OriginalPivot.draw

    def __init__(self, path, library, manifest, styles=STYLES, keys=KEYS):
        super().__init__(path, styles, keys)
        evidence = json.loads(Path(manifest).read_text())
        if evidence["source_sha256"] != SAMPLING_HASHES or evidence["failures"]:
            raise ValueError("Unverified signed sampling oracle")
        self.sampler = ctypes.CDLL(str(Path(library).resolve()))
        self.sampler.sample_signed_axis.argtypes = [ctypes.c_int]*7+[ctypes.POINTER(ctypes.c_int)]
        self.sampler.sample_signed_axis.restype = ctypes.c_int
        self.axis_cache, self.helpers, self.virtual_calls = {}, {}, {}
        pe = pefile.PE(str(Path(path).resolve()))
        base = pe.OPTIONAL_HEADER.ImageBase
        decoder = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
        for style in (14, 31):
            start = self.profile["functions"][style]
            following = struct.unpack("<II", pe.get_data(self.profile["table"]-base+style*8, 8))[1]
            calls = [int(i.op_str, 16)
                     for i in decoder.disasm(pe.get_data(start-base, following-start), start)
                     if i.mnemonic == "call" and i.op_str.startswith("0x")]
            helper = calls[-1]
            self.helpers[helper] = "ApplyHReflect" if style == 14 else "ApplyVReflect"
            self.cpu.hook_add(UC_HOOK_CODE, self._reflect, begin=helper, end=helper)
            direct_calls = []
            for instruction in decoder.disasm(pe.get_data(helper-base, 1000), helper):
                if instruction.mnemonic == "call":
                    if instruction.op_str in ("dword ptr [edx + 0x2c]", "dword ptr [edx + 0x20]"):
                        self.virtual_calls[instruction.address] = (
                            "width" if instruction.op_str.endswith("0x2c]") else "height")
                        self.cpu.hook_add(UC_HOOK_CODE, self._dimension,
                                          begin=instruction.address, end=instruction.address)
                    elif instruction.op_str.startswith("0x"):
                        target = int(instruction.op_str, 16)
                        if target != self.profile["scanline"]:
                            direct_calls.append(target)
                if instruction.mnemonic == "ret" and instruction.op_str == "4":
                    break
            if style == 14:
                if len(direct_calls) != 2:
                    raise ValueError("Unexpected original reflect heap calls")
                self.allocate, self.free = direct_calls
                self.cpu.hook_add(UC_HOOK_CODE, self._allocate, begin=self.allocate, end=self.allocate)
                self.cpu.hook_add(UC_HOOK_CODE, self._free, begin=self.free, end=self.free)

    def _dimension(self, cpu, address, size, user):
        if cpu.reg_read(UC_X86_REG_EAX) != 0x2002000:
            raise ValueError("Unexpected original reflect bitmap dimension input")
        cpu.reg_write(UC_X86_REG_EAX, getattr(self, self.virtual_calls[address]))
        cpu.reg_write(UC_X86_REG_EIP, address+size)

    def _reflect(self, cpu, address, size, user):
        band = struct.unpack("<i", cpu.mem_read(cpu.reg_read(UC_X86_REG_ESP)+4, 4))[0]
        self.calls.append(dict(api=self.helpers[address], arguments=[
            cpu.reg_read(UC_X86_REG_EDX)&255, signed(cpu.reg_read(UC_X86_REG_ECX)), band]))

    def _allocate(self, cpu, address, size, user):
        count = cpu.reg_read(UC_X86_REG_EAX)
        if not 8 <= count <= 4096:
            raise ValueError("Unexpected original reflect allocation size")
        cpu.mem_write(0x2070000, b"\0"*count)
        self._return(0x2070000)

    def _free(self, cpu, address, size, user):
        if cpu.reg_read(UC_X86_REG_EAX) != 0x2070000:
            raise ValueError("Unexpected original reflect free")
        self._return(0)

    def axis(self, source_start, source_length, destination_start, destination_length, limit, horizontal):
        key = source_start, source_length, destination_start, destination_length, limit, horizontal
        if key not in self.axis_cache:
            output = (ctypes.c_int*limit)()
            self.sampler.sample_signed_axis(source_start, source_length, destination_start,
                                            destination_length, limit, limit, horizontal, output)
            self.axis_cache[key] = np.asarray(list(output), dtype=np.int64)
        return self.axis_cache[key]

    def _import(self, cpu, address, size, user):
        api = self.imports[address]
        if api not in ("StretchBlt", "BitBlt"):
            return super()._import(cpu, address, size, user)
        count = 11 if api == "StretchBlt" else 9
        args = [signed(v) for v in struct.unpack(
            "<"+"I"*count, cpu.mem_read(cpu.reg_read(UC_X86_REG_ESP)+4, count*4))]
        if api == "StretchBlt":
            dst, dx, dy, dw, dh, src, sx, sy, sw, sh, rop = args
        else:
            dst, dx, dy, dw, dh, src, sx, sy, rop = args
            sw, sh = dw, dh
        if dst != 0x2002000 or src not in (0x2002000, 0x2003000) or rop != 0xcc0020:
            raise ValueError("Unexpected original curl drawing request")
        length = self.width*self.height*4
        raw = bytes(cpu.mem_read(0x2020000, length))
        output = np.frombuffer(raw, dtype=np.uint8).reshape(self.height, self.width, 4)[::-1].copy()
        source = output.copy() if src == dst else np.frombuffer(
            bytes(cpu.mem_read(0x2080000, length)), dtype=np.uint8).reshape(self.height, self.width, 4)[::-1]
        xs = self.axis(sx, sw, dx, dw, self.width, 1)
        ys = self.axis(sy, sh, dy, dh, self.height, 0)
        valid_x, valid_y = np.flatnonzero(xs >= 0), np.flatnonzero(ys >= 0)
        output[valid_y[:, None], valid_x] = source[ys[valid_y, None], xs[valid_x]]
        cpu.mem_write(0x2020000, output[::-1].tobytes())
        self.calls.append(dict(api=api, arguments=args, result=1))
        self._return(1, count)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("originals", type=Path, nargs=3)
    parser.add_argument("--sampling-library", type=Path, required=True)
    parser.add_argument("--sampling-manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args()
    baseline, sources = None, []
    for path in options.originals:
        oracle, rows = OriginalCurl(path, options.sampling_library, options.sampling_manifest), []
        for size in ((1, 1), (2, 2), (9, 7), (31, 19), (19, 31), (64, 48), (65, 49),
                     (403, 201), (201, 403), (1301, 19), (19, 1301)):
            for style in STYLES:
                for percent in (0, 1, 2, 10, 25, 33, 49, 50, 51, 67, 75, 90, 98, 99, 100):
                    row = oracle.draw(style, size, percent)
                    row.pop("pixels")
                    row.pop("coefficients")
                    row["calls"] = oracle.calls
                    rows.append(row)
        if baseline is None:
            baseline = rows
        elif baseline != rows:
            raise ValueError("The three shipped curl originals disagree")
        report = dict(file=path.name, sha256=oracle.source_sha256, records=len(rows),
                      names=oracle.names, helpers={hex(k): v for k, v in oracle.helpers.items()})
        sources.append(report)
        print(json.dumps(report), flush=True)
    options.output.write_text(json.dumps(dict(
        boundary="Original integer band and reflect RGB loop; bitmap/heap substituted; "
                 "independent Wine signed GDI compatibility sampling; Windows/GDI not run",
        sources=sources, records=baseline), separators=(",", ":")))
    print("matched", len(baseline), "curl pixel records per shipped original")


if __name__ == "__main__":
    main()
