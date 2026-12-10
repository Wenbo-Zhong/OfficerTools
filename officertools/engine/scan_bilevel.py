"""Original packed black/white scan rotation, independent of color sampling."""
from fractions import Fraction
import math

import numpy as np
from PIL import Image

from . import scan_arithmetic as arithmetic
from .scan_geometry import _extended


# Original 0x5490d8 x87 constant, before the binary64 radian store.
DEGREES_PER_RADIAN = Fraction(0xe52ee0d31e0fbdc3, 1 << 58)


def rotate_bilevel(image, angle, check=lambda: None, fill=(255, 255, 255)):
    """0x5489d0: four-decimal trig, then separately truncated coordinates."""
    if abs(angle) == 90:
        return image.transpose(Image.Transpose.ROTATE_90 if angle > 0 else Image.Transpose.ROTATE_270)
    radians = float(_extended(Fraction(abs(angle))/DEGREES_PER_RADIAN))
    if angle > 0:
        radians = -radians
    c = int(_extended(Fraction(math.cos(radians))*10000))/10000
    s = math.copysign(int(_extended(Fraction(abs(math.sin(radians)))*10000))/10000, radians)
    width, height = image.size

    def extent(first, second):
        return int(_extended(_extended(Fraction(first)*Fraction(abs(c)))+
                             _extended(Fraction(second)*Fraction(abs(s)))))

    out_width, out_height = extent(width, height), extent(height, width)
    if min(out_width, out_height) < 1:
        raise ValueError("原版黑白旋转后的扫描尺寸小于一个像素。")
    # Original color-to-bit dispatch sets white only when all RGB channels are
    # nonzero. Preserve that rule, including deliberately chosen colored fills.
    white = all(fill)
    output = Image.new("1", (out_width, out_height), white)
    source = np.asarray(image)
    a = arithmetic
    x = np.arange(out_width)-(out_width/2-.5)
    columns_x = a.trunc(a.mul(x, c)).astype("int64")
    columns_y = a.trunc(a.mul(x, -s)).astype("int64")
    strip = max(1, min(32, 32768//out_width))
    for top in range(0, out_height, strip):
        check()
        bottom = min(out_height, top+strip)
        y = np.arange(top, bottom)-(out_height/2-.5)
        ix = columns_x[None, :]+a.trunc(a.add(a.mul(y, s), width/2-.5)).astype("int64")[:, None]
        iy = columns_y[None, :]+a.trunc(a.add(a.mul(y, c), height/2-.5)).astype("int64")[:, None]
        valid = (ix >= 0)&(ix < width)&(iy >= 0)&(iy < height)
        pixels = np.full((bottom-top, out_width), white, dtype=bool)
        pixels[valid] = source[iy[valid], ix[valid]]
        packed = np.packbits(pixels, axis=1).tobytes()
        output.paste(Image.frombytes("1", (out_width, bottom-top), packed), (0, top))
    check()
    return output
