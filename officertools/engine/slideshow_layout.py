"""Shared slideshow layout, expressed in output pixels at the current window size."""
import math
import re
from pathlib import Path

from PIL import Image, ImageOps

DEFAULTS = {"background-color": "#000000", "background-image": "", "background-mode": "tile",
            "border-color": "#000000", "border-width": "0",
            "image-center": "1", "image-scale": "1", "image-aspect": "1"}
BACKGROUND_MODES = ("tile", "center", "contain", "cover", "stretch")
BACKGROUND_LABELS = ("平铺", "居中原尺寸", "等比完整显示", "等比铺满", "拉伸铺满")


def settings(job):
    result = {key: job.opt(key, default) for key, default in DEFAULTS.items()}
    for key in ("background-color", "border-color"):
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", result[key]):
            raise ValueError("背景和边框颜色须为 #RRGGBB 格式。")
        result[key] = result[key].lower()
    border = job.number("border-width", 0)
    if not math.isfinite(border) or not 0 <= border <= 1000 or int(border) != border:
        raise ValueError("边框宽度须为 0～1000 的整数像素。")
    result["border-width"] = int(border)
    if result["background-mode"] not in BACKGROUND_MODES:
        raise ValueError("请选择有效的背景图片模式。")
    if result["background-image"] and not Path(result["background-image"]).is_file():
        raise ValueError("找不到背景图片：" + result["background-image"])
    for key in ("image-center", "image-scale", "image-aspect"):
        result[key] = job.flag(key, True)
    return result


def open_image(path):
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source).convert("RGBA")
        if image.width > 16384 or image.height > 16384:
            raise ValueError("图片边长超过 16384 像素，请先缩小：" + Path(path).name)
        return image


def rectangle(size, viewport, layout):
    """Return outer frame x/y and image w/h/border; same rounding in JS/C++."""
    width, height = viewport
    w, h = size
    border = min(layout["border-width"], max(0, (min(width, height) - 1) // 2))
    if layout["image-scale"]:
        aw, ah = max(1, width - 2 * border), max(1, height - 2 * border)
        if layout["image-aspect"]:
            scale = min(aw / w, ah / h)
            w, h = max(1, math.floor(w * scale + .5)), max(1, math.floor(h * scale + .5))
        else:
            w, h = aw, ah
    x, y = (math.floor((width - w - 2 * border) / 2),
            math.floor((height - h - 2 * border) / 2)) if layout["image-center"] else (0, 0)
    return x, y, w, h, border


def compose(image, size, layout, background=None):
    """Render one frame without mutating its source, retaining alpha over the background."""
    width, height = size
    frame = Image.new("RGBA", size, layout["background-color"])
    if background is not None:
        mode = layout["background-mode"]
        if mode == "tile":
            # Doubling the tile avoids millions of Python calls for tiny textures.
            tile = Image.new("RGBA", size)
            tile.paste(background, (0, 0))
            filled_w, filled_h = background.size
            while filled_w < width:
                tile.paste(tile.crop((0, 0, min(filled_w, width - filled_w), min(filled_h, height))),
                           (filled_w, 0))
                filled_w *= 2
            while filled_h < height:
                tile.paste(tile.crop((0, 0, width, min(filled_h, height - filled_h))), (0, filled_h))
                filled_h *= 2
            frame.alpha_composite(tile)
        else:
            bw, bh = background.size
            if mode == "stretch":
                bw, bh = size
            elif mode in ("contain", "cover"):
                scale = (min if mode == "contain" else max)(width / bw, height / bh)
                bw, bh = max(1, math.floor(bw * scale + .5)), max(1, math.floor(bh * scale + .5))
            x, y = math.floor((width - bw) / 2), math.floor((height - bh) / 2)
            # Crop in source coordinates before resizing: a very narrow background
            # in "cover" mode must not allocate an enormous intermediate bitmap.
            left, top, right, bottom = max(0, x), max(0, y), min(width, x + bw), min(height, y + bh)
            box = ((left - x) * background.width / bw, (top - y) * background.height / bh,
                   (right - x) * background.width / bw, (bottom - y) * background.height / bh)
            layer = background.resize((right - left, bottom - top), Image.Resampling.LANCZOS, box=box)
            frame.alpha_composite(layer, (left, top))
    x, y, w, h, border = rectangle(image.size, size, layout)
    if border:
        from PIL import ImageDraw
        draw = ImageDraw.Draw(frame)
        color = layout["border-color"]
        # Draw only the rim: transparent parts inside the photo reveal the background.
        for box in ((x, y, x + w + 2 * border - 1, y + border - 1),
                    (x, y + h + border, x + w + 2 * border - 1, y + h + 2 * border - 1),
                    (x, y + border, x + border - 1, y + h + border - 1),
                    (x + w + border, y + border, x + w + 2 * border - 1, y + h + border - 1)):
            draw.rectangle(box, fill=color)
    frame.alpha_composite(image.resize((w, h), Image.Resampling.LANCZOS), (x + border, y + border))
    return frame.convert("RGB")
