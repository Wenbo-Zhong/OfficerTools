"""Execute shipped Clear/AddRect/CreateRegion numeric instructions.

Run with python -m tools.verify_original_regions <original file> --output <JSON>.
Object allocation, ReallocMem storage, ExtCreateRegion's return and object
free are declared substitutions. Windows/GDI region acceptance is not tested.
"""
import argparse
import hashlib
import json
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import (
    UC_X86_REG_EAX, UC_X86_REG_EDX, UC_X86_REG_ECX, UC_X86_REG_ESP, UC_X86_REG_EIP,
)

from tools.verify_original_picshow import OriginalEffects, REGION_STYLES, signed


class OriginalRegions(OriginalEffects):
    OBJECT, BUFFER, STACK, STOP = 0x200a000, 0x2060000, 0x20f0000, 0x2001000
    BUFFER_BYTES = 262144
    EMPTY_BOUNDS = (2147483647, 2147483647, -2147483647, -2147483647)

    def __init__(self, executable):
        super().__init__(executable)
        address = self.profile["region_realloc"]
        self.cpu.hook_add(UC_HOOK_CODE, self._realloc, begin=address, end=address)
        self.allocations, self.submitted = [], []

    def _region_construct(self, cpu, address, size, user):
        if cpu.reg_read(UC_X86_REG_EDX) & 255 != 1:
            raise ValueError("Unexpected original constructor mode.")
        cpu.mem_write(self.OBJECT, b"\0"*36)
        cpu.mem_write(self.OBJECT+16, struct.pack("<4i", *self.EMPTY_BOUNDS))
        self._return(self.OBJECT)

    def _region_add(self, cpu, address, size, user):
        if cpu.reg_read(UC_X86_REG_EAX) != self.OBJECT:
            raise ValueError("Unexpected original region object.")
        bottom, right = struct.unpack("<II", cpu.mem_read(cpu.reg_read(UC_X86_REG_ESP)+4, 8))
        self.rectangles.append([signed(cpu.reg_read(UC_X86_REG_EDX)),
                                signed(cpu.reg_read(UC_X86_REG_ECX)), signed(right), signed(bottom)])
        # Let actual AddRect perform buffer writes, growth and bound updates.

    def _region_create(self, cpu, address, size, user):
        if cpu.reg_read(UC_X86_REG_EAX) != self.OBJECT:
            raise ValueError("Unexpected original region object.")
        # Let actual CreateRegion build RGNDATA and call ExtCreateRegion.

    def _realloc(self, cpu, address, size, user):
        pointer, size = cpu.reg_read(UC_X86_REG_EAX), cpu.reg_read(UC_X86_REG_EDX)
        if pointer != self.OBJECT+4 or not 0 <= size <= self.BUFFER_BYTES:
            raise ValueError("Unexpected original allocation input.")
        self.allocations.append(size)
        cpu.mem_write(pointer, struct.pack("<I", self.BUFFER if size else 0))
        self._return(0)

    def _import(self, cpu, address, size, user):
        if self.imports[address] != "ExtCreateRegion":
            return super()._import(cpu, address, size, user)
        transform, byte_count, data = struct.unpack("<3I", cpu.mem_read(cpu.reg_read(UC_X86_REG_ESP)+4, 12))
        header = struct.unpack("<4I4i", cpu.mem_read(data, 32))
        count = header[2]
        if (transform != 0 or data != self.BUFFER or byte_count != 36+16*count
                or header[:2] != (32, 1) or header[3] != 16
                or not 1 <= count <= (self.BUFFER_BYTES-36)//16):
            raise ValueError("Unexpected original RGNDATA header.")
        rectangles = [list(struct.unpack("<4i", cpu.mem_read(data+32+16*i, 16))) for i in range(count)]
        bounds = (min(row[0] for row in rectangles), min(row[1] for row in rectangles),
                  max(row[2] for row in rectangles), max(row[3] for row in rectangles))
        if rectangles != self.rectangles or header[4:] != bounds:
            raise ValueError("Original stored rectangles or bounds differ from collected arguments.")
        self.submitted.append(dict(bytes=byte_count, header=header, rectangles=rectangles))
        self._return(0x200b000, 3)

    def _call(self, address, eax, edx=0, ecx=0, arguments=()):
        cpu = self.cpu
        cpu.mem_write(self.STACK, struct.pack("<" + "I"*(1+len(arguments)),
                                             self.STOP, *(value & 0xffffffff for value in arguments)))
        for register, value in ((UC_X86_REG_ESP, self.STACK), (UC_X86_REG_EAX, eax),
                                (UC_X86_REG_EDX, edx), (UC_X86_REG_ECX, ecx)):
            cpu.reg_write(register, value & 0xffffffff)
        cpu.emu_start(address, self.STOP, count=1000)
        if cpu.reg_read(UC_X86_REG_EIP) != self.STOP:
            raise RuntimeError("Original region method did not complete.")
        return cpu.reg_read(UC_X86_REG_EAX)

    def clear_region(self):
        self._call(self.profile["region_clear"], self.OBJECT)
        fields = struct.unpack("<3I4i", self.cpu.mem_read(self.OBJECT+4, 28))
        if fields != (0, 0, 0) + self.EMPTY_BOUNDS:
            raise ValueError("Original Clear did not restore empty state.")

    def add_region(self, rectangle):
        left, top, right, bottom = rectangle
        self._call(self.profile["region_methods"][1], self.OBJECT, left, top, (bottom, right))

    def create_region(self):
        return self._call(self.profile["region_methods"][2], self.OBJECT)


def region_report(executable, output, styles=range(137, 143)):
    oracle = OriginalRegions(executable)
    samples = []
    for style in styles:
        for size in ((1, 1), (2, 2), (31, 19), (19, 31), (32, 20), (65, 49), (64, 48)):
            for percent in (0, 1, 10, 25, 33, 50, 75, 90, 99, 100):
                oracle.submitted = []
                row = oracle.invoke(style, *size, percent)
                if len(oracle.submitted) != int(bool(row["rectangles"])):
                    raise ValueError("Original region submission count differs.")
                samples.append(dict(style=style, size=size, percent=percent,
                                    submitted=oracle.submitted, rectangles=row["rectangles"]))
    growth = []
    for count in (0, 1, 499, 500, 501, 1000, 1001):
        oracle.clear_region()
        oracle.rectangles, oracle.submitted, oracle.allocations = [], [], []
        for i in range(count):
            oracle.add_region((i-30, 3-i, i-30 if i % 3 == 0 else i+2, i+4))
        result = oracle.create_region()
        capacity = 500*((count+499)//500)
        stored = struct.unpack("<2I", oracle.cpu.mem_read(oracle.OBJECT+8, 8))
        if (result != (0x200b000 if count else 0) or stored != (capacity, count)
                or oracle.allocations != [36+16*size for size in range(500, capacity+1, 500)]):
            raise ValueError("Original buffer capacity, allocation or empty result differs.")
        growth.append(dict(count=count, capacity=capacity, allocations=list(oracle.allocations), result=result))
    oracle.clear_region()
    report = dict(file=oracle.profile["name"], sha256=oracle.source_sha256,
                  clear=hex(oracle.profile["region_clear"]), realloc=hex(oracle.profile["region_realloc"]),
                  region_methods=list(map(hex, oracle.profile["region_methods"])), count=len(samples),
                  submitted_groups=sum(bool(row["submitted"]) for row in samples),
                  record_sha256=hashlib.sha256(json.dumps(samples, sort_keys=True).encode()).hexdigest(),
                  growth=growth, boundary=__doc__.strip())
    Path(output).write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--styles", nargs="+", type=int, choices=REGION_STYLES,
                        default=range(137, 143))
    args = parser.parse_args()
    region_report(args.executable, args.output, args.styles)
