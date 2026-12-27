"""OfficeBox visual comparison of decoded, opaque RGB and grayscale pixels."""
from dataclasses import dataclass
from fractions import Fraction

from PIL import Image, ImageChops


_SIDE = 200
_STEP = Fraction(0.001)


@dataclass(frozen=True)
class PixelSignature:
    size: tuple
    luma: bytes


def _indices(length):
    # 58255C stores the ratio as binary64, multiplies it in x87 extended
    # precision and truncates. A second binary64 rounding changes edge pixels.
    numerator, denominator = (length / _SIDE).as_integer_ratio()
    return [i * numerator // denominator for i in range(_SIDE)]


def _sample(image, checkpoint):
    if max(image.size) <= _SIDE:
        return image
    xs = _indices(image.width)
    pixels = image.load()
    sampled = []
    for y in _indices(image.height):
        checkpoint()
        sampled.extend(pixels[x, y] for x in xs)
    result = Image.new(image.mode, (_SIDE, _SIDE))
    result.putdata(sampled)
    return result


def rgb_signature(image, checkpoint=lambda: None):
    sampled = _sample(image, checkpoint)
    if sampled.mode == "L":
        return PixelSignature(sampled.size, sampled.tobytes())
    rgb = sampled.convert("RGB")
    return PixelSignature(rgb.size, bytes(
        (21 * r + 71 * g + 8 * b) // 100 for r, g, b in rgb.getdata()))


def display_signature(frame):
    """Advisory score only, for an already oriented and colour-managed frame."""
    # Sampling selects whole pixels. Composite only those on white instead of
    # allocating another full-size preview, especially for multipage TIFF.
    sample = _sample(frame, lambda: None)
    flat = Image.new("RGB", sample.size, "white")
    flat.paste(sample, mask=sample.getchannel("A"))
    return rgb_signature(flat)


def signature(path, checkpoint=lambda: None):
    checkpoint()
    with Image.open(path) as source:
        if getattr(source, "n_frames", 1) != 1:
            raise ValueError("原版评分的多帧解码尚未核实，请使用安全筛选")
        if source.getexif().get(274, 1) != 1:
            raise ValueError("原版 EXIF 朝向处理尚未核实，请使用安全筛选")
        if "transparency" in source.info or source.mode not in ("RGB", "L"):
            raise ValueError("原版透明度、调色板及其他色彩解码尚未核实，请使用安全筛选")
        if source.info.get("icc_profile"):
            raise ValueError("原版 ICC 色彩转换尚未核实，请使用安全筛选")
        return rgb_signature(source, checkpoint)


def _similarity_ratio(first, second):
    if first.size != second.size:
        return None
    # Full thumbnails can account for most comparisons in a large folder.
    # Compute their absolute differences in Pillow without copying the inputs.
    a, b = (Image.frombuffer("L", s.size, s.luma, "raw", "L", 0, 1)
            for s in (first, second))
    error = sum(i * count for i, count in enumerate(ImageChops.difference(a, b).histogram()))
    return 1. - error / (255 * len(first.luma))


def similarity(first, second):
    """Raw percentage for the P09 reference tests."""
    ratio = _similarity_ratio(first, second)
    return None if ratio is None else 100. * ratio


def _round_percentage(ratio):
    # 436690 divides by the stored double 0.001 before FISTP. For example,
    # binary64 0.9495 / 0.001 is just below 949.5 in extended precision.
    return round(Fraction(ratio) / _STEP) * 0.001 * 100


def comparison_score(first, second):
    """Percentage used by the threshold control, after the 15-digit conversion."""
    ratio = _similarity_ratio(first, second)
    return None if ratio is None else _round_percentage(float(format(ratio, ".15g")))
