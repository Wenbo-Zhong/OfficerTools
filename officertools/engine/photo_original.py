"""P05–P09: original visual comparison on verified decoded RGB pixels.

The x86 evidence does not cover decoding or the >200 resize path. Reject those
inputs in this profile rather than silently inventing an original thumbnail.
"""
from dataclasses import dataclass

from PIL import Image


@dataclass(frozen=True)
class PixelSignature:
    size: tuple
    luma: bytes


def rgb_signature(image):
    rgb = image.convert("RGB")
    return PixelSignature(rgb.size, bytes(
        (21 * r + 71 * g + 8 * b) // 100 for r, g, b in rgb.getdata()))


def signature(path, checkpoint=lambda: None):
    checkpoint()
    with Image.open(path) as source:
        if getattr(source, "n_frames", 1) != 1:
            raise ValueError("原版评分的多帧解码尚未核实，请使用安全筛选")
        if max(source.size) > 200:
            raise ValueError("原版大于 200 像素的缩放尚未核实，请使用安全筛选")
        if source.getexif().get(274, 1) != 1:
            raise ValueError("原版 EXIF 朝向处理尚未核实，请使用安全筛选")
        if "transparency" in source.info or source.mode not in ("RGB", "L"):
            raise ValueError("原版透明度、调色板及其他色彩解码尚未核实，请使用安全筛选")
        if source.info.get("icc_profile"):
            raise ValueError("原版 ICC 色彩转换尚未核实，请使用安全筛选")
        return rgb_signature(source)


def similarity(first, second):
    """Return the unrounded percentage; unequal pixel grids cannot be compared."""
    if first.size != second.size:
        return None
    error = sum(abs(a - b) for a, b in zip(first.luma, second.luma))
    return 100. * (1. - error / (255 * len(first.luma)))
