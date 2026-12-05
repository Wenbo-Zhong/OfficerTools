"""Ordered, non-destructive picture edits shared by every slideshow exporter."""
import json
import math
from pathlib import Path

from PIL import Image, ImageEnhance, ImageFilter, ImageOps

from .slideshow_layout import open_image


def number(value, low, high):
    return (isinstance(value, (float, int)) and not isinstance(value, bool)
            and math.isfinite(value) and low <= value <= high)


def validate(operations):
    if not isinstance(operations, list) or len(operations) > 1000:
        raise ValueError("每张图片最多保留 1000 步编辑，请撤销部分操作。")
    for op in operations:
        if not isinstance(op, dict):
            raise ValueError("图片编辑步骤无效。")
        kind = op.get("kind")
        valid = False
        if kind in ("flip-horizontal", "flip-vertical", "grayscale", "edges"):
            valid = set(op) == {"kind"}
        elif kind == "crop":
            box = op.get("box")
            valid = (set(op) == {"kind", "box"} and isinstance(box, list) and len(box) == 4
                     and all(type(v) is int and 0 <= v <= 16384 for v in box)
                     and box[0] < box[2] and box[1] < box[3])
        elif kind == "rotate":
            valid = (set(op) == {"kind", "angle", "smooth"} and number(op["angle"], -360, 360)
                     and type(op["smooth"]) is bool)
        elif kind in ("brightness", "contrast", "sharpness"):
            valid = set(op) == {"kind", "factor"} and number(op["factor"], 0, 10)
        elif kind == "threshold":
            valid = (set(op) == {"kind", "level", "mode"} and type(op["level"]) is int
                     and 0 <= op["level"] <= 255 and op["mode"] in ("threshold", "ordered"))
        if not valid:
            raise ValueError("图片编辑参数无效：" + str(kind))
    return operations


def edits(raw):
    data = json.loads(raw) if raw else []
    if not isinstance(data, list):
        raise ValueError("图片编辑记录必须为列表。")
    result = {}
    for item in data:
        if (not isinstance(item, dict) or set(item) != {"file", "operations"}
                or not isinstance(item["file"], str) or not item["file"] or "|" in item["file"]):
            raise ValueError("图片编辑记录无效。")
        key = str(Path(item["file"]).resolve())
        if key in result:
            raise ValueError("图片编辑记录重复：" + item["file"])
        result[key] = validate(item["operations"])
    return result


def automatic_threshold(image):
    """Otsu split, expressed as the first white value (manual levels use >=)."""
    hist = image.convert("L").histogram()
    count, total = sum(hist), sum(i * n for i, n in enumerate(hist))
    weight, subtotal, best, level = 0, 0, -1, 128
    for i, n in enumerate(hist):
        weight += n
        subtotal += i * n
        if not weight or weight == count:
            continue
        score = (subtotal / weight - (total - subtotal) / (count - weight)) ** 2 * weight * (count - weight)
        if score > best:
            best, level = score, i + 1
    return level


def apply(image, operations, check=lambda: None):
    validate(operations)
    image = image.convert("RGBA")
    for op in operations:
        check()
        kind = op["kind"]
        if kind == "crop":
            box = op["box"]
            if box[2] > image.width or box[3] > image.height:
                raise ValueError("裁剪区域超出当前图片，请撤销裁剪后重新框选。")
            image = image.crop(box)
        elif kind.startswith("flip-"):
            image = (ImageOps.mirror if kind == "flip-horizontal" else ImageOps.flip)(image)
        elif kind == "rotate":
            angle = op["angle"] % 360
            if angle % 90 == 0:
                image = image.rotate(angle, expand=True)
                continue
            a = math.radians(angle)
            if max(abs(image.width * math.cos(a)) + abs(image.height * math.sin(a)),
                   abs(image.height * math.cos(a)) + abs(image.width * math.sin(a))) > 16382:
                raise ValueError("旋转后图片边长超过 16384 像素，请先裁剪或缩小。")
            # Premultiplied alpha avoids dark fringes beside transparent pixels.
            image = image.convert("RGBa").rotate(
                angle, Image.Resampling.BICUBIC if op["smooth"] else Image.Resampling.NEAREST,
                expand=True).convert("RGBA")
        else:
            alpha = image.getchannel("A")
            rgb = image.convert("RGB")
            if kind in ("brightness", "contrast", "sharpness"):
                enhancer = {"brightness": ImageEnhance.Brightness, "contrast": ImageEnhance.Contrast,
                            "sharpness": ImageEnhance.Sharpness}[kind]
                rgb = enhancer(rgb).enhance(op["factor"])
            elif kind == "edges":
                rgb = rgb.convert("L").filter(ImageFilter.FIND_EDGES)
            elif kind == "grayscale":
                rgb = rgb.convert("L")
            else:
                gray = rgb.convert("L")
                level = op["level"]
                if op["mode"] == "threshold":
                    rgb = gray.point(lambda v: 255 if v >= level else 0)
                else:
                    # Bayer 4×4 ordered dither; keep memory bounded on large photos.
                    matrix = ((0, 8, 2, 10), (12, 4, 14, 6), (3, 11, 1, 9), (15, 7, 13, 5))
                    rgb = Image.new("L", gray.size)
                    for y in range(gray.height):
                        if y % 64 == 0:
                            check()
                        row = gray.crop((0, y, gray.width, y + 1)).tobytes()
                        values = bytes(255 if v >= max(0, min(255, (matrix[y % 4][x % 4] + .5) * 16
                                                            + level - 128)) else 0 for x, v in enumerate(row))
                        rgb.paste(Image.frombytes("L", (gray.width, 1), values), (0, y))
            image = rgb.convert("RGBA")
            image.putalpha(alpha)
    return image


def prepared_image(item, check=lambda: None):
    from .slideshow_compression import resize
    image = apply(open_image(item["file"]), item.get("edits", []), check)
    check()
    return resize(image, item.get("compression"))
