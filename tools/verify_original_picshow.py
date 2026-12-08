"""Execute bounded original TPicShow instructions and record drawing evidence.

Requires pefile, Unicorn and Pillow. This substitutes the declared TBitmap
and Win32 interfaces; it does not run Windows or emulate GDI rasterization.
The reference pixels use independent, clipped SRCCOPY on controlled RGB.
"""
import argparse
import hashlib
import json
import struct
from pathlib import Path

import pefile
from PIL import Image
from unicorn import Uc, UC_ARCH_X86, UC_MODE_32, UC_HOOK_CODE
from unicorn.x86_const import (
    UC_X86_REG_EAX, UC_X86_REG_EBP, UC_X86_REG_EBX, UC_X86_REG_ECX,
    UC_X86_REG_EDX, UC_X86_REG_EIP, UC_X86_REG_ESI, UC_X86_REG_ESP,
)

SOURCE_SHA256 = "713c1c9978de2b7406fc8c1154db1c84ef024112b4aa7a73536803f20953a87a"
# Entries independently read from the shipped table at 0x726dbc.
EFFECTS = {
    3: ("cover-left", 0x66dee4), 4: ("cover-right", 0x66df2c),
    5: ("wipe-right", 0x66df74), 6: ("wipe-left", 0x66dfb8),
    11: ("reveal-horizontal", 0x66e184), 12: ("close-horizontal", 0x66e1d8),
    20: ("cover-up", 0x66e688), 21: ("cover-down", 0x66e6d4),
    22: ("wipe-down", 0x66e724), 23: ("wipe-up", 0x66e768),
    28: ("reveal-vertical", 0x66e934), 29: ("close-vertical", 0x66e990),
    39: ("cover-northwest", 0x66ef00), 40: ("cover-southwest", 0x66ef4c),
    41: ("cover-southeast", 0x66ef9c), 42: ("cover-northeast", 0x66efec),
    43: ("wipe-from-northwest", 0x66f03c), 44: ("wipe-from-southwest", 0x66f080),
    45: ("wipe-from-southeast", 0x66f0d4), 46: ("wipe-from-northeast", 0x66f130),
    53: ("reveal-box", 0x66f404), 54: ("close-box", 0x66f47c),
    55: ("reveal-four-corners", 0x66f52c), 57: ("slide-four-quarters", 0x66f764),
    60: ("bars-from-right", 0x66f9f0), 61: ("bars-from-left", 0x66faa4),
    62: ("bars-left-then-right", 0x66fb58), 63: ("bars-right-then-left", 0x66fc0c),
    64: ("bars-from-sides", 0x66fcc0),
    71: ("bars-from-bottom", 0x6701ac), 72: ("bars-from-top", 0x670260),
    73: ("bars-top-then-bottom", 0x670314), 74: ("bars-bottom-then-top", 0x6703c8),
    75: ("bars-from-top-bottom", 0x67047c),
    86: ("criss-cross-from-bottom-right", 0x670d54),
    87: ("criss-cross-from-top-right", 0x670e08),
    88: ("criss-cross-from-bottom-left", 0x670ebc),
    89: ("criss-cross-from-top-left", 0x670f70),
    90: ("criss-cross-bounce-top-left", 0x671024),
    91: ("criss-cross-bounce-bottom-left", 0x6710d8),
    92: ("criss-cross-bounce-top-right", 0x67118c),
    93: ("criss-cross-bounce-bottom-right", 0x671240),
    94: ("criss-cross-from-right-top-bottom", 0x6712f4),
    95: ("criss-cross-from-left-top-bottom", 0x6713a4),
    96: ("criss-cross-from-sides-bottom", 0x671454),
    97: ("criss-cross-from-sides-top", 0x671504),
    98: ("criss-cross-from-all-sides", 0x6715b4),
    99: ("criss-cross-diagonal-intersection", 0x671664),
    119: ("fade", 0x672808),
    129: ("slide-right", 0x672e00), 130: ("slide-left", 0x672e78),
    133: ("slide-down", 0x672fe4), 134: ("slide-up", 0x673058),
    137: ("blinds-vertical", 0x6731c0), 138: ("blinds-horizontal", 0x6732f4),
    139: ("uneven-blinds-left", 0x673428), 140: ("uneven-blinds-right", 0x673558),
    141: ("uneven-blinds-top", 0x673684), 142: ("uneven-blinds-bottom", 0x6737b4),
    143: ("rectangular-shred", 0x6738e0),
    146: ("rectangles-from-left", 0x673cac), 147: ("rectangles-from-right", 0x673e2c),
    148: ("rectangles-from-top", 0x673fac), 149: ("rectangles-from-bottom", 0x67412c),
}
ORIGINAL_NAMES = {
    3: "Slide in from right", 4: "Slide in from left",
    5: "Reveal from left", 6: "Reveal from right",
    11: "Reveal out from middle", 12: "Reveal in from sides",
    20: "Slide in from bottom", 21: "Slide in from top",
    22: "Reveal from top", 23: "Reveal from bottom",
    28: "Reveal from middle (horiz)", 29: "Slide in from top / bottom",
    39: "Slide in from bottom right", 40: "Slide in from top right",
    41: "Slide in from top left", 42: "Slide in from bottom left",
    43: "Reveal from top left", 44: "Reveal from bottom left",
    45: "Reveal from bottom right", 46: "Reveal from top right",
    53: "Reveal out from centre", 54: "Reveal in to centre",
    55: "Quarters Reveal in to middle", 57: "Quarters Slide in to middle",
    60: "Bars in from right", 61: "Bars in from left",
    62: "Bars left then right", 63: "Bars right then left", 64: "Bars from both sides",
    71: "Bars from bottom", 72: "Bars from top", 73: "Bars top then bottom",
    74: "Bars bottom then top", 75: "Bars from top and bottom",
    86: "Criss Cross reveal from bottom right", 87: "Criss Cross reveal from top right",
    88: "Criss Cross reveal from bottom left", 89: "Criss Cross reveal from top left",
    90: "Criss Cross reveal bounce from top left",
    91: "Criss Cross reveal bounce from bottom left",
    92: "Criss Cross reveal bounce from top right",
    93: "Criss Cross reveal bounce from bottom right",
    94: "Criss Cross reveal from right top and bottom",
    95: "Criss Cross reveal from left top and bottom",
    96: "Criss Cross reveal from left right and bottom",
    97: "Criss Cross reveal from left right and top",
    98: "Criss Cross reveal from top left right and bottom",
    99: "Criss Cross reveal from bottom left top right",
    119: "Fade", 129: "Push right", 130: "Push left", 133: "Push down", 134: "Push up",
    137: "Blind vertically", 138: "Blind horizontally",
    139: "Uneven blind from left", 140: "Uneven blind from right",
    141: "Uneven blind from top", 142: "Uneven blind from bottom",
    143: "Rectangular shred",
    146: "Rectangles apear from left and disapear to right",
    147: "Rectangles apear from right and disapear to left",
    148: "Rectangles apear from up and disapear to bottom",
    149: "Rectangles apear from bottom and disapear to up",
}
REGION_STYLES = (*range(60, 65), *range(71, 76), *range(86, 100),
                 137, 138, 139, 140, 141, 142, 143, 146, 147, 148, 149)
# Addresses were independently read from each shipped file's function table
# and decoded numeric methods. No address is inferred from a unit-wide shift.
PROFILES = {
    SOURCE_SHA256: {
        "name": "photoslideshow.exe", "table": 0x726dbc,
        "identities": (0x438eb8, 0x4349fc), "scanline": 0x439028,
        "quantization": (0x6789bb, 0x678a35), "timing": 0x678458,
        "setter_paint": 0x6773bb, "setter_epilogue": 0x67756f,
        "timer_start": 0x678018, "handle_allocated": 0x483dd0, "timer_callback": 0x676ef8,
        "region_methods": (0x66ce28, 0x66cec4, 0x66cf50, 0x403d78),
        "region_clear": 0x66ce8c, "region_realloc": 0x402b38,
        "functions": {number: function for number, (_, function) in EFFECTS.items()},
    },
    "c9bf5df46313a7047fec69bf06a687cb1001150c0fbd8c639f65faa962b106ed": {
        "name": "ShowExecutor.exe", "table": 0x5d231c,
        "identities": (0x42c0e4, 0x427a8c), "scanline": 0x42c254,
        "quantization": (0x49b1ff, 0x49b279), "timing": 0x49ac9c,
        "setter_paint": 0x499bff, "setter_epilogue": 0x499db3,
        "timer_start": 0x49a85c, "handle_allocated": 0x458fd4, "timer_callback": 0x49973c,
        "configuration": (0x5ceaa6, 0x5ceaea),
        "display_setter": 0x49b664, "display_transfer": (0x5cfcf9, 0x5cfd11),
        "document_global": 0x6033e4, "form_timer_offset": 0x318,
        "timer_update": 0x4353b0,
        "region_methods": (0x47c238, 0x47c2d4, 0x47c360, 0x403974),
        "region_clear": 0x47c29c, "region_realloc": 0x402848,
        "functions": {
            3: 0x47d2f4, 4: 0x47d33c, 5: 0x47d384, 6: 0x47d3c8,
            11: 0x47d594, 12: 0x47d5e8, 20: 0x47da98, 21: 0x47dae4,
            22: 0x47db34, 23: 0x47db78, 28: 0x47dd44, 29: 0x47dda0,
            39: 0x47e310, 40: 0x47e35c, 41: 0x47e3ac, 42: 0x47e3fc,
            43: 0x47e44c, 44: 0x47e490, 45: 0x47e4e4, 46: 0x47e540,
            53: 0x47e814, 54: 0x47e88c, 55: 0x47e93c, 57: 0x47eb74,
            60: 0x47ee00, 61: 0x47eeb4, 62: 0x47ef68, 63: 0x47f01c, 64: 0x47f0d0,
            71: 0x47f5bc, 72: 0x47f670, 73: 0x47f724, 74: 0x47f7d8, 75: 0x47f88c,
            86: 0x480164, 87: 0x480218, 88: 0x4802cc, 89: 0x480380,
            90: 0x480434, 91: 0x4804e8, 92: 0x48059c, 93: 0x480650,
            94: 0x480704, 95: 0x4807b4, 96: 0x480864, 97: 0x480914, 98: 0x4809c4,
            99: 0x480a74,
            119: 0x481c18, 129: 0x482210, 130: 0x482288,
            133: 0x4823f4, 134: 0x482468,
            137: 0x4825d0, 138: 0x482704, 139: 0x482838,
            140: 0x482968, 141: 0x482a94, 142: 0x482bc4,
            143: 0x482cf0, 146: 0x4830bc, 147: 0x48323c, 148: 0x4833bc, 149: 0x48353c,
        },
    },
    "6f897e6c8001584bdd1354ebb45f1ba25ad46973e7a909b2b93f5f7b8bf10394": {
        "name": "ShowScr.scr", "table": 0x5cb298,
        "identities": (0x42b728, 0x4270d0), "scanline": 0x42b898,
        "quantization": (0x494277, 0x4942f1), "timing": 0x493d14,
        "setter_paint": 0x492c77, "setter_epilogue": 0x492e2b,
        "timer_start": 0x4938d4, "handle_allocated": 0x4525d4, "timer_callback": 0x4927b4,
        "configuration": (0x5c795a, 0x5c799e),
        "display_setter": 0x4946dc, "display_transfer": (0x5c8783, 0x5c879b),
        "document_global": 0x5fc360, "form_timer_offset": 0x308,
        "timer_update": 0x4344dc,
        "region_methods": (0x4752b0, 0x47534c, 0x4753d8, 0x4039d4),
        "region_clear": 0x475314, "region_realloc": 0x402848,
        "functions": {
            3: 0x47636c, 4: 0x4763b4, 5: 0x4763fc, 6: 0x476440,
            11: 0x47660c, 12: 0x476660, 20: 0x476b10, 21: 0x476b5c,
            22: 0x476bac, 23: 0x476bf0, 28: 0x476dbc, 29: 0x476e18,
            39: 0x477388, 40: 0x4773d4, 41: 0x477424, 42: 0x477474,
            43: 0x4774c4, 44: 0x477508, 45: 0x47755c, 46: 0x4775b8,
            53: 0x47788c, 54: 0x477904, 55: 0x4779b4, 57: 0x477bec,
            60: 0x477e78, 61: 0x477f2c, 62: 0x477fe0, 63: 0x478094, 64: 0x478148,
            71: 0x478634, 72: 0x4786e8, 73: 0x47879c, 74: 0x478850, 75: 0x478904,
            86: 0x4791dc, 87: 0x479290, 88: 0x479344, 89: 0x4793f8,
            90: 0x4794ac, 91: 0x479560, 92: 0x479614, 93: 0x4796c8,
            94: 0x47977c, 95: 0x47982c, 96: 0x4798dc, 97: 0x47998c, 98: 0x479a3c,
            99: 0x479aec,
            119: 0x47ac90, 129: 0x47b288, 130: 0x47b300,
            133: 0x47b46c, 134: 0x47b4e0,
            137: 0x47b648, 138: 0x47b77c, 139: 0x47b8b0,
            140: 0x47b9e0, 141: 0x47bb0c, 142: 0x47bc3c,
            143: 0x47bd68, 146: 0x47c134, 147: 0x47c2b4, 148: 0x47c434, 149: 0x47c5b4,
        },
    },
}


def signed(value):
    return value - (1 << 32) if value & (1 << 31) else value


def muldiv(a, b, c):
    sign = -1 if a * b * c < 0 else 1
    return sign * ((2 * abs(a * b) + abs(c)) // (2 * abs(c)))


class OriginalEffects:
    def __init__(self, executable):
        raw = Path(executable).read_bytes()
        self.source_sha256 = hashlib.sha256(raw).hexdigest()
        if self.source_sha256 not in PROFILES:
            raise ValueError("The bounded probe requires the verified original executable.")
        self.profile = PROFILES[self.source_sha256]
        pe = pefile.PE(data=raw)
        image = pe.get_memory_mapped_image()
        self.cpu = cpu = Uc(UC_ARCH_X86, UC_MODE_32)
        cpu.mem_map(pe.OPTIONAL_HEADER.ImageBase, (len(image) + 4095) & ~4095)
        cpu.mem_write(pe.OPTIONAL_HEADER.ImageBase, image)
        cpu.mem_map(0x2000000, 0x100000)
        # FS base is zero in this bounded emulator. The original try/finally
        # installs/restores an exception chain here; no exception is injected.
        cpu.mem_map(0, 0x1000)
        cpu.mem_write(0, struct.pack("<I", 0xffffffff))
        self.imports = {}
        for index, entry in enumerate(
                entry for library in pe.DIRECTORY_ENTRY_IMPORT for entry in library.imports):
            target = 0x2008000 + index * 16
            self.imports[target] = entry.name.decode() if entry.name else f"ordinal:{entry.ordinal}"
            cpu.mem_write(entry.address, struct.pack("<I", target))
            cpu.mem_write(target, b"\xc3")
            cpu.hook_add(UC_HOOK_CODE, self._import, begin=target, end=target)
        for address in self.profile["identities"]:
            cpu.hook_add(UC_HOOK_CODE, self._identity, begin=address, end=address)
        address = self.profile["scanline"]
        cpu.hook_add(UC_HOOK_CODE, self._scanline, begin=address, end=address)
        for address, callback in zip(self.profile["region_methods"],
                                     (self._region_construct, self._region_add,
                                      self._region_create, self._region_free)):
            cpu.hook_add(UC_HOOK_CODE, callback, begin=address, end=address)
        for number, function in self.profile["functions"].items():
            name_pointer, actual = struct.unpack(
                "<II", cpu.mem_read(self.profile["table"] + (number - 1) * 8, 8))
            if actual != function:
                raise ValueError(f"Original effect {number} points to {actual:#x}, not {function:#x}.")
            name = bytes(cpu.mem_read(name_pointer, 128)).split(b"\0", 1)[0].decode("cp1252")
            if name != ORIGINAL_NAMES[number]:
                raise ValueError(f"Original effect {number} is named {name!r}.")

    def _return(self, value, count=0):
        cpu = self.cpu
        stack = cpu.reg_read(UC_X86_REG_ESP)
        target = struct.unpack("<I", cpu.mem_read(stack, 4))[0]
        cpu.reg_write(UC_X86_REG_EAX, value & 0xffffffff)
        cpu.reg_write(UC_X86_REG_ESP, stack + 4 + count * 4)
        cpu.reg_write(UC_X86_REG_EIP, target)

    def _identity(self, cpu, address, size, user):
        self._return(cpu.reg_read(UC_X86_REG_EAX))

    def _region_construct(self, cpu, address, size, user):
        if cpu.reg_read(UC_X86_REG_EDX) & 255 != 1:
            raise ValueError("Unexpected original region constructor mode.")
        self.rectangles = []
        self._return(0x200a000)

    def _region_add(self, cpu, address, size, user):
        if cpu.reg_read(UC_X86_REG_EAX) != 0x200a000:
            raise ValueError("Unexpected original region object.")
        bottom, right = struct.unpack("<II", cpu.mem_read(cpu.reg_read(UC_X86_REG_ESP)+4, 8))
        self.rectangles.append([signed(cpu.reg_read(UC_X86_REG_EDX)),
                                signed(cpu.reg_read(UC_X86_REG_ECX)),
                                signed(right), signed(bottom)])
        self._return(0, 2)

    def _region_create(self, cpu, address, size, user):
        if cpu.reg_read(UC_X86_REG_EAX) != 0x200a000:
            raise ValueError("Unexpected original region object.")
        handle = 0x200b000+4*len(self.regions_created)
        rectangles = [row[:] for row in self.rectangles]
        self.regions[handle] = rectangles
        self.regions_created.append(dict(handle=handle, rectangles=rectangles))
        self._return(handle)

    def _region_free(self, cpu, address, size, user):
        if cpu.reg_read(UC_X86_REG_EAX) != 0x200a000:
            raise ValueError("Unexpected original region object.")
        self._return(0)

    def _scanline(self, cpu, address, size, user):
        bitmap, row = cpu.reg_read(UC_X86_REG_EAX), cpu.reg_read(UC_X86_REG_EDX)
        if bitmap not in (0x2002000, 0x2003000) or not 0 <= row < self.height:
            raise ValueError("Unexpected original scanline request.")
        base = 0x2020000 if bitmap == 0x2002000 else 0x2040000
        self._return(base + (self.height - 1 - row) * self.width * 4)

    def _import(self, cpu, address, size, user):
        name = self.imports[address]
        counts = {"BitBlt": 9, "MulDiv": 3, "ExcludeClipRect": 5, "SelectClipRgn": 2,
                  "DeleteObject": 1, "CombineRgn": 4}
        if name not in counts:
            raise RuntimeError(f"Unsubstituted original import: {name}")
        count = counts[name]
        args = [signed(value) for value in struct.unpack(
            "<" + "I" * count, cpu.mem_read(cpu.reg_read(UC_X86_REG_ESP) + 4, count * 4))]
        if name == "DeleteObject" and args != [0x200b000] and args != [0x200b004]:
            raise ValueError("Unexpected original region handle.")
        if name == "DeleteObject" and args == [0x200b004] and len(self.regions_created) != 2:
            raise ValueError("The second original region was not created.")
        if name == "CombineRgn":
            if args != [0x200b000, 0x200b000, 0x200b004, 1] or len(self.regions_created) != 2:
                raise ValueError("Unexpected original region intersection.")
            rectangles = []
            for a in self.regions[args[1]]:
                for b in self.regions[args[2]]:
                    row = [max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])]
                    if row[0] < row[2] and row[1] < row[3]:
                        rectangles.append(row)
            self.regions[args[0]] = self.rectangles = rectangles
        result = muldiv(*args) if name == "MulDiv" else 1
        self.calls.append({"api": name, "arguments": args, "result": result})
        self._return(result, count)

    def invoke(self, number, width, height, percent, before=None, after=None):
        if number not in EFFECTS or not 1 <= min(width, height) <= max(width, height) <= 32768:
            raise ValueError("Invalid bounded original geometry input.")
        if not 0 <= percent <= 100:
            raise ValueError("Original progress must be an integer percentage.")
        self.width, self.height = width, height
        self.rectangles = []
        self.regions, self.regions_created = {}, []
        if number == 119:
            if width * height > 32768:
                raise ValueError("The original fade pixel probe is limited to 32768 pixels.")
            if before is None or after is None or before.size != (width, height) or after.size != before.size:
                raise ValueError("Fade requires two explicit, equally sized RGB inputs.")
            self.cpu.mem_write(0x2020000, before.tobytes("raw", "BGRX", 0, -1))
            self.cpu.mem_write(0x2040000, after.tobytes("raw", "BGRX", 0, -1))
        cpu = self.cpu
        frame, control, stack, stop = 0x2007000, 0x2005000, 0x20f0000, 0x2001000
        cpu.mem_write(frame - 4, struct.pack("<I", control))
        cpu.mem_write(control + 0x2a4, struct.pack("<II", width, height))
        cpu.mem_write(control + 0x234, bytes([percent]))
        cpu.reg_write(UC_X86_REG_EBP, frame)
        cpu.reg_write(UC_X86_REG_ESP, stack)
        self.calls = []
        start, end = self.profile["quantization"]
        cpu.emu_start(start, end, count=1000)
        if cpu.reg_read(UC_X86_REG_EIP) != end:
            raise RuntimeError("Original quantization did not complete.")
        x, y = cpu.reg_read(UC_X86_REG_EBX), cpu.reg_read(UC_X86_REG_ESI)
        quantization = self.calls
        if len(quantization) != 2 or any(row["api"] != "MulDiv" for row in quantization):
            raise RuntimeError("Unexpected original quantization calls.")
        self.calls = []
        # UpdateDisplay handles the endpoints outside the effect function.
        if percent == 100:
            self.calls = [{"api": "BitBlt", "arguments": [
                0x2002000, 0, 0, width, height, 0x2003000, 0, 0, 0xcc0020]}]
        elif percent:
            cpu.mem_write(stack, struct.pack("<5I", stop, percent, y, x, height))
            cpu.reg_write(UC_X86_REG_ESP, stack)
            cpu.reg_write(UC_X86_REG_EAX, 0x2002000)
            cpu.reg_write(UC_X86_REG_EDX, 0x2003000)
            cpu.reg_write(UC_X86_REG_ECX, width)
            try:
                cpu.emu_start(self.profile["functions"][number], stop,
                              count=getattr(self, "instruction_limit", 2_000_000))
            except Exception as error:
                raise RuntimeError(f"Original effect {number}, size {width}x{height}, "
                                   f"percent {percent}, instruction {cpu.reg_read(UC_X86_REG_EIP):#x}") from error
            if cpu.reg_read(UC_X86_REG_EIP) != stop:
                raise RuntimeError("Original effect did not complete.")
        result = dict(effect=EFFECTS[number][0], original_style=number,
                      function=hex(self.profile["functions"][number]), size=[width, height], progress=percent,
                      original_x=x, original_y=y, quantization_calls=quantization, calls=self.calls)
        if number in REGION_STYLES:
            result["rectangles"] = self.rectangles
        if number == 99:
            result["regions_created"] = self.regions_created
        if number == 119:
            if 0 < percent < 100:
                pixels = bytes(cpu.mem_read(0x2020000, width * height * 4))
                image = Image.frombytes("RGB", (width, height), pixels, "raw", "BGRX", 0, -1)
            else:
                image = after if percent == 100 else before
            result["native_pixel_sha256"] = hashlib.sha256(image.tobytes()).hexdigest()
            self.last_fade_pixels = image.tobytes()
        return result


class OriginalTiming(OriginalEffects):
    def __init__(self, executable):
        super().__init__(executable)
        address = self.profile["setter_paint"]
        self.cpu.hook_add(UC_HOOK_CODE, self._skip_paint, begin=address, end=address)

    def _skip_paint(self, cpu, address, size, user):
        # The original setter has already clamped/stored Progress. Skip its
        # window invalidation and drawing, retaining its original epilogue.
        cpu.reg_write(UC_X86_REG_EIP, self.profile["setter_epilogue"])

    def _import(self, cpu, address, size, user):
        if self.imports[address] != "GetTickCount":
            return super()._import(cpu, address, size, user)
        if not self.clocks:
            raise RuntimeError("Unexpected original clock request.")
        value = self.clocks.pop(0)
        self.calls.append({"api": "GetTickCount", "result": value})
        self._return(value)

    def update(self, progress, step, delay, elapsed, last=1000, gap=0, exact=False, reverse=False):
        cpu, control, stack, stop = self.cpu, 0x2005000, 0x20f0000, 0x2001000
        cpu.mem_write(control, b"\0" * 0x400)
        cpu.mem_write(control + 0x230, struct.pack("<HH4B", step, delay,
                                                  progress, int(reverse), 1, int(exact)))
        cpu.mem_write(control + 0x2c0, struct.pack("<I", last))
        first, second = (last + elapsed) & 0xffffffff, (last + elapsed + gap) & 0xffffffff
        self.clocks = [first, second] if exact else [second]
        self.calls = []
        cpu.mem_write(stack, struct.pack("<I", stop))
        cpu.reg_write(UC_X86_REG_ESP, stack)
        cpu.reg_write(UC_X86_REG_EAX, control)
        cpu.emu_start(self.profile["timing"], stop, count=10000)
        if cpu.reg_read(UC_X86_REG_EIP) != stop or self.clocks:
            raise RuntimeError("Original timing function did not complete as expected.")
        actual = dict(progress=cpu.mem_read(control + 0x234, 1)[0],
                      continuing=bool(cpu.reg_read(UC_X86_REG_EAX) & 0xff),
                      last_update=struct.unpack("<I", cpu.mem_read(control + 0x2c0, 4))[0])
        advance = muldiv(step, elapsed, delay) if exact else step
        expected_progress = max(0, progress - advance) if reverse else min(100, progress + advance)
        expected = dict(progress=expected_progress, continuing=expected_progress != (0 if reverse else 100),
                        last_update=second)
        return dict(input=dict(progress=progress, step=step, delay=delay, elapsed=elapsed,
                               last=last, gap=gap, exact=exact, reverse=reverse),
                    actual=actual, expected=expected, passed=actual == expected, calls=self.calls)


class OriginalConfiguration(OriginalEffects):
    """Only original configuration copies, setters and display interval transfer."""
    def __init__(self, executable):
        super().__init__(executable)
        if "configuration" not in self.profile:
            raise ValueError("Configuration probes support the two verified shipped players.")
        address = self.profile["timer_update"]
        self.cpu.hook_add(UC_HOOK_CODE, self._skip_timer_update, begin=address, end=address)

    def _skip_timer_update(self, cpu, address, size, user):
        # TTimer.SetInterval already stored the original argument. OS timer
        # registration is deliberately not simulated.
        self._return(0)

    def configure(self, step, delay, exact, threaded):
        cpu = self.cpu
        frame, owner, config, control = 0x2007000, 0x2001000, 0x2002000, 0x2005000
        cpu.mem_write(owner, b"\0" * 0x100)
        cpu.mem_write(control, b"\0" * 0x400)
        cpu.mem_write(owner + 4, struct.pack("<I", control))
        cpu.mem_write(owner + 0xc, struct.pack("<I", config))
        cpu.mem_write(config + 0x18, struct.pack("<I", step))
        cpu.mem_write(config + 0x14, struct.pack("<I", delay))
        cpu.mem_write(config + 6, bytes([int(exact)]))
        cpu.mem_write(config + 9, bytes([int(threaded)]))
        cpu.mem_write(frame - 4, struct.pack("<I", owner))
        cpu.reg_write(UC_X86_REG_EBP, frame)
        cpu.reg_write(UC_X86_REG_ESP, 0x20f0000)
        cpu.reg_write(UC_X86_REG_EBX, config)
        start, end = self.profile["configuration"]
        cpu.emu_start(start, end, count=1000)
        if cpu.reg_read(UC_X86_REG_EIP) != end:
            raise RuntimeError("Original configuration segment did not complete.")
        observed = dict(step=struct.unpack("<H", cpu.mem_read(control + 0x230, 2))[0],
                        delay=struct.unpack("<H", cpu.mem_read(control + 0x232, 2))[0],
                        exact=bool(cpu.mem_read(control + 0x237, 1)[0]),
                        threaded=bool(cpu.mem_read(control + 0x22c, 1)[0]))
        word = step & 0xffff
        expected = dict(step=1 if word == 0 else 99 if word > 100 else word,
                        delay=delay & 0xffff, exact=exact, threaded=threaded)
        return dict(input=dict(step=step, delay=delay, exact=exact, threaded=threaded),
                    actual=observed, expected=expected, passed=observed == expected)

    def display_interval(self, value):
        cpu = self.cpu
        owner, config, form, timer, stack, stop = (
            0x2001000, 0x2002000, 0x2005000, 0x2006000, 0x20f0000, 0x2004000)
        cpu.mem_write(timer, b"\0" * 0x100)
        cpu.mem_write(owner + 0xc, struct.pack("<I", config))
        # This cross-unit global points to the singleton's storage, which in
        # turn contains the document. Both original MOV dereferences execute.
        storage = 0x2000100
        cpu.mem_write(storage, struct.pack("<I", owner))
        cpu.mem_write(self.profile["document_global"], struct.pack("<I", storage))
        cpu.mem_write(form + self.profile["form_timer_offset"], struct.pack("<I", timer))
        cpu.mem_write(stack, struct.pack("<I", stop))
        cpu.reg_write(UC_X86_REG_EAX, config)
        cpu.reg_write(UC_X86_REG_EDX, value)
        cpu.reg_write(UC_X86_REG_ESP, stack)
        cpu.emu_start(self.profile["display_setter"], stop, count=100)
        if cpu.reg_read(UC_X86_REG_EIP) != stop:
            raise RuntimeError("Original display interval setter did not complete.")
        if struct.unpack("<I", cpu.mem_read(config + 0x10, 4))[0] != value:
            raise RuntimeError("Original configuration did not retain the display interval.")
        cpu.reg_write(UC_X86_REG_EBX, form)
        cpu.reg_write(UC_X86_REG_ESP, stack)
        start, end = self.profile["display_transfer"]
        cpu.emu_start(start, end, count=1000)
        if cpu.reg_read(UC_X86_REG_EIP) != end:
            raise RuntimeError("Original display interval transfer did not complete.")
        observed = struct.unpack("<I", cpu.mem_read(timer + 0x30, 4))[0]
        return dict(input=value, actual=observed, expected=value, passed=observed == value)


class OriginalTimer(OriginalEffects):
    """Run the original StartTimer with explicitly supplied device capabilities."""
    def __init__(self, executable):
        super().__init__(executable)
        address = self.profile["handle_allocated"]
        self.cpu.hook_add(UC_HOOK_CODE, self._handle_allocated, begin=address, end=address)

    def _handle_allocated(self, cpu, address, size, user):
        self._return(int(self.allocated))

    def _import(self, cpu, address, size, user):
        name = self.imports[address]
        counts = {"timeGetDevCaps": 2, "timeBeginPeriod": 1, "timeSetEvent": 5}
        if name not in counts:
            return super()._import(cpu, address, size, user)
        count = counts[name]
        args = list(struct.unpack("<" + "I" * count,
                                 cpu.mem_read(cpu.reg_read(UC_X86_REG_ESP) + 4, count * 4)))
        result = 0
        if name == "timeGetDevCaps":
            if args[1] != 8 or not 0x20e0000 <= args[0] < 0x20f0000:
                raise ValueError("Unexpected original timer capability buffer.")
            cpu.mem_write(args[0], struct.pack("<II", *self.capabilities))
            result = int(self.capability_error)
        elif name == "timeSetEvent":
            if args[2:] != [self.profile["timer_callback"], 0x2005000, 1]:
                raise ValueError("Unexpected original timer callback, owner or mode.")
            result = self.created_id
        self.calls.append({"api": name, "arguments": args, "result": result})
        self._return(result, count)

    def start(self, delay, capabilities, existing=0, allocated=True, loading=False,
              capability_error=False, created_id=42):
        cpu, control, stack, stop = self.cpu, 0x2005000, 0x20f0000, 0x2001000
        self.allocated, self.capabilities = allocated, capabilities
        self.capability_error, self.created_id = capability_error, created_id
        cpu.mem_write(control, b"\0" * 0x400)
        cpu.mem_write(control + 0x232, struct.pack("<H", delay))
        cpu.mem_write(control + 0x2b8, struct.pack("<II", existing, 1234))
        cpu.mem_write(control + 0x1c, bytes([int(loading)]))
        cpu.mem_write(stack, struct.pack("<I", stop))
        cpu.reg_write(UC_X86_REG_ESP, stack)
        cpu.reg_write(UC_X86_REG_EAX, control)
        self.calls = []
        cpu.emu_start(self.profile["timer_start"], stop, count=10000)
        if cpu.reg_read(UC_X86_REG_EIP) != stop:
            raise RuntimeError("Original StartTimer did not complete.")
        identifier, resolution = struct.unpack("<II", cpu.mem_read(control + 0x2b8, 8))
        observed = dict(delay=struct.unpack("<H", cpu.mem_read(control + 0x232, 2))[0],
                        resolution=resolution, timer_id=identifier)
        expected, expected_calls = dict(delay=delay, resolution=1234, timer_id=existing), []
        if not existing and allocated and not loading:
            minimum, maximum = (0, 0) if capability_error else capabilities
            effective = min(delay, maximum) & 0xffff
            resolution = effective // 10
            if resolution < minimum:
                resolution = minimum
                effective = max(effective, resolution) & 0xffff
            expected = dict(delay=effective, resolution=resolution, timer_id=created_id if effective else 0)
            expected_calls = ["timeGetDevCaps"] + (["timeBeginPeriod", "timeSetEvent"] if effective else [])
        calls_passed = [row["api"] for row in self.calls] == expected_calls
        if expected_calls[-1:] == ["timeSetEvent"]:
            calls_passed = calls_passed and self.calls[1]["arguments"] == [expected["resolution"]]
            calls_passed = calls_passed and self.calls[2]["arguments"][:2] == [
                expected["delay"], expected["resolution"]]
        return dict(input=dict(delay=delay, capabilities=capabilities, existing=existing,
                               allocated=allocated, loading=loading, capability_error=capability_error,
                               created_id=created_id), actual=observed, expected=expected,
                    calls=self.calls, passed=observed == expected and calls_passed)


def timer_report(executable, output):
    oracle = OriginalTimer(executable)
    rows = [oracle.start(delay, caps, existing, allocated, loading, error, created)
            for delay in (0, 1, 5, 30, 5000, 65535)
            for caps in ((1, 65535), (16, 65535), (5, 5000), (65535, 65535), (0, 0))
            for existing in (0, 7) for allocated in (False, True) for loading in (False, True)
            for error in (False, True) for created in (0, 42)]
    report = dict(source_sha256=oracle.source_sha256, function=hex(oracle.profile["timer_start"]),
                  boundary="Original StartTimer numeric logic and API arguments; device capabilities, handle state and OS timer registration are substituted.",
                  count=len(rows), passed=sum(row["passed"] for row in rows),
                  records_sha256=hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest(),
                  failures=[row for row in rows if not row["passed"]],
                  examples=[row for row in rows if row["input"]["existing"] == 0
                            and row["input"]["allocated"] and not row["input"]["loading"]][::4][:18])
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({key: value for key, value in report.items() if key not in ("failures", "examples")}))
    if report["failures"]:
        raise RuntimeError("Original StartTimer differed from the independently stated timer formula.")


def configuration_report(executable, output):
    oracle = OriginalConfiguration(executable)
    rows = [oracle.configure(step, delay, exact, threaded)
            for step in (0, 1, 3, 7, 13, 25, 100, 101, 65535, 65536)
            for delay in (0, 5, 30, 5000, 65535, 65536)
            for exact in (False, True) for threaded in (False, True)]
    display = [oracle.display_interval(value) for value in (0, 1, 500, 1000, 10000, 0x7fffffff)]
    report = dict(source_sha256=oracle.source_sha256,
                  boundary="Original configuration field copies and setters; TTimer OS registration bypassed.",
                  configuration_instructions=list(map(hex, oracle.profile["configuration"])),
                  display_transfer_instructions=list(map(hex, oracle.profile["display_transfer"])),
                  count=len(rows), passed=sum(row["passed"] for row in rows),
                  records_sha256=hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest(),
                  failures=[row for row in rows if not row["passed"]],
                  boundary_examples=[row for row in rows if row["input"]["delay"] == 30
                                     and not row["input"]["exact"] and row["input"]["threaded"]],
                  display_intervals=display)
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({key: value for key, value in report.items()
                      if key not in ("failures", "boundary_examples", "display_intervals")}))
    if report["failures"] or any(not row["passed"] for row in display):
        raise RuntimeError("Original configuration differed from independently stated copies.")


def timing_report(executable, output):
    oracle = OriginalTiming(executable)
    count, failures, examples, digest = 0, [], [], hashlib.sha256()
    for step in (1, 3, 7, 13, 25):
        for delay in (5, 30, 5000):
            for progress in (0, 1, 50, 99, 100):
                for elapsed in (0, 1, 2, 5, 10, 30, 60, 100, 5000):
                    for last in (1000, 0xfffffff0):
                        for gap in (0, 1):
                            for exact in (False, True):
                                for reverse in (False, True):
                                    row = oracle.update(progress, step, delay, elapsed, last, gap, exact, reverse)
                                    count += 1
                                    digest.update(json.dumps(row, sort_keys=True).encode())
                                    if not row["passed"]:
                                        failures.append(row)
                                    if len(examples) < 8:
                                        examples.append(row)
    report = dict(source_sha256=oracle.source_sha256, function=hex(oracle.profile["timing"]),
                  boundary="Original UpdateProgress and numeric setter; declared clock/MulDiv and drawing bypass.",
                  count=count, passed=count-len(failures), failed=len(failures),
                  records_sha256=digest.hexdigest(), examples=examples, failures=failures)
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({key: value for key, value in report.items() if key not in ("examples", "failures")}))
    if failures:
        raise RuntimeError("Original timing differed from the independently stated formula.")


def patterns(width, height):
    before = Image.new("RGB", (width, height))
    after = Image.new("RGB", before.size)
    before.putdata([((x * 17 + y * 11) % 256, (x * 3 + y * 19) % 256, (x * 13 + y * 7) % 256)
                    for y in range(height) for x in range(width)])
    after.putdata([((x * 7 + y * 23 + 41) % 256, (x * 29 + y * 5 + 89) % 256,
                    (x * 11 + y * 31 + 173) % 256) for y in range(height) for x in range(width)])
    return before, after


def copy_pixels(before, after, commands, rectangles=None):
    result = before.copy()
    width, height = before.size
    exclusion = None
    region = None
    for command in commands:
        if command["api"] == "ExcludeClipRect":
            handle, *exclusion = command["arguments"]
            if handle != 0x2002000:
                raise ValueError("Unexpected exclusion DC.")
            continue
        if command["api"] == "SelectClipRgn":
            if command["arguments"] == [0x2002000, 0x200b000] and rectangles is not None:
                region = rectangles
                continue
            if command["arguments"] != [0x2002000, 0]:
                raise ValueError("Unexpected clipping handle.")
            exclusion = None
            region = None
            continue
        if command["api"] == "DeleteObject":
            if command["arguments"] not in ([0x200b000], [0x200b004]):
                raise ValueError("Unexpected deleted region handle.")
            continue
        if command["api"] == "CombineRgn":
            if command["arguments"] != [0x200b000, 0x200b000, 0x200b004, 1] or rectangles is None:
                raise ValueError("Unexpected reference region intersection.")
            continue
        if command["api"] == "MulDiv":
            continue
        if command["api"] != "BitBlt":
            raise ValueError("Reference only supports declared SRCCOPY.")
        dest, x, y, w, h, src, sx, sy, operation = command["arguments"]
        if dest != 0x2002000 or src not in (0x2002000, 0x2003000) or operation != 0xcc0020:
            raise ValueError("Unexpected original bitmap or raster operation.")
        source = after if src == 0x2003000 else result.copy()
        left, top = max(0, x, x - sx), max(0, y, y - sy)
        right, bottom = min(width, x + w, x + width - sx), min(height, y + h, y + height - sy)
        if left < right and top < bottom:
            original = result.copy() if exclusion else None
            for l, t, r, b in (region if region is not None else [(left, top, right, bottom)]):
                l, t, r, b = max(left, l), max(top, t), min(right, r), min(bottom, b)
                if l < r and t < b:
                    result.paste(source.crop((sx + l - x, sy + t - y,
                                             sx + r - x, sy + b - y)), (l, t))
            if exclusion:
                l, t, r, b = exclusion
                box = max(0, l), max(0, t), min(width, r), min(height, b)
                if box[0] < box[2] and box[1] < box[3]:
                    result.paste(original.crop(box), box[:2])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--timing-output", type=Path)
    parser.add_argument("--configuration-output", type=Path)
    parser.add_argument("--timer-output", type=Path)
    parser.add_argument("--styles", nargs="+", type=int, choices=tuple(EFFECTS),
                        help="Probe only the selected original style numbers.")
    args = parser.parse_args()
    if not any((args.output, args.timing_output, args.configuration_output, args.timer_output)):
        parser.error("Provide an output path for pixels, timing, configuration or timer capabilities.")
    if args.timer_output:
        timer_report(args.executable, args.timer_output)
    if args.configuration_output:
        configuration_report(args.executable, args.configuration_output)
    if args.timing_output:
        timing_report(args.executable, args.timing_output)
    if not args.output:
        return
    oracle = OriginalEffects(args.executable)
    rows = []
    selected = args.styles or EFFECTS
    for number in selected:
        sizes = ((31, 19), (19, 31), (32, 20), (65, 49), (64, 48), (2, 2))
        if number == 99:
            sizes = ((1, 1), (2, 2), (31, 19), (19, 31), (65, 49), (64, 48), (192, 108))
        percentages = ((0, 1, 10, 25, 33, 49, 50, 51, 66, 75, 90, 99, 100) if number == 99 else
                       (0, 1, 10, 25, 33, 50, 75, 90, 99, 100))
        for size in sizes + (((1, 1),) if 137 <= number <= 149 else ()):
            before, after = patterns(*size)
            for percent in percentages:
                row = oracle.invoke(number, *size, percent, before, after)
                row["sha256"] = (row["native_pixel_sha256"] if number == 119 else
                                 hashlib.sha256(copy_pixels(before, after, row["calls"],
                                                           row.get("rectangles")).tobytes()).hexdigest())
                rows.append(row)
    # Exercise every byte-valued source/destination pair, including negative
    # channel differences, through the original loop. Keep only compact hashes.
    fade_channels = []
    for percent in ((1, 10, 25, 33, 50, 75, 90, 99) if 119 in selected else ()):
        digest = hashlib.sha256()
        weight = None
        for half in (0, 1):
            before = Image.new("RGB", (256, 128))
            after = Image.new("RGB", before.size)
            before.putdata([(a, 255-a, (a*17) % 256)
                            for a in range(half*128, (half+1)*128) for b in range(256)])
            after.putdata([(b, 255-b, (b*31) % 256)
                           for a in range(half*128, (half+1)*128) for b in range(256)])
            row = oracle.invoke(119, 256, 128, percent, before, after)
            weight = next(call["result"] for call in row["calls"]
                          if call["api"] == "MulDiv" and call["arguments"] == [256, percent, 100])
            digest.update(oracle.last_fade_pixels)
        fade_channels.append(dict(progress=percent, weight=weight, sha256=digest.hexdigest()))
    report = dict(source_sha256=oracle.source_sha256,
                  reference="Original TPicShow instructions and independently clipped SRCCOPY, not Windows GUI/GDI.",
                  substitutions=["TBitmap canvas and HDC identity", "Win32 MulDiv nearest integer",
                                 "BitBlt SRCCOPY including overlapping self-copy",
                                 "ExcludeClipRect and resetting SelectClipRgn",
                                 "Delphi exception-chain storage; no exception injected",
                                 "Region object lifecycle and AddRect argument collection; no CreateRegion/GDI internals",
                                 "CombineRgn RGN_AND as positive-area pairwise rectangle intersections",
                                 "TBitmap bottom-up 32-bit BGRX scanlines for actual original Fade arithmetic"],
                  progress="Integer percent; UpdateDisplay endpoints 0/100 reconstructed from its verified branches.",
                  quantization_instructions=list(map(hex, oracle.profile["quantization"])), records=rows,
                  region_methods=list(map(hex, oracle.profile["region_methods"])),
                  fade_channels=fade_channels)
    args.output.write_text(json.dumps(report, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(json.dumps(dict(records=len(rows), output=str(args.output),
                          sha256=hashlib.sha256(args.output.read_bytes()).hexdigest())))


if __name__ == "__main__":
    main()
