"""Execute original RGB and separate alpha kernels on bounded scan samples.

Bitmap APIs and the three-pixel border/crop are supplied by this harness.
Numerical instructions and pixel interpolation are the documented original
bytes; this is neither Windows execution nor original PDF export evidence.
"""
import argparse
import hashlib
import json
import random
import struct
import sys
from pathlib import Path

from PIL import Image
from unicorn.x86_const import UC_X86_REG_EBP, UC_X86_REG_EIP, UC_X86_REG_ESP

from verify_original_fast_rotation import OriginalFastRotation, SOURCE_SHA256
from verify_original_gray_rotation import OriginalGrayRotation
from verify_original_alpha_fast import OriginalAlphaFastRotation


def smooth_core(oracle, image, angle, selector, alpha=False):
    cpu = oracle.cpu
    oracle.heap, oracle.images = 0x3000000, {}
    width, height = image.size
    padded = Image.new("L" if alpha else "RGB", (width+6, height+6),
                       0 if alpha else (255, 255, 255))
    padded.paste(image, (3, 3))
    oracle._create(*padded.size, padded.tobytes(), oracle.bitmap)
    frame = 0x2010000
    cpu.mem_write(frame-0x400, bytes(0x500))
    cpu.mem_write(frame-0xc, struct.pack("<I", oracle.bitmap))
    cpu.mem_write(frame-0x14, struct.pack("<I", 0 if alpha else 0xFFFFFF))
    cpu.mem_write(frame-0x15, bytes([selector]))
    if alpha:
        cpu.mem_write(frame-0x10, struct.pack("<I", 0))
    else:
        cpu.mem_write(frame-0xf, b"\xff\xff\xff")
    cpu.mem_write(frame+(8 if alpha else 0x14), struct.pack("<d", angle))
    entry, stop = (0x558008, 0x5582d0) if alpha else (0x5576f5, 0x557a2f)
    cpu.mem_write(0x2001000, b"\xdb\xe3\xd9\x2d"+struct.pack("<I", 0x2001200)
                  +b"\xe9"+struct.pack("<i", entry-(0x2001000+13)))
    cpu.reg_write(UC_X86_REG_EBP, frame)
    cpu.reg_write(UC_X86_REG_ESP, frame-0x100)
    cpu.emu_start(0x2001000, stop, timeout=60_000_000)
    if cpu.reg_read(UC_X86_REG_EIP) != stop:
        raise RuntimeError("Original interpolation did not complete")
    target = struct.unpack("<I", cpu.mem_read(frame-0x68, 4))[0]
    width, height, _, _ = oracle.images[target]
    result = Image.frombytes("L" if alpha else "RGB", (width, height), oracle._pixels(target))
    return result.crop((3, 3, width-3, height-3))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--random-cases", type=int, default=100)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from officertools.engine.scan_rotation import rotate_scan
    rgb = OriginalFastRotation(args.binary)
    fast_rgb = OriginalFastRotation(args.binary)
    fast_alpha = OriginalAlphaFastRotation(args.binary)
    smooth_alpha, point_alpha = OriginalGrayRotation(args.binary), OriginalGrayRotation(args.binary)
    cases, records = [], []
    angles = (5.3, -7.6, .5, -12.4, 45., -30., 89.9)
    for mode, seed, selectors in (("RGBA", 20261210, (0, 1, 2)), ("LA", 20261213, (0, 2))):
        for angle in angles:
            cases.extend(dict(mode=mode, seed=seed, size=(17, 23), angle=angle, selector=selector)
                         for selector in selectors)
    cases.extend(dict(mode="RGBA", seed=20261210, size=(17, 23), angle=angle, selector=0)
                 for angle in (-90., 90.))
    rng = random.Random(20261214)
    for _ in range(max(0, args.random_cases)):
        selector = rng.choice((0, 1, 2))
        cases.append(dict(mode=rng.choice(("RGBA", "LA")), seed=rng.randrange(2**32),
                          size=(rng.randrange(3, 41), rng.randrange(3, 51)),
                          angle=rng.choice((*angles, -45., .0102, -.0102)),
                          selector=selector))
    for case in cases:
        mode, size = case["mode"], case["size"]
        data = random.Random(case["seed"]).randbytes(size[0]*size[1]*(4 if mode == "RGBA" else 2))
        image = Image.frombytes(mode, size, data)
        angle, selector = case["angle"], case["selector"]
        if mode == "RGBA":
            if selector == 0:
                original = fast_rgb.run(image.convert("RGB"), angle)
                alpha = fast_alpha.run(image.getchannel("A"), angle)
            else:
                original = smooth_core(rgb, image.convert("RGB"), angle, selector)
                alpha = smooth_core(smooth_alpha, image.getchannel("A"), angle, selector, alpha=True)
            original.putalpha(alpha)
        else:
            channels = [point_alpha.run(image.getchannel(channel), angle, fill)
                        for channel, fill in (("L", 255), ("A", 0))]
            original = Image.merge("LA", channels)
        resample = ("fast" if selector == 0 else Image.Resampling.BILINEAR
                    if selector == 1 else Image.Resampling.BICUBIC)
        try:
            actual = rotate_scan(image, angle, resample)
            match = original.size == actual.size and original.tobytes() == actual.tobytes()
            error = ""
        except ValueError as failure:
            match, error = False, str(failure)
        record = {**case, "original_size": original.size,
                  "input_sha256": hashlib.sha256(data).hexdigest(),
                  "original_sha256": hashlib.sha256(original.tobytes()).hexdigest(),
                  "match": match, "error": error}
        records.append(record)
        print(json.dumps(record), flush=True)
    report = dict(source_sha256=SOURCE_SHA256, scope=__doc__.strip(), fpu_control="0x1332",
                  total=len(records), mismatches=sum(not row["match"] for row in records), cases=records)
    args.output.write_text(json.dumps(report, indent=2))
    return bool(report["mismatches"])


if __name__ == "__main__":
    sys.exit(main())
