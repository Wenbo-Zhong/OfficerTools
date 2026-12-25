"""D8–D10 unsigned 16-bit window model, verified on original BMP exports.

This is a black-box model, not a claim about the original instruction order.
Keep the previously verified signed/low-depth fixed-point path separate.
"""
from dataclasses import dataclass
import math
import struct

from PIL import Image

from .dicom_display import select


@dataclass(frozen=True)
class Parameters:
    slope: float
    intercept: float


def validate(ds, job):
    from .dicom_original import unsupported
    if str(ds.PhotometricInterpretation) not in ("MONOCHROME1", "MONOCHROME2"):
        unsupported("无符号全 16 位路径仅核实 MONOCHROME1/2 灰度")
    for key in ("PresentationLUTSequence", "SharedFunctionalGroupsSequence"):
        if ds.get(key):
            unsupported(key + " 的无符号路径尚未核实")
    if str(ds.get("PresentationLUTShape", "IDENTITY")) not in ("IDENTITY", "INVERSE"):
        unsupported("此 PresentationLUTShape 尚未核实")
    if str(ds.get("VOILUTFunction", "LINEAR")).upper() != "LINEAR":
        unsupported("其他窗宽函数的原版处理尚未核实")
    if ds.get("PixelPresentation", "MONOCHROME") != "MONOCHROME":
        unsupported("补充调色板的原版处理尚未核实")
    slope = select(ds, "RescaleSlope", 0) if "RescaleSlope" in ds else 1.
    intercept = select(ds, "RescaleIntercept", 0) if "RescaleIntercept" in ds else 0.
    if not math.isfinite(slope) or slope <= 0 or not math.isfinite(intercept):
        unsupported("仅核实有限的正斜率与有限截距")
    if not -2147483648 <= intercept <= 2147483647:
        unsupported("截距超出原版 32 位整数范围")
    if job.flag("show-overlays"):
        unsupported("原版覆盖层合成尚未核实，请关闭显示覆盖层")
    return Parameters(slope, intercept)


def grayscale(ds, data, size, job, parameters):
    from .dicom_original import unsupported
    values = [value for value, in struct.iter_unpack("<H" if ds.is_little_endian else ">H", data)]
    mode = job.opt("voi-mode", "auto")
    if mode not in ("auto", "window", "range"):
        unsupported("显示方式需为 auto、window 或 range")
    preset = job.number("voi-preset", 1)
    if not math.isfinite(preset) or preset < 1 or not preset.is_integer():
        raise ValueError("DICOM 显示预设序号必须为正整数。")
    width = job.number("window-width", 0)
    if not math.isfinite(width) or width < 0:
        raise ValueError("手动窗宽必须大于 0，或填 0 使用文件设置。")
    if width:
        # New evidence covers top-level file windows, not manual overrides.
        unsupported("全 16 位无符号路径的手填窗口尚未核实，请使用文件窗口或自动范围")
    if mode == "window" or (mode == "auto" and "WindowWidth" in ds):
        width = select(ds, "WindowWidth", int(preset) - 1)
        center = select(ds, "WindowCenter", int(preset) - 1)
    else:
        if int(ds.get("NumberOfFrames", 1)) != 1:
            unsupported("多帧自动范围尚未核实，请使用顶层文件窗口")
        if ds.get("PerFrameFunctionalGroupsSequence"):
            unsupported("没有顶层窗口的逐帧参数尚未核实")
        if not parameters.slope.is_integer() or not parameters.intercept.is_integer():
            unsupported("非整数斜率或截距的自动范围尚未核实，请使用文件窗口")
        # Padding is included. D1/D9 use the integer half of modality range.
        lower = min(values) * parameters.slope + parameters.intercept
        upper = max(values) * parameters.slope + parameters.intercept
        width, center = upper - lower, lower + math.floor((upper - lower) / 2)
    if (not math.isfinite(center) or not math.isfinite(width)
            or not 0 <= width <= 2147483647 or not -2147483648 <= center <= 2147483647):
        unsupported("窗宽窗位需为原版 32 位范围内的有限数值")
    midpoint = round(round(center) / parameters.slope - parameters.intercept)
    half = math.floor(round(width) / parameters.slope / 2)
    if half <= 0:
        unsupported("全 16 位无符号路径的有效半窗宽为零，尚未核实")
    gain = struct.unpack("<f", struct.pack("<f", 255 / (2 * half)))[0]
    pixels = bytes(math.trunc(max(0., min(255., (value - midpoint + half) * gain)))
                   for value in values)
    return Image.frombytes("L", size, pixels)
