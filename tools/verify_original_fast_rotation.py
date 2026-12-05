"""Execute the acquired OfficeBox fast RGB rotation with bitmap storage hooks.

The numeric instructions, three shears, rounding and pixel blending are original
bytes. This verifies arithmetic, not Windows execution or complete PDF output.
"""
import argparse
import hashlib
import json
from pathlib import Path
import random
import struct
import sys

from PIL import Image
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import (
    UC_X86_REG_EAX, UC_X86_REG_ECX, UC_X86_REG_EDX,
    UC_X86_REG_EIP, UC_X86_REG_ESP,
)

from verify_original_hough import OriginalHough, SOURCE_SHA256


class OriginalFastRotation(OriginalHough):
    def __init__(self, binary):
        super().__init__(binary)
        cpu = self.cpu
        cpu.mem_write(self.vtable, struct.pack(
            "<11I", 0x2002000, 0, 0x2002020, 0x2002030, 0x2002040,
            0, 0, 0, 0, 0x2002050, 0x2002060))
        for address in (0x2002050, 0x2002060):
            cpu.mem_write(address, b"\xc3")
            cpu.hook_add(UC_HOOK_CODE, self._bitmap, begin=address, end=address)
        for address in (0x402a60, 0x408344, 0x412184, 0x5a2d4c,
                        0x5a480c, 0x5a3780, 0x5a35c0, 0x5a89ac):
            cpu.hook_add(UC_HOOK_CODE, self._runtime, begin=address, end=address)
        start = 0x2001000
        cpu.mem_write(start, b"\xdb\xe3\xd9\x2d" + struct.pack("<I", 0x2001200)
                      + b"\xe9" + struct.pack("<i", 0x5472a8-(start+13)))

    def _create(self, width, height, pixels=None, address=None):
        address = address or self._allocate(0x100)
        stride = (width*3+3) & ~3
        data = self._allocate(max(1, stride*height))
        self.images[address] = (width, height, stride, data)
        self.cpu.mem_write(address, struct.pack("<I", self.vtable))
        self.cpu.mem_write(data, bytes(stride*height))
        if pixels is not None:
            for y in range(height):
                self.cpu.mem_write(data+y*stride, pixels[y*width*3:(y+1)*width*3])
        return address

    def _pixels(self, address):
        w, h, stride, data = self.images[address]
        return b"".join(bytes(self.cpu.mem_read(data+y*stride, w*3)) for y in range(h))

    def _bitmap(self, cpu, address, size, user):
        target = cpu.reg_read(UC_X86_REG_EAX)
        width, height, stride, data = self.images[target]
        if address == 0x2002000:
            row = cpu.reg_read(UC_X86_REG_EDX)
            if not 0 <= row < height:
                raise ValueError("Invalid original bitmap row: " + str(row))
            self._return(data+row*stride)
        elif address == 0x2002020:
            self._return(height)
        elif address == 0x2002030:
            self._return(width)
        elif address == 0x2002040:
            self._return(5)
        elif address == 0x2002050:
            self._create(cpu.reg_read(UC_X86_REG_EDX), cpu.reg_read(UC_X86_REG_ECX), address=target)
            self._return(arguments=4)
        elif address == 0x2002060:
            source = cpu.reg_read(UC_X86_REG_EDX)
            w, h, _, _ = self.images[source]
            self._create(w, h, self._pixels(source), target)
            self._return()
        else:
            raise ValueError("Unsupported bitmap method.")

    def _runtime(self, cpu, address, size, user):
        eax, edx, ecx = (cpu.reg_read(reg) for reg in
                         (UC_X86_REG_EAX, UC_X86_REG_EDX, UC_X86_REG_ECX))
        if address == 0x402a40:
            self._return(self._allocate(eax))
        elif address in (0x402a60, 0x412184):
            self._return()
        elif address == 0x408344:
            cpu.mem_write(edx, bytes(cpu.mem_read(eax, ecx)))
            self._return()
        elif address == 0x5a2d4c:
            self._return(self._create(0, 0))
        elif address == 0x5a480c:
            w, h, _, _ = self.images[edx]
            self._create(w, h, self._pixels(edx), eax)
            self._return()
        elif address in (0x5a3780, 0x5a35c0):
            w, h, _, _ = self.images[eax]
            self._create(w if address == 0x5a3780 else edx,
                         edx if address == 0x5a3780 else h, address=eax)
            self._return()
        elif address == 0x5a89ac:
            w, h, stride, data = self.images[eax]
            stack = cpu.reg_read(UC_X86_REG_ESP)
            colorref = int(struct.unpack("<d", cpu.mem_read(stack+4, 8))[0])
            color = struct.pack("<I", colorref)[:3][::-1]
            for y in range(h):
                cpu.mem_write(data+y*stride, color*w)
            self._return(arguments=8)
        else:
            raise ValueError("Unsupported runtime method: " + hex(address))

    def run(self, image, angle, fill=(255, 255, 255)):
        if not -45 <= angle <= 45:
            raise ValueError("This oracle covers -45 through 45 degrees.")
        cpu = self.cpu
        self.heap, self.images = 0x3000000, {}
        self._create(*image.size, image.convert("RGB").tobytes(), self.bitmap)
        stack = 0x2010000
        cpu.mem_write(stack-0x400, bytes(0x500))
        # callback, callback object, packed bitmap channels, binary64 angle.
        packed_color = fill[0] | fill[1] << 8 | fill[2] << 16
        cpu.mem_write(stack, struct.pack("<IIIId", 0x2001100, 0, 0, packed_color, angle))
        cpu.reg_write(UC_X86_REG_ESP, stack)
        cpu.reg_write(UC_X86_REG_EAX, self.bitmap)
        cpu.reg_write(UC_X86_REG_EDX, 1)
        cpu.reg_write(UC_X86_REG_ECX, 0)
        cpu.emu_start(0x2001000, 0x2001100, timeout=60_000_000)
        if cpu.reg_read(UC_X86_REG_EIP) != 0x2001100:
            raise RuntimeError("Original rotation did not finish within 60 seconds.")
        w, h, _, _ = self.images[self.bitmap]
        return Image.frombytes("RGB", (w, h), self._pixels(self.bitmap))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--random-cases", type=int, default=100)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from officertools.engine.scan_shear import rotate_crop_scan
    oracle = OriginalFastRotation(args.binary)
    rng = random.Random(20261205)
    cases = []
    for trial in range(max(1, args.random_cases)):
        size = rng.randrange(1, 41), rng.randrange(1, 51)
        angle = rng.choice((5.3, -7.6, .5, -12.4, 45., -30., .0102, -.0102))
        fill = rng.choice(((255, 255, 255), (245, 245, 245), (35, 110, 200)))
        image = Image.frombytes("RGB", size, rng.randbytes(size[0]*size[1]*3))
        original = oracle.run(image, angle, fill)
        actual = rotate_crop_scan(image, angle, fill=fill)
        record = {"input": [*size, angle], "fill": fill, "size": original.size,
                  "original_sha256": hashlib.sha256(original.tobytes()).hexdigest(),
                  "match": actual.size == original.size and actual.tobytes() == original.tobytes()}
        cases.append(record)
        print(json.dumps(record), flush=True)
    report = {"source_sha256": SOURCE_SHA256, "entry": "0x5472a8",
              "fpu_control": "0x1332", "scope": __doc__.strip(),
              "total": len(cases), "mismatches": sum(not case["match"] for case in cases),
              "cases": cases}
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return bool(report["mismatches"])


if __name__ == "__main__":
    sys.exit(main())
