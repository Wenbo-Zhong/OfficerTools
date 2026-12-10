"""Capture original cumulative pixelate frames with independent Wine sampling."""
import argparse
import hashlib
import json
import re
import struct
from pathlib import Path

import capstone
import pefile
from PIL import Image
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_EAX, UC_X86_REG_ECX, UC_X86_REG_EDX, UC_X86_REG_EIP, UC_X86_REG_ESP

from tools.verify_original_curl import OriginalCurl, STYLES, KEYS
from tools.verify_original_picshow import patterns


class OriginalPixelate(OriginalCurl):
    def __init__(self, path, library, manifest):
        super().__init__(path, library, manifest, (*STYLES, 168), (*KEYS, "pixelate"))
        pe = pefile.PE(str(Path(path).resolve()))
        base = pe.OPTIONAL_HEADER.ImageBase
        decoder = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
        start = self.profile["functions"][168]
        following = struct.unpack("<II", pe.get_data(self.profile["table"]-base+168*8, 8))[1]
        instructions = list(decoder.disasm(pe.get_data(start-base, following-start), start))
        maxima = {int(i.op_str, 16) for index, i in enumerate(instructions)
                  if index and i.mnemonic == "call" and i.op_str.startswith("0x")
                  and instructions[index-1].op_str == "edx, 2"}
        if len(maxima) != 1:
            raise ValueError("Unexpected original pixelate size clamp")
        for address in maxima:
            self.cpu.hook_add(UC_HOOK_CODE, self._maximum, begin=address, end=address)
        calls = [int(i.op_str, 16) for i in instructions if i.mnemonic == "call" and i.op_str.startswith("0x")]
        self.merge = calls[-2]
        self.cpu.hook_add(UC_HOOK_CODE, self._merge, begin=self.merge, end=self.merge)
        for instruction in decoder.disasm(pe.get_data(self.merge-base, 600), self.merge):
            if instruction.mnemonic == "call" and instruction.op_str == "dword ptr [edx + 0x2c]":
                self.virtual_calls[instruction.address] = "width"
                self.cpu.hook_add(UC_HOOK_CODE, self._dimension,
                                  begin=instruction.address, end=instruction.address)
            if instruction.mnemonic == "ret" and instruction.op_str == "0x10":
                break

    def _maximum(self, cpu, address, size, user):
        values = [cpu.reg_read(register) for register in (UC_X86_REG_EAX, UC_X86_REG_EDX)]
        self._return(max(v if v < 2**31 else v-2**32 for v in values))

    def _dimension(self, cpu, address, size, user):
        if cpu.reg_read(UC_X86_REG_EAX) not in (0x2002000, 0x2003000):
            raise ValueError("Unexpected original pixelate dimension input")
        cpu.reg_write(UC_X86_REG_EAX, getattr(self, self.virtual_calls[address]))
        cpu.reg_write(UC_X86_REG_EIP, address+size)

    def _merge(self, cpu, address, size, user):
        height, width, y, x = struct.unpack("<4i", cpu.mem_read(cpu.reg_read(UC_X86_REG_ESP)+4, 16))
        self.calls.append(dict(api="MergeTransparent", arguments=[
            cpu.reg_read(UC_X86_REG_ECX), x, y, width, height]))
        if min(x, y) < 0 or x+width > self.width or y+height > self.height:
            raise ValueError("Bounded pixelate probe rejected an out-of-image merge rectangle")

    def sequence(self, size, percentages):
        before, after = patterns(*size)
        current = before.copy()
        rows = []
        try:
            for percent in percentages:
                row = self.draw(168, size, percent, current, after)
                current.close()
                current = Image.frombytes("RGB", size, row.pop("pixels"))
                row.pop("coefficients")
                row["calls"] = self.calls
                rows.append(row)
            return rows
        finally:
            before.close()
            after.close()
            current.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("originals", type=Path, nargs=3)
    parser.add_argument("--sampling-library", type=Path, required=True)
    parser.add_argument("--sampling-manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--extended", action="store_true",
                        help="Include narrow supported canvases, reverse calls and bounded invalid-size probes.")
    options = parser.parse_args()
    baseline, sources, probe_baseline = None, [], None
    for path in options.originals:
        oracle, sequences = OriginalPixelate(path, options.sampling_library, options.sampling_manifest), []
        sizes = [(4, 4), (9, 7), (31, 19), (19, 31), (64, 48), (65, 49), (403, 201)]
        paths = [list(range(101)), [0, 25, 50, 75, 100],
                 [0, 1, 1, 10, 25, 25, 41, 50, 59, 60, 99, 100]]
        if options.extended:
            sizes += [(4, 9), (9, 4), (4, 31), (31, 4)]
            paths += [[0, 60, 50, 41, 40, 25, 1, 0, 50, 99, 100, 50, 0],
                      [0, 50, 50, 41, 41, 59, 60, 60, 50, 100],
                      [100, 99, 75, 60, 59, 51, 50, 49, 41, 40, 25, 1, 0]]
        for size in sizes:
            for percentages in paths:
                sequences.append(dict(size=list(size), percentages=percentages,
                                      frames=oracle.sequence(size, percentages)))
        probes = []
        if options.extended:
            for size in [(a,b) for a in range(1,5) for b in range(1,5) if min(a,b)<4] + [
                (1,31),(2,31),(3,31),(31,1),(31,2),(31,3)]:
                try:
                    oracle.sequence(size, list(range(101)))
                except RuntimeError as error:
                    match = re.search(r"percent (\d+),", str(error))
                    probes.append(dict(size=list(size), stopped_at=int(match.group(1)),
                                       reason="Bounded probe rejected out-of-image merge",
                                       rectangle=oracle.calls[-1]["arguments"][1:]))
                else:
                    raise ValueError(("Expected bounded invalid-size rejection", size))
            if probe_baseline is None:
                probe_baseline = probes
            elif probe_baseline != probes:
                raise ValueError("The shipped invalid-size merge bounds disagree")
        if baseline is None:
            baseline = sequences
        elif baseline != sequences:
            raise ValueError("The three shipped pixelate sequences disagree")
        report = dict(file=path.name, sha256=oracle.source_sha256, sequences=len(sequences),
                      frames=sum(len(s["frames"]) for s in sequences), merge=hex(oracle.merge))
        sources.append(report)
        print(json.dumps(report), flush=True)
    result = dict(
        boundary="Original cumulative pixelate and blend instructions with substituted bitmap "
                 "and heap; independent Wine clipping/sampling; Windows/GDI not run",
        sources=sources, sequences=baseline)
    if options.extended:
        result["invalid_size_probes"] = probe_baseline
    options.output.write_text(json.dumps(result, separators=(",", ":")))


if __name__ == "__main__":
    main()
