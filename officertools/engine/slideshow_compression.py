"""Export-only image bounds, applied after the original-coordinate edit sequence."""
import math

from PIL import Image

DEFAULTS = {"image-compress": "0", "image-preset": "screen",
            "image-max-width": "1024", "image-max-height": "768"}
PRESETS = {"screen": (1024, 768), "dvd": (1280, 720)}


def settings(job):
    if not job.flag("image-compress"):
        return None
    preset = job.opt("image-preset", DEFAULTS["image-preset"])
    if preset in PRESETS:
        return PRESETS[preset]
    if preset != "custom":
        raise ValueError("请选择屏幕、DVD 720P 或自定义图片尺寸。")
    bounds = []
    for key in ("image-max-width", "image-max-height"):
        value = job.number(key, float(DEFAULTS[key]))
        if not math.isfinite(value) or not 1 <= value <= 16384 or int(value) != value:
            raise ValueError("图片最大宽高须为 1～16384 的整数像素。")
        bounds.append(int(value))
    return tuple(bounds)


def resize(image, bounds):
    if bounds is None:
        return image
    scale = min(1, bounds[0] / image.width, bounds[1] / image.height)
    if scale >= 1:
        return image
    size = tuple(max(1, math.floor(value * scale + .5)) for value in image.size)
    # Filter premultiplied channels so transparent edge pixels cannot create halos.
    return image.convert("RGBa").resize(size, Image.Resampling.LANCZOS).convert("RGBA")
