"""Run original 0x547fec fast alpha instructions with bitmap storage hooks.

The original alpha path always uses zero outside the image. Numerical
instructions, quarter turns and three shears are original bytes; bitmap
storage is supplied by the harness. This is not Windows or PDF-export evidence.
"""
import struct

from PIL import Image
from unicorn.x86_const import (
    UC_X86_REG_EAX, UC_X86_REG_ECX, UC_X86_REG_EDX,
    UC_X86_REG_EIP, UC_X86_REG_ESP,
)

from verify_original_gray_rotation import OriginalGrayRotation


class OriginalAlphaFastRotation(OriginalGrayRotation):
    def __init__(self, binary):
        super().__init__(binary)
        self.cpu.mem_write(0x2001000, b"\xdb\xe3\xd9\x2d"+struct.pack("<I", 0x2001200)
                           +b"\xe9"+struct.pack("<i", 0x547fec-(0x2001000+13)))

    def run(self, image, angle):
        if image.mode != "L" or not -90 <= angle <= 90:
            raise ValueError("Provide an 8-bit alpha plane and angle within -90..90 degrees.")
        cpu = self.cpu
        self.heap, self.images = 0x3000000, {}
        self._create(*image.size, image.tobytes(), self.bitmap)
        stack = 0x2010000
        cpu.mem_write(stack-0x400, bytes(0x500))
        cpu.mem_write(stack, struct.pack("<IIIId", 0x2001100, 0, 0, 0, angle))
        cpu.reg_write(UC_X86_REG_ESP, stack)
        cpu.reg_write(UC_X86_REG_EAX, self.bitmap)
        cpu.reg_write(UC_X86_REG_EDX, 1)
        cpu.reg_write(UC_X86_REG_ECX, 0)
        cpu.emu_start(0x2001000, 0x2001100, timeout=60_000_000)
        if cpu.reg_read(UC_X86_REG_EIP) != 0x2001100:
            raise RuntimeError("Original fast alpha rotation did not finish.")
        width, height, _, _ = self.images[self.bitmap]
        return Image.frombytes("L", (width, height), self._pixels(self.bitmap))
