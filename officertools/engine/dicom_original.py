"""Opt-in DCM2JPG 11/02 grayscale rules verified against original BMP exports.

The standard DICOM display path remains in dicom_display. This profile covers
signed/low-depth fixed-point grayscale and the separately verified D8–D10
unsigned full-depth window model. Other transforms need original evidence.
"""
import math
import struct

from PIL import Image

from .dicom_display import select
from .dicom_pixels import pixel_key


def unsupported(reason):
    raise ValueError("原版灰度兼容：" + reason + "。请改选 standard 标准显示。")


def validate(ds, job):
    if (pixel_key(ds) != "PixelData" or int(ds.BitsAllocated) != 16
            or int(ds.SamplesPerPixel) != 1):
        unsupported("已核实范围为 16 位容器的整数灰度")
    if ds.file_meta.TransferSyntaxUID.is_compressed:
        unsupported("压缩输入的原版显示尚未核实")
    stored = int(ds.BitsStored)
    if stored == 16 and int(ds.HighBit) == 15 and int(ds.PixelRepresentation) == 0:
        from .dicom_original_unsigned import validate as validate_unsigned
        return validate_unsigned(ds, job)
    if (str(ds.PhotometricInterpretation) != "MONOCHROME2"
            or int(ds.get("NumberOfFrames", 1)) != 1):
        unsupported("有符号及低位深路径仅核实单帧 MONOCHROME2")
    if (int(ds.HighBit) != stored - 1
            or (int(ds.PixelRepresentation) == 1 and stored != 16)
            or (int(ds.PixelRepresentation) == 0 and stored > 15)):
        unsupported("需要完整有符号 16 位，或低位对齐且有效位不超过 15 的无符号像素")
    for key in ("ModalityLUTSequence", "VOILUTSequence", "PresentationLUTSequence",
                "PerFrameFunctionalGroupsSequence", "SharedFunctionalGroupsSequence"):
        if ds.get(key):
            unsupported(key + " 的原版处理尚未核实")
    if ds.get("PixelPresentation", "MONOCHROME") != "MONOCHROME":
        unsupported("补充调色板的原版处理尚未核实")
    if (str(ds.get("PresentationLUTShape", "IDENTITY")) != "IDENTITY"
            or str(ds.get("VOILUTFunction", "LINEAR")).upper() != "LINEAR"):
        unsupported("灰度反转或其他窗宽函数的原版处理尚未核实")
    slope = select(ds, "RescaleSlope", 0) if "RescaleSlope" in ds else 1
    intercept = select(ds, "RescaleIntercept", 0) if "RescaleIntercept" in ds else 0
    if slope != 1 or not float(intercept).is_integer():
        unsupported("目前只核实斜率 1 和整数截距")
    if not -2147483648 <= intercept <= 2147483647:
        unsupported("截距超出原版 32 位整数范围")
    if job.flag("show-overlays"):
        unsupported("原版覆盖层合成尚未核实，请关闭显示覆盖层")
    return int(intercept)


def dimensions(cols, rows, scale):
    if not float(scale).is_integer():
        unsupported("兼容模式需要整数百分比，小数百分比尚未核实")
    # Pascal Single multiplication precedes Delphi's ties-to-even Round.
    single = lambda value: struct.unpack("<f", struct.pack("<f", value))[0]
    ratio = single(scale / 100)
    size = tuple(round(single(value * ratio)) for value in (cols, rows))
    if size != (cols, rows) and min(size) < 2:
        unsupported("原版定点缩放的宽和高均需至少为 2 像素")
    return size


def grayscale(ds, data, size, job, intercept):
    if not isinstance(intercept, int):
        from .dicom_original_unsigned import grayscale as unsigned_grayscale
        return unsigned_grayscale(ds, data, size, job, intercept)
    # The original reads signed containers, without masking unused bits.
    # Explicitly reject nonzero unused bits instead of silently stripping them.
    values = [value for value, in struct.iter_unpack("<h" if ds.is_little_endian else ">h", data)]
    if int(ds.PixelRepresentation) == 0:
        maximum = (1 << int(ds.BitsStored)) - 1
        if any(value < 0 or value > maximum for value in values):
            unsupported("原始容器的闲置位非零，其原版处理尚未核实")
    mode = job.opt("voi-mode", "auto")
    if mode not in ("auto", "window", "range"):
        unsupported("显示方式需为 auto、window 或 range，查找表不能使用此兼容模式")
    preset = job.number("voi-preset", 1)
    if not math.isfinite(preset) or preset < 1 or not float(preset).is_integer():
        raise ValueError("DICOM 显示预设序号必须为正整数。")
    width = job.number("window-width", 0)
    if not math.isfinite(width) or width < 0:
        raise ValueError("手动窗宽必须大于 0，或填 0 使用文件设置。")
    if width:
        center = job.number("window-center", 0)
    elif mode == "window" or (mode == "auto" and ds.get("WindowWidth")):
        width = select(ds, "WindowWidth", int(preset) - 1)
        center = select(ds, "WindowCenter", int(preset) - 1)
    else:
        # DCM2JPG includes padding in the range and uses integer half-width.
        lower, upper = min(values) + intercept, max(values) + intercept
        width, center = upper - lower, lower + ((upper - lower) >> 1)
    if not math.isfinite(center) or width < 0:
        raise ValueError("DICOM 窗宽窗位必须为有限数值且窗宽不能为负。")
    if not (0 <= width <= 2147483647 and -2147483648 <= center <= 2147483647):
        unsupported("窗宽窗位超出原版 32 位整数范围")
    width, center = round(width), round(center)
    buffer_center, half = center - intercept, width // 2
    lower, upper = buffer_center - half, buffer_center + half
    span = upper - lower
    coefficient = math.trunc((1024 / span) * 255) if span else 0
    if coefficient:
        pixels = bytes(0 if value < lower else 255 if value > upper else
                       ((value - lower) * coefficient) >> 10 for value in values)
    elif width > 1024:
        pixels = bytes([128]) * len(values)
    else:
        # The zero-span branch compares the raw value to the display center.
        pixels = bytes(0 if value < center else 255 for value in values)
    return Image.frombytes("L", size, pixels)


def resize(image, size, job):
    """Source endpoint mapping and four 15-bit weights, including edge rules."""
    if image.size == size:
        return image
    if image.mode != "L" or min(size) < 2:
        unsupported("原版定点缩放需要灰度图且宽高至少为 2 像素")
    src_width, src_height = image.size
    width, height = size
    x_step = ((src_width - 1) << 15) // (width - 1)
    y_step = ((src_height - 1) << 15) // (height - 1)
    columns = [((x * x_step) >> 15, (x * x_step) & 0x7fff) for x in range(width)]
    source = image.tobytes()
    result = bytearray(width * height)
    for y in range(height):
        if y % 64 == 0:
            job.checkpoint(y * 100 / height, "原版定点缩放，第 {} / {} 行".format(y + 1, height))
        position = y * y_step
        top = src_width * (position >> 15)
        # This is deliberately shr 16, not shr 15: original BMPs verify it.
        bottom = src_width * ((position >> 15) + 1) if (position >> 16) < src_height - 1 else top
        fraction = position & 0x7fff
        inverse = 0x8000 - fraction
        for x, (column, weight) in enumerate(columns):
            left_top, left_bottom = top + column, bottom + column
            if left_bottom + 2 > len(source) or left_top < 0:
                continue
            w2, w4 = (weight * inverse) >> 15, (weight * fraction) >> 15
            w1, w3 = inverse - w2, fraction - w4
            result[y * width + x] = (
                source[left_top] * w1 + source[left_top + 1] * w2
                + source[left_bottom] * w3 + source[left_bottom + 1] * w4) >> 15
    return Image.frombytes("L", size, bytes(result))
