"""Execute acquired PdfDeskew Hough instructions on supplied monochrome pixels.

Only bitmap getters, memory allocation and clearing are substituted. The x87
table generation, fixed-point votes and peak selection run the original bytes.
This is an arithmetic oracle, not a Windows or PDF-output verification.
"""
import hashlib
import argparse
import json
from pathlib import Path
import random
import struct
import sys

import pefile
from PIL import Image
import unicorn
from unicorn import Uc, UC_ARCH_X86, UC_MODE_32, UC_HOOK_CODE
from unicorn.x86_const import (
    UC_X86_REG_EAX, UC_X86_REG_EBP, UC_X86_REG_EBX, UC_X86_REG_ECX, UC_X86_REG_EDX,
    UC_X86_REG_EIP, UC_X86_REG_ESP,
)

SOURCE_SHA256 = "ae2d210799c669b6ade7ec54150d1aa2261c9be882085b9cda293f163975ed0d"


class OriginalHough:
    def __init__(self, binary):
        raw = Path(binary).read_bytes()
        if hashlib.sha256(raw).hexdigest() != SOURCE_SHA256:
            raise ValueError("Only the acquired, documented binary is supported.")
        pe = pefile.PE(data=raw)
        self.cpu = cpu = Uc(UC_ARCH_X86, UC_MODE_32)
        mapped = pe.get_memory_mapped_image()
        cpu.mem_map(pe.OPTIONAL_HEADER.ImageBase, (len(mapped)+4095) & ~4095)
        cpu.mem_write(pe.OPTIONAL_HEADER.ImageBase, mapped)
        cpu.mem_map(0x2000000, 0x20000)
        cpu.mem_map(0x3000000, 0x1000000)
        self.bitmap, self.vtable, self.progress = 0x2003000, 0x2003100, 0x2003200
        cpu.mem_write(self.bitmap, struct.pack("<I", self.vtable))
        methods = [0x2002000, 0, 0x2002020, 0x2002030, 0x2002040]
        cpu.mem_write(self.vtable, struct.pack("<5I", *methods))
        for address in (0x2002000, 0x2002020, 0x2002030, 0x2002040):
            cpu.mem_write(address, b"\xc3")
            cpu.hook_add(UC_HOOK_CODE, self._bitmap, begin=address, end=address)
        for address in (0x402a40, 0x408358, 0x5a1324):
            cpu.hook_add(UC_HOOK_CODE, self._runtime, begin=address, end=address)
        # fninit; fldcw [control]; jmp original entry.
        start = 0x2001000
        cpu.mem_write(0x2001200, struct.pack("<H", 0x1332))
        cpu.mem_write(start, b"\xdb\xe3\xd9\x2d" + struct.pack("<I", 0x2001200)
                      + b"\xe9" + struct.pack("<i", 0x552350-(start+13)))
        cpu.mem_write(0x2003300, bytes((128, 64, 32, 16, 8, 4, 2, 1)))
        cpu.mem_write(0x7009b0, struct.pack("<I", 0x2003300))

    def _allocate(self, size):
        result = self.heap
        self.heap = (self.heap+size+15) & ~15
        if self.heap >= 0x4000000:
            raise ValueError("Oracle memory exhausted.")
        return result

    def _return(self, value=None, arguments=0):
        cpu = self.cpu
        stack = cpu.reg_read(UC_X86_REG_ESP)
        target = struct.unpack("<I", cpu.mem_read(stack, 4))[0]
        if value is not None:
            cpu.reg_write(UC_X86_REG_EAX, value)
        cpu.reg_write(UC_X86_REG_ESP, stack+4+arguments)
        cpu.reg_write(UC_X86_REG_EIP, target)

    def _bitmap(self, cpu, address, size, user):
        if address == 0x2002000:
            row = cpu.reg_read(UC_X86_REG_EDX)
            if not 0 <= row < self.height:
                raise ValueError("Invalid original bitmap row.")
            result = self.data + row*self.stride
        elif address == 0x2002020:
            result = self.height
        elif address == 0x2002030:
            result = self.width
        else:
            result = 1
        self._return(result)

    def _runtime(self, cpu, address, size, user):
        if address == 0x402a40:
            self._return(self._allocate(cpu.reg_read(UC_X86_REG_EAX)))
        elif address == 0x408358:
            length = cpu.reg_read(UC_X86_REG_EDX)
            cpu.mem_write(cpu.reg_read(UC_X86_REG_EAX), bytes(length))
            self._return()
        else:
            width = cpu.reg_read(UC_X86_REG_ECX)
            stack = cpu.reg_read(UC_X86_REG_ESP)
            depth, height = struct.unpack("<2I", cpu.mem_read(stack+4, 8))
            if depth != 32:
                raise ValueError("Expected a 32-bit accumulator.")
            stride = width*4
            accumulator = self._allocate(0x20)
            data = self._allocate(stride*height)
            cpu.mem_write(accumulator, struct.pack("<6I", 0, width, height, depth, stride, data))
            self._return(accumulator, arguments=8)

    def run(self, image, maximum=10):
        cpu = self.cpu
        self.width, self.height = image.size
        self.stride = (self.width+31)//32*4
        self.heap = 0x3000000
        self.data = self._allocate(self.stride*self.height)
        pixels = image.convert("1", dither=Image.Dither.NONE).tobytes()
        packed = bytearray(b"\xff"*(self.stride*self.height))
        row_bytes = (self.width+7)//8
        for row in range(self.height):
            packed[row*self.stride:row*self.stride+row_bytes] = pixels[row*row_bytes:(row+1)*row_bytes]
        # White padding is required: original visits every bit in its DIB stride.
        if self.width % 8:
            for row in range(self.height):
                packed[row*self.stride+row_bytes-1] |= (1 << (8-self.width % 8))-1
        cpu.mem_write(self.data, bytes(packed))
        stack = 0x2010000
        cpu.mem_write(stack-0x200, bytes(0x300))
        cpu.mem_write(stack, struct.pack("<Id", 0x2001100, .1))
        cpu.reg_write(UC_X86_REG_ESP, stack)
        cpu.reg_write(UC_X86_REG_EAX, self.bitmap)
        cpu.reg_write(UC_X86_REG_EDX, self.progress)
        # Original argument is total window width, not its half-width.
        cpu.reg_write(UC_X86_REG_ECX, int(maximum*2))
        cpu.emu_start(0x2001000, 0x552786, timeout=60_000_000)
        if cpu.reg_read(UC_X86_REG_EIP) != 0x552786:
            raise RuntimeError("Original Hough did not finish within 60 seconds.")
        frame = cpu.reg_read(UC_X86_REG_EBP)
        result = struct.unpack("<d", cpu.mem_read(frame-0x18, 8))[0]
        best_votes = cpu.reg_read(UC_X86_REG_EBX)
        sine_ptr = struct.unpack("<I", cpu.mem_read(frame-0x74, 4))[0]
        cosine_ptr = struct.unpack("<I", cpu.mem_read(frame-0x78, 4))[0]
        return {"angle": result, "votes": best_votes,
                "sine": list(struct.unpack("<1800i", cpu.mem_read(sine_ptr, 7200))),
                "cosine": list(struct.unpack("<1800i", cpu.mem_read(cosine_ptr, 7200)))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--random-cases", type=int, default=200)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from officertools.engine.pdf.analysis import otsu
    from officertools.engine.scan_geometry import _hough_components, hough_votes
    oracle = OriginalHough(args.binary)
    image = Image.new("1", (30, 35), 1)
    for x in range(2, 25):
        for y in (8+x//10, 20+x//10):
            image.putpixel((x, y), 0)
    cases = [("small-lines", image)]
    rng = random.Random(20261205)
    for trial in range(max(0, args.random_cases)):
        width, height = rng.randrange(12, 61), rng.randrange(12, 81)
        image = Image.new("1", (width, height), 1)
        slope = rng.choice((-.17, -.09, 0, .07, .15))
        for x in range(width//5, width*4//5):
            for base in (height//3, height*2//3):
                y = int(base+x*slope)
                if 0 <= y < height:
                    image.putpixel((x, y), 0)
        for _ in range(trial % 5):
            image.putpixel((rng.randrange(width), rng.randrange(height)), 0)
        cases.append(("random-"+str(trial), image))
    records = []
    for name, image in cases:
        original = oracle.run(image)
        actual = hough_votes(image, 10, otsu)
        differences = [i for i, (c, s) in enumerate(_hough_components())
                       if c != original["cosine"][i] or s != original["sine"][i]]
        record = {"name": name, "size": list(image.size), "original": original["angle"],
                  "implementation": actual, "votes": original["votes"],
                  "match": actual == original["angle"], "table_differences": differences}
        records.append(record)
        print(json.dumps(record), flush=True)
    report = {"source_sha256": SOURCE_SHA256, "unicorn": unicorn.__version__,
              "entry": "0x552350", "stop": "0x552786", "fpu_control": "0x1332",
              "scope": __doc__.strip(), "total": len(records),
              "mismatches": sum(not item["match"] or bool(item["table_differences"])
                                for item in records),
              "cases": records}
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("total", "mismatches")}), flush=True)
    return bool(report["mismatches"])


if __name__ == "__main__":
    sys.exit(main())
