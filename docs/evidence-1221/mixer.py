"""Run only the identified x86 mixer on synthetic PCM. No device access."""
import sys, hashlib, pathlib, struct, random
import pefile, unicorn as u
from unicorn.x86_const import *

b = pathlib.Path(sys.argv[1]).read_bytes()
assert hashlib.sha256(b).hexdigest() == '575c2aec43e66f4e9c13570b9e6995459ec1eedafb1d6c2151ce2bdc2ac94694'
pe = pefile.PE(data=b)
m = u.Uc(u.UC_ARCH_X86,u.UC_MODE_32)
m.mem_map(0x400000,0x200000)
m.mem_write(0x400000,pe.get_memory_mapped_image())
m.mem_map(0x800000,0x20000)
m.mem_write(0x42adf6,bytes.fromhex('b800208000c3'))  # allocator returns fixed buffer
m.reg_write(UC_X86_REG_MXCSR,0x1f80)
m.reg_write(UC_X86_REG_FPCW,0x27f)
m.reg_write(UC_X86_REG_ESP,0x810000)
m.reg_write(UC_X86_REG_ECX,0x800000)
m.reg_write(UC_X86_REG_EDX,0x801000)
m.mem_write(0x810000,struct.pack('<II',0x818000,0x803000))
r=random.Random(20261222)
xs=[-32768,-30000,-1,0,1,10000,30000,32767]
pairs=[(x,y) for x in xs for y in xs]+[(r.randrange(-32768,32768),r.randrange(-32768,32768)) for _ in range(1984)]
for j,col in enumerate(zip(*pairs)):
    m.mem_write(0x800000+j*4096,struct.pack('<2048h',*col))
def run(pc,end):
    try:
        m.emu_start(pc,end,count=200000)
    finally:
        assert m.reg_read(UC_X86_REG_EIP)==end,hex(m.reg_read(UC_X86_REG_EIP))
run(0x4058b0,0x405930)
d=struct.unpack('<d',m.reg_read(UC_X86_REG_XMM2).to_bytes(16,'little')[:8])[0]
print('Unicorn',u.__version__,'D',d)
run(0x405930,0x818000)
out=struct.unpack('<2048h',m.mem_read(0x802000,4096))
expected=[max(-32768,min(32767,int(x+y+(1 if x<0 and y<0 else -1)*x*y/32767))) for x,y in pairs]
print('mismatches',sum(a!=b for a,b in zip(expected,out)))
for i in range(0,64,8):print(xs[i//8],out[i:i+8])
