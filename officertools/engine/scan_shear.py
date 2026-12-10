"""The independent three-shear rotation used by OfficeBox's crop branch."""
from fractions import Fraction
import math

import numpy as np
from PIL import Image

from .scan_geometry import PI_EXTENDED, SMALL_ANGLE, _extended


def rotate_crop_scan(image, angle, check=lambda: None, fill=(255, 255, 255)):
    """Translate 0x5472a8: signed 12-bit weights and nearest/even rounding.

    RGB and alpha use the same coordinates/weights, with zero alpha outside.
    Original native gray dispatch uses its point sampler.
    """
    angle = float(angle)
    if not math.isfinite(angle) or abs(angle) > 90:
        raise ValueError("扫描旋转角度须为 -90～90°。")
    check()
    if abs(angle) <= SMALL_ANGLE:
        return image.copy()
    if image.mode in ("L", "LA"):
        from .scan_rotation import rotate_scan
        return rotate_scan(image, angle, Image.Resampling.NEAREST, check=check, fill=fill)
    if image.mode not in ("RGB", "RGBA"):
        from .scan_rotation import rotate_scan
        return rotate_scan(image, angle, check=check, fill=fill)
    # The original multiplies in extended precision before truncating. For
    # binary64 5.3 this yields 5299, whereas a binary64 multiply yields 5300.
    angle = math.copysign(int(_extended(Fraction(abs(angle))*1000))/1000, angle)
    if angle > 45:
        image = image.transpose(Image.Transpose.ROTATE_90)
        angle -= 90
    elif angle < -45:
        image = image.transpose(Image.Transpose.ROTATE_270)
        angle += 90
    if not angle:
        return image.copy()
    if image.mode == "RGBA":
        fill = (*fill, 0)
    channels = len(fill)
    radians = float(_extended(_extended(Fraction(abs(angle))*PI_EXTENDED)/180))
    tangent, sine = math.tan(radians/2), math.sin(radians)
    width, height = image.size
    first_width = round(height*tangent+width+1)
    cut_y = round((first_width-width)*sine)
    second_height = round(first_width*sine+height+1)
    cut_x = round((second_height-height-cut_y)*tangent)
    second_height -= 2*cut_y
    final_width = round(second_height*tangent+first_width+1-2*cut_x)
    source = np.asarray(image)
    color = np.array(fill, dtype="int32")

    def shear_line(pixels, destination, translation, weight):
        length, limit = len(pixels), len(destination)
        start, end = max(0, -translation), min(length, limit-translation)
        if start < end:
            current = pixels[start:end].astype("int32")
            previous = np.empty_like(current)
            # Original leaves the previous pixel unchanged when an output
            # coordinate is outside the destination.
            previous[0] = color
            previous[1:] = pixels[start:end-1]
            blended = np.rint((previous*weight+current*(4096-weight)+2048)/4096)
            destination[start+translation:end+translation] = np.clip(blended, 0, 255).astype("uint8")
            last = current[-1]
        else:
            last = color
        if weight > 0 and 0 <= length+translation < limit:
            blended = np.rint((last*weight+color*(4096-weight)+2048)/4096)
            destination[length+translation] = np.clip(blended, 0, 255).astype("uint8")

    first = np.empty((height, first_width, channels), dtype="uint8")
    first[:] = fill
    for y in range(height):
        check()
        offset = (y if angle > 0 else height-y)*tangent
        shift = round(offset)
        weight = math.trunc((offset-shift)*4096)
        shear_line(source[y], first[y], shift, weight)
    second = np.empty((second_height, first_width, channels), dtype="uint8")
    second[:] = fill
    for x in range(first_width):
        check()
        offset = (first_width-x if angle > 0 else x)*sine
        shift = round(offset)
        weight = round((offset-shift)*4096)
        shear_line(first[:, x], second[:, x], shift-cut_y, weight)
    del first
    output = np.empty((second_height, final_width, channels), dtype="uint8")
    output[:] = fill
    for y in range(second_height):
        check()
        offset = (y if angle > 0 else second_height-y)*tangent
        shift = round(offset)
        weight = round((offset-shift)*4096)
        shear_line(second[y], output[y], shift-cut_x, weight)
    check()
    result = Image.fromarray(output, image.mode)
    return result
