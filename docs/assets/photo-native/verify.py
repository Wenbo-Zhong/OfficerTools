"""Verify the original 24-bit resizer and score rounding in an x86 emulator.

Run with the local duplicatephotofinder.exe path. No original binaries needed
in the repository. Emulate only the pixel operations, not a decoder or GUI.
"""
import hashlib
from pathlib import Path
import struct
import sys

import pefile
import unicorn
from unicorn.x86_const import (
    UC_X86_REG_EAX, UC_X86_REG_EBP, UC_X86_REG_EBX, UC_X86_REG_ECX, UC_X86_REG_EDI, UC_X86_REG_EDX,
    UC_X86_REG_EIP, UC_X86_REG_ESP, UC_X86_REG_FPCW,
)

raw = Path(sys.argv[1]).read_bytes()
sha = hashlib.sha256(raw).hexdigest()
assert sha == 'e7be64da9a53de3e0813f24d494563c9c9a01c5c94502c0335f5c3ccb4c6ebd6'
print(sha, 'Unicorn', unicorn.__version__)
cpu = unicorn.Uc(unicorn.UC_ARCH_X86, unicorn.UC_MODE_32)
cpu.mem_map(0x400000, 0x800000)
cpu.mem_write(0x400000, pefile.PE(data=raw).get_memory_mapped_image())
cpu.reg_write(UC_X86_REG_FPCW, 0x37f)
sp, done = 0x810000, 0x820000


def run(start, end):
    cpu.emu_start(start, end, count=2000000)
    assert cpu.reg_read(UC_X86_REG_EIP) == end


def bitmap(addr, width, height, base):
    # TIeBitmap with its original scanline accessor and bottom-up memory.
    for offset, value in [(0, 0x830000), (0x1c, base), (0x38, width),
                          (0x3c, height), (0x48, width * 3)]:
        cpu.mem_write(addr + offset, struct.pack('<I', value))


# Supply the width, height and RGB format properties plus an index buffer.
cpu.mem_write(0x830000, struct.pack('<5I', 0x5e3234, 0, 0x831000, 0x831010, 0x831020))
cpu.mem_write(0x831000, bytes.fromhex('8b403cc3'))
cpu.mem_write(0x831010, bytes.fromhex('8b4038c3'))
cpu.mem_write(0x831020, bytes.fromhex('b805000000c3'))
cpu.mem_write(0x402a48, bytes.fromhex('b800008400c3'))
cpu.mem_write(0x402a68, b'\xc3')

# The caller supplies both positive dimensions, not the -1 or 0 sentinels.
cpu.reg_write(UC_X86_REG_EBX, 200)
cpu.reg_write(UC_X86_REG_EDI, 200)
run(0x57a707, 0x57a799)
assert cpu.reg_read(UC_X86_REG_EBX) == cpu.reg_read(UC_X86_REG_EDI) == 200


def resize(width, height):
    source = bytes(range(251)) * ((width * height * 3 + 250) // 251)
    rows = [source[j*width*3:(j+1)*width*3] for j in range(height)]
    cpu.mem_write(0x900000, b''.join(reversed(rows)))
    bitmap(0x832000, width, height, 0x900000)
    bitmap(0x833000, 200, 200, 0x850000)
    cpu.mem_write(0x850000, bytes(120000))
    cpu.mem_write(sp, struct.pack('<3I', done, 0, 0))
    cpu.reg_write(UC_X86_REG_ESP, sp)
    cpu.reg_write(UC_X86_REG_EAX, 0x832000)
    cpu.reg_write(UC_X86_REG_EDX, 0x833000)
    cpu.reg_write(UC_X86_REG_ECX, 0)
    run(0x58255c, done)
    result = bytes(cpu.mem_read(0x850000, 120000))
    result = b''.join(result[i:i+600] for i in range(119400, -1, -600))
    print(width, height, hashlib.sha256(result).hexdigest())
    return result


for dims in [(201, 1), (1, 201), (257, 125), (400, 300), (315, 510), (240, 320), (795, 635)]:
    resize(*dims)

for score in [.94949, .9495, .94951, .95, .9505, .9995, .0005, .0015, .0025]:
    frame = sp + 0x100
    cpu.mem_write(frame - 0x28, struct.pack('<d', score))
    cpu.reg_write(UC_X86_REG_ESP, sp)
    cpu.reg_write(UC_X86_REG_EBP, frame)
    run(0x6128c6, 0x6128dd)
    print('score', score, struct.unpack('<d', cpu.mem_read(frame - 0x28, 8))[0])
