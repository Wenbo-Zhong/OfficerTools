"""Original RGB/L scan rotation, independent of estimation and PDF encoding."""
from decimal import Context, Decimal, localcontext
from fractions import Fraction
import math

import numpy as np
from PIL import Image

from . import scan_arithmetic as arithmetic
from .scan_geometry import PI_EXTENDED, SMALL_ANGLE, _extended


def _rotation_components(radians):
    """Round sine and cosine of the stored binary64 angle consistently.

    Platform libm results can differ by one ulp, enough to move a bicubic
    sample across an integer. On [-pi/2, pi/2] the first omitted terms of
    these series are below 1e-72. Compute them once per image.
    """
    with localcontext(Context(prec=64)):
        angle = Decimal.from_float(radians)
        square = -angle*angle
        cosine = cos_term = Decimal(1)
        sine = sin_term = angle
        for n in range(2, 62, 2):
            cos_term *= square/(n*(n-1))
            sin_term *= square/(n*(n+1))
            cosine += cos_term
            sine += sin_term
        return float(cosine), float(sine)


def _weights(t):
    a = arithmetic
    return tuple(a.store(value) for value in (
        a.mul(a.mul(-t, a.sub(1, t)), a.sub(1, t)),
        a.add(a.sub(1, a.mul(a.mul(2, t), t)), a.mul(a.mul(t, t), t)),
        a.mul(a.sub(a.add(1, t), a.mul(t, t)), t),
        a.mul(a.mul(t, t), a.sub(t, 1))))


def rotate_scan(image, angle, resample=Image.Resampling.BICUBIC, check=lambda: None,
                fill=(255, 255, 255)):
    """0x55766c/0x556c54/0x556e28, with bounded working strips.

    Fast follows original dispatch: RGB three-shear, native gray point sampling.
    All native gray/palette options use 0x558370's truncated coordinates;
    the original only dispatches interpolation selectors for RGB bitmaps.
    RGBA smooth rotation uses the original RGB and separate alpha kernels in
    one coordinate walk. Native LA channels use the gray point sampler.
    Packed bilevel uses its independent original coordinate kernel.
    RGB/RGBA nearest retain their existing Pillow paths.
    Quarter turns use the dedicated exact pixel permutation.
    """
    angle = float(angle)
    if not math.isfinite(angle) or abs(angle) > 90:
        raise ValueError("扫描旋转角度须为 -90～90°。")
    if resample == "fast":
        if image.mode not in ("RGB", "L", "RGBA", "LA", "1", "P"):
            raise ValueError("原版快速旋转仅支持 RGB、灰度、黑白或调色板扫描图片（含透明通道）。")
        if image.mode in ("RGB", "RGBA"):
            from .scan_shear import rotate_crop_scan
            return rotate_crop_scan(image, angle, check=check, fill=fill)
        resample = Image.Resampling.NEAREST
    if resample not in (Image.Resampling.NEAREST, Image.Resampling.BILINEAR, Image.Resampling.BICUBIC):
        raise ValueError("请选择有效的旋转插值方式。")
    check()
    if abs(angle) <= SMALL_ANGLE:
        return image.copy()
    if image.mode == "1":
        from .scan_bilevel import rotate_bilevel
        return rotate_bilevel(image, angle, check=check, fill=fill)
    nearest = image.mode in ("L", "LA", "P") or resample == Image.Resampling.NEAREST
    if (image.mode not in ("RGB", "L", "RGBA", "LA", "P") or (nearest and image.mode in ("RGB", "RGBA"))
            or abs(angle) == 90):
        color = ((*fill, 0) if image.mode == "RGBA" else
                 (fill[0], 0) if image.mode == "LA" else
                 fill[0] if image.mode in ("L", "P") else fill)
        return image.rotate(angle, resample, expand=True, fillcolor=color)
    if nearest:
        # Native 0x5a89ac writes the low byte of the packed RGB background,
        # directly as an intensity or palette index, without color matching.
        fill = (fill[0], 0) if image.mode == "LA" else (fill[0],)
    elif image.mode == "RGBA":
        fill = (*fill, 0)
    radians = float(_extended(_extended(Fraction(abs(angle))*PI_EXTENDED)/180))
    if angle < 0:
        radians = -radians
    c, s = _rotation_components(radians)
    w, h = image.size
    # Original adds three white pixels on each edge, rotates pixel centers,
    # rounds the expanded dimensions to nearest/even, then removes six pixels.
    width = round(abs((w+5)*c)+abs((h+5)*s))
    height = round(abs((w+5)*s)+abs((h+5)*c))
    if min(width, height) <= 6:
        raise ValueError("原版旋转后的扫描尺寸小于一个像素。")
    channels = len(fill)
    rgb = np.empty((h+6, w+6, channels), dtype="uint8")
    rgb[:] = fill
    pixels = np.asarray(image)
    rgb[3:-3, 3:-3] = pixels[:, :, None] if pixels.ndim == 2 else pixels
    output = np.empty((height-6, width-6, channels), dtype="uint8")
    a = arithmetic
    x = np.arange(3, width-3)-(width-1)/2
    coordinate = a.trunc if nearest else a.store
    xp = coordinate(a.add(a.mul(x, c), (w+5)/2))
    yp = coordinate(a.add(a.mul(x, s), (h+5)/2))
    strip = max(1, min(32, 32768//(width-6)))
    for top in range(3, height-3, strip):
        check()
        bottom = min(height-3, top+strip)
        y = np.arange(top, bottom)-(height-1)/2
        xx = a.store(a.sub(xp[None, :], coordinate(a.mul(y, s))[:, None]))
        yy = a.store(a.add(yp[None, :], coordinate(a.mul(y, c))[:, None]))
        xi, yi = np.trunc(xx).astype("int64"), np.trunc(yy).astype("int64")
        xf, yf = ((xx-np.floor(xx), yy-np.floor(yy)) if resample == Image.Resampling.BILINEAR
                  else (xx-xi, yy-yi))

        def get(dx, dy):
            ix, iy = xi+dx, yi+dy
            valid = (ix >= 0) & (ix < w+6) & (iy >= 0) & (iy < h+6)
            result = np.empty((*xi.shape, channels), dtype="float64")
            result[:] = fill
            result[valid] = rgb[iy[valid], ix[valid]]
            return result

        if nearest:
            values = get(0, 0)
        elif resample == Image.Resampling.BILINEAR:
            upper, lower = get(0, 0), get(0, 1)
            upper = a.store(a.add(upper, a.mul(get(1, 0)-upper, xf[:, :, None])))
            lower = a.store(a.add(lower, a.mul(get(1, 1)-lower, xf[:, :, None])))
            values = a.trunc(a.add(upper, a.mul(a.sub(lower, upper), yf[:, :, None])))
        else:
            wx, wy = _weights(xf), _weights(yf)
            rows = []
            for row in range(4):
                value = a.mul(get(-1, row-1), wx[0][:, :, None])
                for column in range(1, 4):
                    value = a.add(value, a.mul(get(column-1, row-1), wx[column][:, :, None]))
                rows.append(a.store(value))
            result = a.mul(rows[0], wy[0][:, :, None])
            for row in range(1, 4):
                result = a.add(result, a.mul(rows[row], wy[row][:, :, None]))
            # Original reflects negative integer results before limiting 255.
            values = np.minimum(255, np.abs(np.trunc(a.store(result))))
        output[top-3:bottom-3] = values.astype("uint8")
    check()
    result = Image.fromarray(output[:, :, 0] if channels == 1 else output, image.mode)
    if image.mode == "P":
        if image.palette:
            result.putpalette(image.palette)
        result.info = image.info.copy()
    return result
