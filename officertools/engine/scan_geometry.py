"""Angle sampling and rotation-crop geometry from the OfficeBox branches.

The original rotation interpolation is not part of this arithmetic evidence.
All coordinates here are bitmap coordinates, with an upper-left origin.
"""
import math
from fractions import Fraction
from functools import lru_cache

from PIL import Image


SMALL_ANGLE = .0101
FIXED_SCALE = 1 << 17
PI_EXTENDED = Fraction(0xC90FDAA22168C235, 1 << 62)
HOUGH_RADIANS_PER_DEGREE = 0.017453292519444445


def midline_sample(image):
    """Sample the right half; PdfDeskew's inclusive endpoints add white edges.

    The chkmidline flag (+0x69) selects Crop(width//2, 0, width, height)
    before angle estimation, independently of chkcroppage (+0x6a).
    Only the estimator's copy is cropped; the full image is later rotated.
    """
    sample = Image.new(image.mode, (image.width-image.width//2+1, image.height+1), "white")
    sample.paste(image.crop((image.width//2, 0, image.width, image.height)), (0, 0))
    return sample


def _extended(value):
    """Round a positive rational to the x87 64-bit significand, nearest/even."""
    if not value:
        return value
    numerator, denominator = value.numerator, value.denominator
    exponent = numerator.bit_length() - denominator.bit_length()
    if (numerator < denominator << exponent if exponent >= 0
            else numerator << -exponent < denominator):
        exponent -= 1
    shift = 63 - exponent
    n, d = (numerator << shift, denominator) if shift >= 0 else (numerator, denominator << -shift)
    rounded, remainder = divmod(n, d)
    if 2 * remainder > d or (2 * remainder == d and rounded % 2):
        rounded += 1
    return Fraction(rounded, 1 << shift) if shift >= 0 else Fraction(rounded << -shift)


def _midline_extents(w, h, c, s):
    """Preserve the stored width/height ratio at integer truncation boundaries.

    PdfDeskew 0x55bb17 stores w/h as binary64, then evaluates w*c+w/ratio*s
    and h*c+h*ratio*s in x87 extended precision. Algebraically cancelling the
    ratio changes some integer results. Use exact rounded arithmetic only near
    a boundary; ordinary candidates keep the fast binary64 path.
    """
    x, y = w*c+h*s, h*c+w*s
    if all(abs(value-round(value)) > 16 * math.ulp(value) for value in (x, y)):
        return math.trunc(x), math.trunc(y)
    wf, hf, cf, sf = map(Fraction, (w, h, c, s))
    ratio = Fraction(float(_extended(wf/hf)))
    x = _extended(_extended(wf*cf) + _extended(_extended(wf/ratio)*sf))
    y = _extended(_extended(hf*cf) + _extended(_extended(hf*ratio)*sf))
    return int(x), int(y)


def fixed_round(value):
    """Round a signed fixed-point component, half away from zero."""
    result = (abs(value) + FIXED_SCALE // 2) // FIXED_SCALE
    return -result if value < 0 else result


@lru_cache(maxsize=1)
def _hough_components():
    """PdfDeskew 0x552509 table: cumulative binary64 angle, then truncation.

    Its conversion constant at 0x6dc600 differs from math.pi/180.
    The complete 1,800-entry tables were compared with original x87 execution.
    """
    angle, step = 0., .1 * HOUGH_RADIANS_PER_DEGREE
    components = []
    for _ in range(1800):
        components.append((math.trunc(math.cos(angle)*FIXED_SCALE),
                           math.trunc(math.sin(angle)*FIXED_SCALE)))
        angle += step
    return tuple(components)


def hough_angle(image, maximum, threshold, check=lambda: None, trim_sample=True):
    maximum = float(maximum)
    if not math.isfinite(maximum) or not .2 <= maximum <= 90:
        raise ValueError("最大倾斜角度须为 0.2～90°。")
    from .scan_preprocess import prepare_sample
    return hough_votes(prepare_sample(image, trim_sample, check), maximum, threshold, check)


def hough_votes(image, maximum, threshold, check=lambda: None):
    """Original voting arithmetic, on a prepared logical top-down bitmap."""
    maximum = float(maximum)
    if not math.isfinite(maximum) or not .2 <= maximum <= 90:
        raise ValueError("最大倾斜角度须为 0.2～90°。")
    import numpy as np
    gray = image.convert("L")
    cutoff = threshold(gray)
    check()
    mask = np.asarray(gray) <= cutoff
    black = np.count_nonzero(mask)
    if black < 8 or black > gray.width * gray.height * .98:
        return 0.
    ys, xs = np.nonzero(mask)
    x_axis = np.arange(gray.width, dtype=np.int64) - gray.width // 2
    y_axis = np.arange(gray.height, dtype=np.int64) - gray.height // 2

    def project(axis, component):
        # Match fixed_round for each signed term *before* adding x and y.
        values = axis * component
        return np.sign(values) * ((np.abs(values) + FIXED_SCALE // 2) // FIXED_SCALE)

    radius = math.trunc(math.hypot(*gray.size)/2) + 2
    best_votes, best_angle = 0, 0.
    steps = int(maximum * 10)
    components = _hough_components()
    # 0x5526ad visits [center-halfwidth, center+halfwidth-2].
    # The peak scan includes one further, unvoted row. Ties keep the first row.
    for index in range(900-steps, 900+steps-1):
        check()
        angle = (index-900) / 10
        c, s = components[index]
        xp = project(x_axis, c)
        yp = project(y_axis, s)
        count = np.bincount(xp[xs] + yp[ys] + radius).max()
        if count > best_votes:
            best_votes, best_angle = count, angle
    return best_angle if abs(best_angle) > SMALL_ANGLE else 0.


def midline_size(width, height, angle, check=lambda: None):
    """First width-major integer solution with truncation and ±1 tolerance.

    Intersect height intervals to avoid a quadratic scan, then evaluate the
    original expressions. Neighbour candidates protect float boundaries.
    """
    if width < 1 or height < 1 or not math.isfinite(angle) or abs(angle) > 90:
        raise ValueError("中线纠偏需要有效尺寸和 -90～90° 的角度。")
    if abs(angle) <= SMALL_ANGLE:
        return None
    # The original multiplies by its 80-bit pi constant before dividing by 180,
    # then stores the angle as binary64. math.radians uses a rounded pi/180.
    a = float(_extended(_extended(Fraction(abs(angle))*PI_EXTENDED)/180))
    c, s = math.cos(a), math.sin(a)
    limit = math.trunc(math.hypot(width, height))
    for w in range(1, limit+1):
        check()
        low, high = 1., float(limit)
        feasible = True
        for fixed, factor, target in ((w*c, s, width), (w*s, c, height)):
            if factor < 1e-12:
                if not target-1 <= math.trunc(fixed) <= target+1:
                    feasible = False
                    break
            else:
                low = max(low, (target-1-fixed)/factor)
                high = min(high, (target+2-fixed)/factor)
        if not feasible or low > high+1e-9:
            continue
        for h in range(max(1, math.ceil(low)-1), min(limit, math.floor(high)+1)+1):
            x, y = _midline_extents(w, h, c, s)
            if abs(x-width) <= 1 and abs(y-height) <= 1:
                return w, h
    return None


def centered_box(size, target):
    width, height = size
    w, h = target
    w, h = min(width, w), min(height, h)
    x, y = (width-w)//2, (height-h)//2
    return x, y, x+w, y+h


def content_box(image, margin=0):
    box = image.convert("L").point(lambda value: 255 if value < 245 else 0).getbbox()
    if box is None:
        return (0, 0, *image.size)
    x0, y0, x1, y1 = box
    return max(0, x0-margin), max(0, y0-margin), min(image.width, x1+margin), min(image.height, y1+margin)
