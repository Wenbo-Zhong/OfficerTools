"""Emulate the visual score loop with contiguous BGR buffers as one row."""
import hashlib, io, pathlib, struct, sys

import numpy as np
import pefile
import unicorn as u
from unicorn.x86_const import UC_X86_REG_ESP, UC_X86_REG_ESI, UC_X86_REG_FPCW
from PIL import Image, ImageOps, ImageEnhance, __version__

raw = pathlib.Path(sys.argv[1]).read_bytes()
digest = hashlib.sha256(raw).hexdigest()
assert digest == "e7be64da9a53de3e0813f24d494563c9c9a01c5c94502c0335f5c3ccb4c6ebd6"
print(digest, "Unicorn", u.__version__, "Pillow", __version__)
cpu = u.Uc(u.UC_ARCH_X86, u.UC_MODE_32)
cpu.mem_map(0x400000, 0x500000)
cpu.mem_write(0x400000, pefile.PE(data=raw).get_memory_mapped_image())
sp = 0x810000
cpu.reg_write(UC_X86_REG_ESP, sp)
cpu.reg_write(UC_X86_REG_FPCW, 0x37f)
cpu.emu_start(0x5d7258, 0x5d7276)
assert struct.unpack("<3I", cpu.mem_read(0x65d304, 12)) == (21, 71, 8)


def test(name, left, right):
    n = left.width * left.height
    assert left.size == right.size and n * 3 <= 65536
    cpu.mem_write(sp, bytes(128))
    cpu.mem_write(sp + 0x1c, struct.pack("<4I", n, 1, 0x820000, 0x830000))
    cpu.mem_write(sp + 0x3c, struct.pack("<I", 1))
    cpu.mem_write(0x820000, left.tobytes("raw", "BGR"))
    cpu.mem_write(0x830000, right.tobytes("raw", "BGR"))
    cpu.reg_write(UC_X86_REG_ESI, 0x65d304)
    cpu.emu_start(0x58953e, 0x58962c)
    score, = struct.unpack("<d", cpu.mem_read(sp + 0x10, 8))

    def gray(image):
        return np.asarray(image, dtype=int) @ [21, 71, 8] // 100

    expected = 1 - np.abs(gray(left) - gray(right)).mean() / 255
    print(name, "native=%.12f model=%.12f delta=%.3g" %
          (score, expected, abs(score - expected)))
    assert abs(score - expected) < 1e-11


a = Image.fromarray(np.tile(np.arange(128, dtype="uint8") * 2, (128, 1))).convert("RGB")
buf = io.BytesIO()
a.save(buf, "JPEG", quality=30)
test("JPEG30", a, Image.open(buf))
test("color", a, Image.fromarray(np.clip(np.array(a, dtype=int) + [20,-5,0], 0, 255).astype("uint8")))
test("bright", a, ImageEnhance.Brightness(a).enhance(1.4))
test("crop", a, a.crop((16, 0, 128, 128)).resize(a.size))
test("mirror", a, ImageOps.mirror(a))
for i, j in [(100,110), (110,120), (100,120), (0,255), (255,255)]:
    test(f"{i}-{j}", Image.new("RGB", (1,1), (i,)*3), Image.new("RGB", (1,1), (j,)*3))
