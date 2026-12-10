"""Execute original packed one-bit rotation with bitmap storage hooks.

The 0x5489d0 instructions perform angle quantization, coordinate truncation,
quarter turns and pixel copying. Bitmap storage, allocation, alpha property and
clearing are supplied here; this is not Windows or original PDF-export evidence.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import random
import struct
import sys

from PIL import Image
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import (
    UC_X86_REG_EAX, UC_X86_REG_ECX, UC_X86_REG_EDX, UC_X86_REG_EIP, UC_X86_REG_ESP,
)

from verify_original_fast_rotation import OriginalFastRotation, SOURCE_SHA256


class OriginalBilevelRotation(OriginalFastRotation):
    def __init__(self, binary):
        super().__init__(binary)
        self.cpu.mem_write(0x2001000, b"\xdb\xe3\xd9\x2d"+struct.pack("<I", 0x2001200)
                           +b"\xe9"+struct.pack("<i", 0x5489d0-(0x2001000+13)))
        self.cpu.hook_add(UC_HOOK_CODE, self._runtime, begin=0x5a91bc, end=0x5a91bc)

    def _create(self, width, height, pixels=None, address=None):
        address = address or self._allocate(0x100)
        stride = ((width+31)//32)*4
        data = self._allocate(max(1, stride*height))
        self.images[address] = (width, height, stride, data)
        self.cpu.mem_write(address, struct.pack("<I", self.vtable))
        if stride*height:
            self.cpu.mem_write(data, bytes(stride*height))
        if pixels is not None:
            active = (width+7)//8
            for y in range(height):
                self.cpu.mem_write(data+y*stride, pixels[y*active:(y+1)*active])
        return address

    def _pixels(self, address):
        width, height, stride, data = self.images[address]
        active = (width+7)//8
        return b"".join(bytes(self.cpu.mem_read(data+y*stride, active)) for y in range(height))

    def _bitmap(self, cpu, address, size, user):
        if address == 0x2002040:
            self._return(1)
        else:
            super()._bitmap(cpu, address, size, user)

    def _runtime(self, cpu, address, size, user):
        if address == 0x5a91bc:
            self._return()
        elif address == 0x5a89ac:
            target = cpu.reg_read(UC_X86_REG_EAX)
            stack = cpu.reg_read(UC_X86_REG_ESP)
            value = int(struct.unpack("<d", cpu.mem_read(stack+4, 8))[0])
            width, height, stride, data = self.images[target]
            if stride*height:
                cpu.mem_write(data, bytes([255 if value else 0])*stride*height)
            self._return(arguments=8)
        else:
            super()._runtime(cpu, address, size, user)

    def run(self, image, angle, fill=1):
        if image.mode != "1" or not math.isfinite(angle) or not -90 <= angle <= 90:
            raise ValueError("Provide a one-bit bitmap and an angle within -90..90 degrees.")
        cpu = self.cpu
        self.heap, self.images = 0x3000000, {}
        self._create(*image.size, image.tobytes(), self.bitmap)
        stack = 0x2010000
        cpu.mem_write(stack-0x400, bytes(0x500))
        cpu.mem_write(0x2001300, bytes(0x30))
        cpu.mem_write(stack, struct.pack("<Id", 0x2001100, angle))
        cpu.reg_write(UC_X86_REG_ESP, stack)
        cpu.reg_write(UC_X86_REG_EAX, self.bitmap)
        cpu.reg_write(UC_X86_REG_EDX, int(bool(fill)))
        cpu.reg_write(UC_X86_REG_ECX, 0x2001300)
        cpu.emu_start(0x2001000, 0x2001100, timeout=60_000_000)
        if cpu.reg_read(UC_X86_REG_EIP) != 0x2001100:
            raise RuntimeError("Original one-bit rotation did not finish.")
        width, height, _, _ = self.images[self.bitmap]
        return Image.frombytes("1", (width, height), self._pixels(self.bitmap))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--random-cases", type=int, default=100)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from officertools.engine.scan_rotation import rotate_scan
    from officertools.engine.scan_shear import rotate_crop_scan
    oracle = OriginalBilevelRotation(args.binary)
    angles = (5.3, -7.6, .5, -12.4, 45., -30., 89.9, -90., 90.)
    cases = [dict(size=(17, 23), seed=20261210, angle=angle, fill=white)
             for white in (False, True) for angle in angles]
    rng = random.Random(20261215)
    cases.extend(dict(size=(rng.randrange(3, 51), rng.randrange(3, 61)),
                      seed=rng.randrange(2**32), angle=rng.choice((*angles, -.0102, .0102)),
                      fill=rng.choice((False, True))) for _ in range(max(0, args.random_cases)))
    records = []
    for case in cases:
        width, height = case["size"]
        data = random.Random(case["seed"]).randbytes(((width+7)//8)*height)
        image = Image.frombytes("1", (width, height), data)
        original = oracle.run(image, case["angle"], case["fill"])
        color = (255, 255, 255) if case["fill"] else (0, 0, 0)
        checks = {}
        for name, selector in (("fast", "fast"), ("nearest", Image.Resampling.NEAREST),
                               ("bilinear", Image.Resampling.BILINEAR), ("bicubic", Image.Resampling.BICUBIC),
                               ("crop", None)):
            try:
                actual = (rotate_crop_scan(image, case["angle"], fill=color) if selector is None else
                          rotate_scan(image, case["angle"], selector, fill=color))
                checks[name] = original.size == actual.size and original.tobytes() == actual.tobytes()
            except ValueError as error:
                checks[name] = str(error)
        record = dict(case, input_sha256=hashlib.sha256(image.tobytes()).hexdigest(),
                      original_size=original.size,
                      original_sha256=hashlib.sha256(original.tobytes()).hexdigest(),
                      paths=checks, match=all(value is True for value in checks.values()))
        records.append(record)
        print(json.dumps(record), flush=True)
    report = dict(source_sha256=SOURCE_SHA256, entry="0x5489d0", fpu_control="0x1332",
                  scope=__doc__.strip(), total=len(records), cases=records,
                  mismatches=sum(not record["match"] for record in records))
    args.output.write_text(json.dumps(report, indent=2))
    print(json.dumps(dict(total=report["total"], mismatches=report["mismatches"])), flush=True)
    return bool(report["mismatches"])


if __name__ == "__main__":
    sys.exit(main())
