"""Capture shipped polygon calls and independently reconstruct winding pixels.

Requires three verified originals, Unicorn, Capstone and the separately built
Wine winding oracle. Win32/canvas calls are substituted; Windows is not run.
"""
import argparse
import hashlib
import json
import struct
from pathlib import Path

import capstone
import numpy as np
import pefile
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_ESP, UC_X86_REG_EAX, UC_X86_REG_EDX, UC_X86_REG_ECX

from tools import verify_original_picshow as original
from tools.verify_polygon_sampling import Winding, REGION_HASH, LIST_HASH, WINE_REVISION

STYLES = (*range(110, 119), *range(154, 168))
KEYS = (
    "diagonal-from-top-left", "diagonal-from-top-right", "diagonal-from-bottom-left",
    "diagonal-from-bottom-right", "diagonal-sweep-anticlockwise", "diagonal-sweep-clockwise",
    "starburst-clockwise", "starburst-anticlockwise", "triangular-shred", "v-from-left",
    "v-from-right", "v-from-top", "v-from-bottom", "bow-tie-horizontal", "bow-tie-vertical",
    "diagonal-cross-in", "diagonal-cross-out", "zigzag-horizontal", "zigzag-vertical",
    "diamond-shred", "reveal-diamond", "close-diamond", "diagonal-box-out",
)


class OriginalPolygon(original.OriginalEffects):
    def __init__(self, path, styles=STYLES, keys=KEYS):
        raw = Path(path).read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        pe = pefile.PE(data=raw)
        base = pe.OPTIONAL_HEADER.ImageBase
        table = original.PROFILES[digest]["table"] - base
        self.names = {}
        for style, key in zip(styles, keys):
            pointer, function = struct.unpack("<II", pe.get_data(table+(style-1)*8, 8))
            name = pe.get_string_at_rva(pointer-base).decode("cp1252")
            self.names[style] = name
            original.ORIGINAL_NAMES[style] = name
            original.EFFECTS[style] = (key, function)
            original.PROFILES[digest]["functions"][style] = function
        super().__init__(path)
        self.clip = None
        self.canvas_draw = None
        if 113 not in styles:
            return
        start, end = (self.profile["functions"][style] for style in (113, 114))
        decoder = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
        instructions = list(decoder.disasm(pe.get_data(start-base, end-start), start))
        canvas = [int(ins.op_str, 16) for index, ins in enumerate(instructions)
                  if index >= 2 and ins.mnemonic == "call" and ins.op_str.startswith("0x")
                  and instructions[index-1].mnemonic == "xor"
                  and instructions[index-1].op_str == "edx, edx"
                  and instructions[index-2].mnemonic == "xor"
                  and instructions[index-2].op_str == "ecx, ecx"]
        if len(canvas) != 1:
            raise ValueError("Unexpected original canvas draw call")
        self.canvas_draw = canvas[0]
        self.cpu.hook_add(UC_HOOK_CODE, self._canvas_draw, begin=canvas[0], end=canvas[0])

    def _canvas_draw(self, cpu, address, size, user):
        image = struct.unpack("<I", cpu.mem_read(cpu.reg_read(UC_X86_REG_ESP)+4, 4))[0]
        if (cpu.reg_read(UC_X86_REG_EAX), cpu.reg_read(UC_X86_REG_EDX),
                cpu.reg_read(UC_X86_REG_ECX), image) != (0x2002000, 0, 0, 0x2003000):
            raise ValueError("Unexpected TCanvas.Draw input")
        self.calls.append(dict(api="TCanvas.Draw", arguments=[0x2002000, 0, 0, image],
                               region=self.clip, result=1))
        self._return(0, 1)

    def _import(self, cpu, address, size, user):
        name = self.imports[address]
        counts = {"CreatePolygonRgn": 3, "CreateRectRgn": 4, "CreateRoundRectRgn": 6,
                  "CreateEllipticRgn": 4, "SelectClipRgn": 2, "DeleteObject": 1, "CombineRgn": 4}
        if name not in counts:
            super()._import(cpu, address, size, user)
            if name == "BitBlt":
                self.calls[-1]["region"] = self.clip
            return
        count = counts[name]
        args = [original.signed(v) for v in struct.unpack(
            "<" + "I"*count, cpu.mem_read(cpu.reg_read(UC_X86_REG_ESP)+4, 4*count))]
        call = dict(api=name, arguments=args, result=1)
        if name in ("CreatePolygonRgn", "CreateRectRgn", "CreateRoundRectRgn", "CreateEllipticRgn"):
            handle = 0x200b000+4*len(self.regions_created)
            if name == "CreatePolygonRgn":
                pointer, vertices, mode = args
                if not 1 <= vertices <= 101 or mode != 2:
                    raise ValueError(("Unexpected polygon", args))
                points = [list(struct.unpack("<2i", cpu.mem_read(pointer+8*i, 8))) for i in range(vertices)]
                tree = dict(polygon=points)
                call["arguments"], call["points"] = [vertices, mode], points
            elif name == "CreateRectRgn":
                tree = dict(rectangle=args)
            else:
                tree = dict(rounded=args if name == "CreateRoundRectRgn" else
                            args + [args[2]-args[0], args[3]-args[1]])
            self.regions[handle] = tree
            self.regions_created.append(dict(handle=handle, **tree))
            call["result"] = handle
        elif name == "CombineRgn":
            dest, left, right, mode = args
            if left not in self.regions or right not in self.regions or mode not in (2, 3):
                raise ValueError(("Unexpected region combination", args))
            self.regions[dest] = dict(operator=mode, left=self.regions[left], right=self.regions[right])
        elif name == "DeleteObject":
            if args[0] not in self.regions:
                raise ValueError(("Unknown region deleted", args))
        elif name == "SelectClipRgn":
            if args[0] != 0x2002000 or args[1] and args[1] not in self.regions:
                raise ValueError(("Unknown clip", args))
            self.clip = self.regions.get(args[1])
        self.calls.append(call)
        self._return(call["result"], count)

    def draw(self, style, size, percent):
        self.clip = None
        row = self.invoke(style, *size, percent)
        row.pop("function")
        return row


def region_pixels(tree, width, height, winding):
    if tree is None:
        return np.ones((height, width), dtype=np.bool_)
    if "polygon" in tree:
        return np.frombuffer(winding.mask(tree["polygon"], width, height), dtype=np.uint8).reshape(
            height, width).astype(np.bool_)
    if "rectangle" in tree:
        left, top, right, bottom = tree["rectangle"]
        result = np.zeros((height, width), dtype=np.bool_)
        if max(0, left) < min(width, right) and max(0, top) < min(height, bottom):
            result[max(0, top):min(height, bottom), max(0, left):min(width, right)] = True
        return result
    left = region_pixels(tree["left"], width, height, winding)
    right = region_pixels(tree["right"], width, height, winding)
    return left | right if tree["operator"] == 2 else left ^ right


def pixels(row, before, after, winding):
    width, height = row["size"]
    output = np.array(before, copy=True)
    for call in row["calls"]:
        if call["api"] not in ("BitBlt", "TCanvas.Draw"):
            continue
        visible = region_pixels(call.get("region"), width, height, winding)
        if call["api"] == "BitBlt" and call["arguments"] != [
                0x2002000, 0, 0, width, height, 0x2003000, 0, 0, 0xcc0020]:
            raise ValueError(("Unexpected polygon copy", call))
        output[visible] = np.asarray(after)[visible]
    return output.tobytes()


def compact(row):
    drawn = [call for call in row["calls"] if call["api"] in ("BitBlt", "TCanvas.Draw")]
    shapes = [call["points"] for call in row["calls"] if call["api"] == "CreatePolygonRgn"]
    rectangles = [call["arguments"] for call in row["calls"] if call["api"] == "CreateRectRgn"]
    modes = {call["arguments"][-1] for call in row["calls"] if call["api"] == "CombineRgn"}
    if len(modes) > 1 or rectangles not in ([], [[0, 0, *row["size"]]]):
        raise ValueError("Unexpected mixed polygon operations")
    return {key: row[key] for key in ("original_style", "effect", "size", "progress",
                                     "original_x", "original_y", "sha256")} | dict(
        polygons=shapes, full=bool(rectangles), xor=3 in modes,
        draw_api=[call["api"] for call in drawn], api_count=len(row["calls"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("originals", type=Path, nargs=3)
    parser.add_argument("--winding-library", type=Path, required=True)
    parser.add_argument("--winding-manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args()
    manifest = json.loads(options.winding_manifest.read_text())
    if (manifest["region_sha256"], manifest["list_sha256"], manifest["failures"]) != (
            REGION_HASH, LIST_HASH, 0):
        raise ValueError("Unexpected or failed winding oracle")
    winding = Winding(options.winding_library)
    baseline, sources = None, []
    for path in options.originals:
        oracle, records = OriginalPolygon(path), []
        for size in ((1, 1), (2, 2), (9, 7), (31, 19), (19, 31), (64, 48), (65, 49),
                     (403, 201), (201, 403)):
            before, after = original.patterns(*size)
            for style in STYLES:
                for percent in (0, 1, 2, 10, 25, 33, 49, 50, 51, 67, 75, 90, 98, 99, 100):
                    row = oracle.draw(style, size, percent)
                    row["sha256"] = hashlib.sha256(pixels(row, before, after, winding)).hexdigest()
                    records.append(compact(row))
            before.close()
            after.close()
        if baseline is None:
            baseline = records
        elif baseline != records:
            raise ValueError("The shipped originals disagree")
        report = dict(file=path.name, sha256=oracle.source_sha256, records=len(records),
                      canvas_draw=hex(oracle.canvas_draw), names=oracle.names,
                      functions={style: hex(oracle.profile["functions"][style]) for style in STYLES})
        sources.append(report)
        print(json.dumps(report), flush=True)
    options.output.write_text(json.dumps(dict(
        boundary="Original vertices, WINDING flag, region operations and drawing arguments; substituted "
                 "Win32/canvas calls; independent Wine winding pixels; Windows GDI not run",
        sources=sources, wine_revision=WINE_REVISION, winding_source_sha256=REGION_HASH,
        winding_comparisons=manifest["comparisons"], records=baseline), separators=(",", ":")))
    print("matched", len(baseline), "records and compatibility pixels for each of three originals")


if __name__ == "__main__":
    main()
