"""PdfDeskew's bounded estimation image: resize, grayscale and edge filtering.

Arithmetic was checked against the acquired original instructions; this does
not implement original rotation interpolation or PDF encoding.
"""
from fractions import Fraction
from functools import lru_cache
import math

import numpy as np
from PIL import Image, ImageChops

from .scan_geometry import _extended


_EPSILON = Fraction(0xdbe6fecebdedd5bf, 1 << 63) / (1 << 34)

def visible_image(image):
    """Estimate and crop visible content against the same white scan backdrop."""
    if image.mode == "P" and "transparency" in image.info:
        image = image.convert("RGBA")
    if image.mode in ("RGBA", "LA"):
        background = Image.new("RGB", image.size, "white")
        background.paste(image.convert("RGB"), mask=image.getchannel("A"))
        return background
    return image.convert("RGB")


def resize_sample(image, size, check=lambda: None):
    """Original 0x552c7c: inclusive means when shrinking, 17-bit interpolation."""
    width, height = image.size
    out_width, out_height = size
    if min(out_width, out_height) < 1:
        raise ValueError("估角图像的尺寸必须大于零。")
    image = image.convert("RGB")
    if size == image.size:
        return image
    xr, yr = Fraction(float(Fraction(out_width, width))), Fraction(float(Fraction(out_height, height)))

    def axis(length, output, ratio, horizontal):
        starts, ends, weights = [], [], []
        for index in range(output):
            coordinate = _extended(Fraction(index)/ratio)
            start = math.trunc(float(coordinate)) if output > length or horizontal else int(coordinate)
            starts.append(start)
            if output > length:
                coordinate = Fraction(float(coordinate))
                weights.append(math.trunc(float(_extended((coordinate-start)*131072))))
            else:
                end = _extended(Fraction(min(index+1, output-1))/ratio)
                ends.append(int(_extended(end+_EPSILON)) if horizontal else int(end))
        return np.asarray(starts), np.asarray(ends), np.asarray(weights)

    xs, xe, xweights = axis(width, out_width, xr, True)
    ys, ye, yweights = axis(height, out_height, yr, False)
    pixels = np.asarray(image)
    horizontal = np.empty((height, out_width, 3), dtype="uint8")
    # Bound temporary integral storage independently of the source page area.
    for top in range(0, height, 32):
        check()
        chunk = pixels[top:top+32].astype("int64")
        if out_width > width:
            base = chunk[:, xs]
            horizontal[top:top+32] = base+(
                (chunk[:, np.minimum(xs+1, width-1)]-base)*xweights[None, :, None])//131072
        else:
            sums = np.pad(chunk.cumsum(axis=1), ((0, 0), (1, 0), (0, 0)))
            horizontal[top:top+32] = (sums[:, xe+1]-sums[:, xs])//(xe-xs+1)[None, :, None]
    check()
    if out_height > height:
        base = horizontal[ys].astype("int64")
        following = horizontal[np.minimum(ys+1, height-1)].astype("int64")
        output = base+((following-base)*yweights[:, None, None])//131072
    else:
        sums = np.pad(horizontal.cumsum(axis=0), ((1, 0), (0, 0), (0, 0)))
        output = (sums[ye+1]-sums[ys])//(ye-ys+1)[:, None, None]
    return Image.fromarray(output.astype("uint8"), "RGB")


def _float32(value):
    """Round directly from an x87 rational, including binary32 subnormals."""
    if not value:
        return np.float32(0)
    negative, value = value < 0, abs(value)
    n, d = value.numerator, value.denominator
    exponent = n.bit_length()-d.bit_length()
    if (n < d << exponent if exponent >= 0 else n << -exponent < d):
        exponent -= 1
    shift = min(149, 23-exponent)
    n, d = (n << shift, d) if shift >= 0 else (n, d << -shift)
    rounded, remainder = divmod(n, d)
    if 2*remainder > d or (2*remainder == d and rounded % 2):
        rounded += 1
    result = math.ldexp(float(rounded), -shift)
    return np.float32(-result if negative else result)


@lru_cache(maxsize=32768)
def _precise_step(value, factor, previous):
    result = _extended(Fraction(value)*Fraction(factor))
    if previous is not None:
        result = _extended(result+_extended(Fraction(previous)*Fraction(.9)))
    return _float32(result)


def _step(values, factor, previous=None):
    estimate = values.astype("float64")*factor
    if previous is not None:
        estimate += previous.astype("float64")*.9
    result = estimate.astype("float32")
    direction = np.where(estimate >= result, np.float32(np.inf), np.float32(-np.inf))
    neighbor = np.nextafter(result, direction)
    midpoint = (result.astype("float64")+neighbor.astype("float64"))/2
    # Binary64 can land on a binary32 midpoint before the x87 value is stored.
    uncertain = np.abs(estimate-midpoint) <= 8*np.abs(np.spacing(estimate))
    for column in np.flatnonzero(uncertain):
        result[column] = _precise_step(float(values[column]), factor,
                                       None if previous is None else float(previous[column]))
    return result


def _smooth_axis(source, axis, check):
    a = float(_extended(_extended(Fraction(1)-Fraction(.9))/
                        _extended(Fraction(1)+Fraction(.9))))
    b = float(_extended(Fraction(.9)*Fraction(a)))
    values = np.moveaxis(source, axis, 0)
    forward, backward = np.empty_like(values), np.empty_like(values)
    forward[0], backward[-1] = _step(values[0], a), _step(values[-1], b)
    for index in range(1, len(values)):
        check()
        forward[index] = _step(values[index], a, forward[index-1])
    for index in range(len(values)-2, -1, -1):
        check()
        backward[index] = _step(values[index], b, backward[index+1])
    forward[:-1] = (forward[:-1].astype("float64")+backward[1:].astype("float64")).astype("float32")
    return np.moveaxis(forward, 0, axis)


def _box_sum(values):
    height, width = values.shape
    padded = np.pad(values.astype("float64"), 3)
    integral = np.pad(padded.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    return (integral[7:7+height, 7:7+width]-integral[:height, 7:7+width]
            -integral[7:7+height, :width]+integral[:height, :width])


def filter_sample(image, check=lambda: None):
    """0x55225c defaults, for the original estimator's at-most-500-pixel width."""
    if image.width > 500:
        raise ValueError("原版估角样本宽度不得超过 500 像素。")
    pixels = np.asarray(image.convert("RGB"), dtype="int32")
    gray = ((pixels[:, :, 0]*21+pixels[:, :, 1]*71+pixels[:, :, 2]*8)//100).astype("float32")
    source = np.pad(gray, 27, mode="wrap")
    smooth = _smooth_axis(_smooth_axis(source, 0, check), 1, check)
    mask = smooth > source
    mask[:25] = mask[-25:] = False
    mask[:, :25] = mask[:, -25:] = False
    down, right, up, left = (np.roll(mask, -1, 0), np.roll(mask, -1, 1),
                             np.roll(mask, 1, 0), np.roll(mask, 1, 1))
    vertical = np.roll(smooth, -1, 0).astype("float64")-np.roll(smooth, 1, 0).astype("float64")
    horizontal = np.roll(smooth, -1, 1).astype("float64")-np.roll(smooth, 1, 1).astype("float64")
    boundary = np.select((~down, ~right, ~up, ~left),
                         (vertical > 0, horizontal > 0, vertical < 0, horizontal < 0),
                         default=False) & mask
    counts = _box_sum(mask)
    foreground, background = _box_sum(smooth*mask), _box_sum(smooth*~mask)
    foreground = np.divide(foreground, counts, out=np.zeros_like(foreground), where=counts != 0)
    background = np.divide(background, 49-counts, out=np.zeros_like(background), where=counts != 49)
    magnitude = np.where(boundary, background-foreground, 0).astype("float32")
    # The .99 percentile counts the cyclic margin in its target area, but omits
    # 25 edge pixels from samples. At width <=500 it always exhausts all bins.
    # Thus high=min-(max-min+1)/256; each nonzero value above low is its own seed.
    low = (float(magnitude.min())-(float(magnitude.max())-float(magnitude.min())+1)/256)/2
    result = np.where((magnitude != 0) & (magnitude > low), 0, 255).astype("uint8")[27:-27, 27:-27]
    result[:, 0], result[-1, :] = 255, 255
    check()
    return Image.fromarray(result, "L")


def prepare_sample(image, trim=True, check=lambda: None):
    rgb = image.convert("RGB")
    if trim:
        mask = rgb.point(lambda value: 255 if value < 245 else 0)
        r, g, b = mask.split()
        bounds = ImageChops.lighter(ImageChops.lighter(r, g), b).getbbox()
        if bounds is None:
            return Image.new("L", (1, 1), 255)
        rgb = rgb.crop(bounds)
    # 0x5527e0 resizes to the requested width even for a smaller source.
    size = 500, max(1, rgb.height*500//rgb.width)
    return filter_sample(resize_sample(rgb, size, check), check)
