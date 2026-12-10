"""Execute the acquired gray nearest rotation's numeric and pixel-copy core.

The 0x558419..0x55870c instructions and native 0x5a89ac byte fill are original.
Bitmap APIs and the surrounding three-pixel border/crop are supplied by the
harness, not run on Windows. The byte sampler also covers palette indices.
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
from unicorn.x86_const import UC_X86_REG_EAX, UC_X86_REG_EBP, UC_X86_REG_ESP, UC_X86_REG_EIP
from verify_original_fast_rotation import OriginalFastRotation, SOURCE_SHA256

class OriginalGrayRotation(OriginalFastRotation):
    def __init__(self, binary):
        super().__init__(binary)
        self.cpu.mem_write(self.vtable+4, struct.pack("<I", 0x2002070))
        self.cpu.mem_write(0x2002070, b"\xc3")
        self.cpu.hook_add(UC_HOOK_CODE, self._bitmap, begin=0x2002070, end=0x2002070)
        self.cpu.mem_write(0x2001000, b"\xdb\xe3\xd9\x2d"+struct.pack("<I", 0x2001200)
                           + b"\xe9"+struct.pack("<i", 0x558419-(0x2001000+13)))
    def _create(self, width, height, pixels=None, address=None):
        address = address or self._allocate(0x100)
        stride = (width+3)&~3
        data = self._allocate(max(1, stride*height))
        self.images[address] = (width, height, stride, data)
        self.cpu.mem_write(address, struct.pack("<I", self.vtable))
        # These fields are read by the actual native fill implementation.
        self.cpu.mem_write(address+0x1c, struct.pack("<I", data))
        self.cpu.mem_write(address+0x34, struct.pack("<2I", width, height))
        self.cpu.mem_write(address+0x44, struct.pack("<I", stride))
        self.cpu.mem_write(address+0x48, bytes((3, 0, 0, 0)))
        self.cpu.mem_write(data, bytes(stride*height))
        if pixels is not None:
            for y in range(height):
                self.cpu.mem_write(data+y*stride, pixels[y*width:(y+1)*width])
        return address
    def _pixels(self, address):
        w, h, stride, data = self.images[address]
        return b"".join(bytes(self.cpu.mem_read(data+y*stride, w)) for y in range(h))
    def _bitmap(self, cpu, address, size, user):
        if address == 0x2002040:
            self._return(3)
        elif address == 0x2002070:
            self._return(8)
        else:
            super()._bitmap(cpu, address, size, user)
    def _runtime(self, cpu, address, size, user):
        if address == 0x5a89ac:
            # Do not replace fill: run its type dispatch and byte memset.
            return
        else:
            super()._runtime(cpu, address, size, user)
    def run(self, image, angle, fill=255):
        cpu = self.cpu
        self.heap, self.images = 0x3000000, {}
        w, h = image.size
        padded = Image.new("L", (w+6, h+6), fill & 255)
        padded.paste(image, (3, 3))
        self._create(*padded.size, padded.tobytes(), self.bitmap)
        frame = 0x2010000
        cpu.mem_write(frame-0x400, bytes(0x500))
        for offset, value in ((-4, self.bitmap), (-8, fill), (-0x4c, w+6), (-0x50, h+6), (-0x7c, 1)):
            cpu.mem_write(frame+offset, struct.pack("<I", value))
        cpu.mem_write(frame+0x10, struct.pack("<d", angle))
        cpu.reg_write(UC_X86_REG_EBP, frame)
        cpu.reg_write(UC_X86_REG_ESP, frame-0x100)
        cpu.emu_start(0x2001000, 0x55870c, timeout=60_000_000)
        if cpu.reg_read(UC_X86_REG_EIP) != 0x55870c:
            raise RuntimeError("Generic rotation did not finish.")
        target = struct.unpack("<I", cpu.mem_read(frame-0x58, 4))[0]
        width, height, _, _ = self.images[target]
        result = Image.frombytes("L", (width, height), self._pixels(target))
        return result.crop((3, 3, width-3, height-3))

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--random-cases", type=int, default=100)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from officertools.engine.scan_rotation import rotate_scan
    from officertools.engine.scan_shear import rotate_crop_scan
    oracle = OriginalGrayRotation(args.binary)
    rng = random.Random(20261212)
    source = Image.frombytes("L", (17, 23), rng.randbytes(17*23))
    angles = (5.3, -7.6, .5, -12.4, 45., -30., 89.9)
    cases = [(source, angle, 255) for angle in angles]
    for _ in range(max(0, args.random_cases)):
        w, h = rng.randrange(3, 51), rng.randrange(3, 61)
        image = Image.frombytes("L", (w, h), rng.randbytes(w*h))
        cases.append((image, rng.choice((*angles, -45., .0102, -.0102)), rng.choice((0, 127, 245, 255))))
    records = []
    for source, angle, fill in cases:
        original = oracle.run(source, angle, fill)
        color = (fill, fill, fill)
        outputs = {"nearest": rotate_scan(source, angle, Image.Resampling.NEAREST, fill=color),
                   "fast": rotate_scan(source, angle, "fast", fill=color),
                   "bilinear": rotate_scan(source, angle, Image.Resampling.BILINEAR, fill=color),
                   "bicubic": rotate_scan(source, angle, Image.Resampling.BICUBIC, fill=color),
                   "crop": rotate_crop_scan(source, angle, fill=color)}
        paths = {name: actual.size == original.size and actual.tobytes() == original.tobytes()
                 for name, actual in outputs.items()}
        record = {"input": [*source.size, angle], "fill": fill,
                  "original_size": original.size,
                  "original_sha256": hashlib.sha256(original.tobytes()).hexdigest(),
                  "paths": paths, "match": all(paths.values())}
        records.append(record)
        print(json.dumps(record), flush=True)
    report = {"source_sha256": SOURCE_SHA256, "entry": "0x558419", "stop": "0x55870c",
              "scope": __doc__.strip(), "total": len(records),
              "mismatches": sum(not item["match"] for item in records), "cases": records}
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return bool(report["mismatches"])


if __name__ == "__main__":
    sys.exit(main())
