"""Run the five seed-preserving TPicShow routines with declared bitmap handles.

Only TBitmap.Handle / ScanLine and Win32 region interfaces are substituted.
Styles 169..172 execute the original BGRX writes; style 128 records AddRect
and uses independent SRCCOPY clipping. This is not a Windows/GDI runtime.
"""
import argparse
import hashlib
import json
import struct
import zlib
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_EAX, UC_X86_REG_ESP, UC_X86_REG_EIP

from tools import verify_original_picshow as original

STYLES = (128, 169, 170, 171, 172)
NAMES = ("Random squares appear", "Dissolve", "Random Bars Horizontal",
         "Random Bars Vertical", "Channel Mix")
KEYS = ("random-squares", "dissolve", "random-bars-horizontal",
        "random-bars-vertical", "channel-mix")
RANDOM_PROFILES = {
    original.SOURCE_SHA256: (0x4035cc, 0x6ed008, (0x672c8c, 0x675aa4, 0x675b2c, 0x675bc4, 0x675c70)),
    "c9bf5df46313a7047fec69bf06a687cb1001150c0fbd8c639f65faa962b106ed":
        (0x4031d0, 0x5d1008, (0x48209c, 0x484eb4, 0x484f3c, 0x484fd4, 0x485080)),
    "6f897e6c8001584bdd1354ebb45f1ba25ad46973e7a909b2b93f5f7b8bf10394":
        (0x403230, 0x5ca008, (0x47b114, 0x47df2c, 0x47dfb4, 0x47e04c, 0x47e0f8)),
}


class OriginalRandom(original.OriginalEffects):
    def __init__(self, path):
        digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
        random_method, seed_address, functions = RANDOM_PROFILES[digest]
        original.ORIGINAL_NAMES.update(zip(STYLES, NAMES))
        original.EFFECTS.update({number: (key, function)
                                 for number, key, function in zip(STYLES, KEYS, RANDOM_PROFILES[
                                     original.SOURCE_SHA256][2])})
        original.PROFILES[digest]["functions"].update(zip(STYLES, functions))
        if 128 not in original.REGION_STYLES:
            original.REGION_STYLES += (128,)
        super().__init__(path)
        self.random_method, self.seed_address, self.handle = random_method, seed_address, 0
        self.cpu.mem_write(0x2003000, struct.pack("<I", 0x200c000))
        self.cpu.mem_write(0x200c064, struct.pack("<I", 0x200d000))
        self.cpu.hook_add(UC_HOOK_CODE, self._handle, begin=0x200d000, end=0x200d000)

    def _handle(self, cpu, address, size, user):
        if cpu.reg_read(UC_X86_REG_EAX) != 0x2003000:
            raise ValueError("Unexpected bitmap Handle getter receiver.")
        self._return(self.handle)

    def random(self, seed, limit):
        self.cpu.mem_write(self.seed_address, struct.pack("<I", seed))
        self.cpu.mem_write(0x20f0000, struct.pack("<I", 0x2001000))
        self.cpu.reg_write(UC_X86_REG_EAX, limit)
        self.cpu.reg_write(UC_X86_REG_ESP, 0x20f0000)
        self.cpu.emu_start(self.random_method, 0x2001000, count=100)
        if self.cpu.reg_read(UC_X86_REG_EIP) != 0x2001000:
            raise ValueError("Original Random did not return within the instruction bound.")
        return (self.cpu.reg_read(UC_X86_REG_EAX),
                struct.unpack("<I", self.cpu.mem_read(self.seed_address, 4))[0])

    def pixels(self, style, width, height, percent, before, after, handle):
        self.handle = handle
        saved = 0x12345678
        self.cpu.mem_write(self.seed_address, struct.pack("<I", saved))
        self.cpu.mem_write(0x2020000, before.tobytes("raw", "BGRX", 0, -1))
        self.cpu.mem_write(0x2040000, after.tobytes("raw", "BGRX", 0, -1))
        row = self.invoke(style, width, height, percent, before, after)
        restored = struct.unpack("<I", self.cpu.mem_read(self.seed_address, 4))[0]
        if restored != saved:
            raise ValueError(f"Style {style} changed RandSeed: {saved} -> {restored}.")
        if 0 < percent < 100 and style != 128:
            from PIL import Image
            raw = bytes(self.cpu.mem_read(0x2020000, width*height*4))
            image = Image.frombytes("RGB", (width, height), raw, "raw", "BGRX", 0, -1)
        else:
            image = original.copy_pixels(before, after, row["calls"], row.get("rectangles"))
        result = dict(effect=row["effect"], original_style=style, size=[width, height],
                      progress=percent, seed=handle, sha256=hashlib.sha256(image.tobytes()).hexdigest(),
                      saved_seed=saved, restored_seed=restored)
        if style == 128:
            result.update(rectangles_count=len(row["rectangles"]),
                          rectangles_sha256=hashlib.sha256(json.dumps(
                              row["rectangles"], separators=(",", ":")).encode()).hexdigest())
        image.close()
        return result


def probe(path):
    oracle = OriginalRandom(path)
    records = []
    for style in STYLES:
        for size in ((1, 1), (2, 2), (31, 19), (19, 31), (32, 20), (65, 49), (64, 48)):
            before, after = original.patterns(*size)
            crc = zlib.crc32(after.tobytes())
            for seed in (0, 1, 0x2003000, 0x7fffffff, 0xffffffff, crc):
                for percent in (0, 1, 10, 25, 33, 34, 50, 66, 67, 75, 90, 99, 100):
                    row = oracle.pixels(style, *size, percent, before, after, seed)
                    row["seed_kind"] = "bitmap-crc32" if seed == crc else "controlled-handle"
                    records.append(row)
            before.close()
            after.close()
    states = []
    for seed in (0, 1, 2, 127, 128, 65535, 0x12345678, 0x7fffffff, 0x80000000, 0xfffffffe, 0xffffffff):
        for limit in (0, 1, 2, 3, 100, 65535, 0x7fffffff):
            value, next_seed = oracle.random(seed, limit)
            states.append(dict(seed=seed, limit=limit, value=value, next_seed=next_seed))
    return dict(file=Path(path).name, source_sha256=oracle.source_sha256, records=records,
                random_samples=states, random_method=hex(oracle.random_method),
                seed_address=hex(oracle.seed_address))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original", nargs="+", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    reports = []
    for path in args.original:
        report = probe(path)
        reports.append(report)
        print(path.name, len(report["records"]), "pixels;", len(report["random_samples"]), "random states", flush=True)
    primary = reports[0]
    for report in reports[1:]:
        if (report["records"], report["random_samples"]) != (primary["records"], primary["random_samples"]):
            raise ValueError("The original executables disagree on the controlled samples.")
    primary["sources"] = [{k: row[k] for k in ("file", "source_sha256", "random_method", "seed_address")}
                          for row in reports]
    primary["evidence"] = ("Bounded original x86 instructions; declared bitmap handle/scanline and Win32 region "
                           "substitutions. Portable runs supply RGB CRC32 as the original Handle seed; "
                           "this does not reproduce Windows Handle identity or GDI rasterization.")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(primary, separators=(",", ":")), encoding="utf-8")
    print("All original records match; saved RandSeed restored.", flush=True)


if __name__ == "__main__":
    main()
