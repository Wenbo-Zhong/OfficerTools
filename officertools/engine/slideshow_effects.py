"""Shared transition IDs and timing for HTML, FFmpeg and the native player."""
import math
import json
from pathlib import Path

EFFECTS = ("cut", "fade", "wipe-left", "wipe-right", "slide-left", "slide-right",
           "wipe-up", "wipe-down", "slide-up", "slide-down",
           "reveal-horizontal", "close-horizontal", "reveal-vertical", "close-vertical",
           "cover-left", "cover-right", "cover-up", "cover-down",
           "cover-northwest", "cover-southwest", "cover-southeast", "cover-northeast",
           "reveal-box", "close-box", "reveal-ellipse", "close-ellipse",
           "reveal-diamond", "close-diamond")
EFFECT_LABELS = ("直接切换", "淡化", "向左擦除", "向右擦除", "向左推出", "向右推出",
                 "向上擦除", "向下擦除", "向上推出", "向下推出",
                 "从中央向左右展开", "左右向中央收缩", "从中央向上下展开", "上下向中央收缩",
                 "从右侧滑入", "从左侧滑入", "从底部滑入", "从顶部滑入",
                 "从右下滑入", "从右上滑入", "从左上滑入", "从左下滑入",
                 "盒状展开", "盒状收缩", "椭圆展开", "椭圆收缩", "菱形展开", "菱形收缩")
SLIDE_KEYS = {"interval", "transition", "transition-duration"}
COVER_DIRECTIONS = {
    "cover-left": (1, 0), "cover-right": (-1, 0),
    "cover-up": (0, 1), "cover-down": (0, -1),
    "cover-northwest": (1, 1), "cover-southwest": (1, -1),
    "cover-southeast": (-1, -1), "cover-northeast": (-1, 1),
}


def xfade(effect):
    """FFmpeg's P runs from one to zero during the transition."""
    if effect in COVER_DIRECTIONS:
        dx, dy = COVER_DIRECTIONS[effect]
        x, y = "X-({}*floor(W*P))".format(dx), "Y-({}*floor(H*P))".format(dy)
        pixel = "b3({x},{y})"
        for plane in (2, 1, 0):
            pixel = "if(eq(PLANE,{p}),b{p}({{x}},{{y}}),{rest})".format(p=plane, rest=pixel)
        bounds = "gte({x},0)*lt({x},W)*gte({y},0)*lt({y},H)"
        return "custom:expr='" + ("if(" + bounds + "," + pixel + ",A)").format(x=x, y=y) + "'"
    if effect.endswith(("-box", "-ellipse", "-diamond")):
        progress = "P" if effect.startswith("close-") else "(1-P)"
        nx, ny = "abs(2*X/W-1)", "abs(2*Y/H-1)"
        if effect.endswith("-box"):
            inside = "lte(max({x},{y}),{p})"
        elif effect.endswith("-ellipse"):
            inside = "lte({x}*{x}+{y}*{y},2*{p}*{p})"
        else:
            inside = "lte({x}+{y},2*{p})"
        foreground, background = ("A", "B") if effect.startswith("close-") else ("B", "A")
        return "custom:expr='if({},{},{})'".format(
            inside.format(x=nx, y=ny, p=progress), foreground, background)
    if effect.startswith(("reveal-", "close-")):
        axis, extent = ("X", "W") if effect.endswith("horizontal") else ("Y", "H")
        if effect.startswith("reveal-"):
            expression = "if(lte(abs({a}-{w}/2),{w}/2*(1-P)),B,A)"
        else:
            expression = "if(lt(abs({a}-{w}/2),{w}/2*P),A,B)"
        return "custom:expr='" + expression.format(a=axis, w=extent) + "'"
    return effect.replace("-", "") if effect != "cut" else "custom:expr=B"


def preview_frame(before, after, effect, progress):
    """Compose small RGB preview frames using the same transition geometry."""
    from PIL import Image, ImageDraw
    if effect not in EFFECTS or before.size != after.size or not math.isfinite(progress):
        raise ValueError("转场预览参数无效。")
    if effect == "cut" or progress >= 1:
        return after.copy()
    if progress <= 0:
        return before.copy()
    if effect == "fade":
        return Image.blend(before, after, progress)
    width, height = before.size
    if effect in COVER_DIRECTIONS:
        dx, dy = COVER_DIRECTIONS[effect]
        image = before.copy()
        image.paste(after, (dx * int(width * (1-progress)), dy * int(height * (1-progress))))
        return image
    if effect.endswith(("-box", "-ellipse", "-diamond")):
        closing = effect.startswith("close-")
        amount = 1-progress if closing else progress
        mask = Image.new("L", before.size)
        drawing = ImageDraw.Draw(mask)
        cx, cy = width / 2, height / 2
        if effect.endswith("-box"):
            rx, ry = cx * amount, cy * amount
            drawing.rectangle((math.ceil(cx-rx), math.ceil(cy-ry),
                               math.floor(cx+rx), math.floor(cy+ry)), fill=255)
        elif effect.endswith("-ellipse"):
            rx, ry = cx * math.sqrt(2) * amount, cy * math.sqrt(2) * amount
            drawing.ellipse((cx-rx, cy-ry, cx+rx, cy+ry), fill=255)
        else:
            rx, ry = width * amount, height * amount
            drawing.polygon(((cx-rx, cy), (cx, cy-ry), (cx+rx, cy), (cx, cy+ry)), fill=255)
        return Image.composite(before if closing else after, after if closing else before, mask)
    if effect.startswith(("reveal-", "close-")):
        horizontal = effect.endswith("horizontal")
        extent = width if horizontal else height
        remaining = effect.startswith("close-")
        size = int(extent * (1 - progress if remaining else progress))
        start = (extent - size) // 2
        box = (start, 0, start + size, height) if horizontal else (0, start, width, start + size)
        foreground, background = (before, after) if remaining else (after, before)
        image = background.copy()
        if size:
            image.paste(foreground.crop(box), box[:2])
        return image
    vertical = effect.endswith(("up", "down"))
    offset = int((height if vertical else width) * progress)
    forward = effect.endswith(("left", "up"))
    image = before.copy()
    if effect.startswith("wipe-"):
        box = ((0, height - offset if forward else 0, width, height if forward else offset) if vertical
               else (width - offset if forward else 0, 0, width if forward else offset, height))
        image.paste(after.crop(box), box[:2])
    else:
        direction = 1 if forward else -1
        if vertical:
            image.paste(before, (0, -direction * offset))
            image.paste(after, (0, direction * (height - offset)))
        else:
            image.paste(before, (-direction * offset, 0))
            image.paste(after, (direction * (width - offset), 0))
    return image


def settings(job):
    interval = job.number("interval", 4)
    effect = job.opt("transition", "fade")
    duration = job.number("transition-duration", min(.7, interval / 2))
    if not math.isfinite(interval) or not .2 <= interval <= 3600:
        raise ValueError("每张时长须为 0.2～3600 秒。")
    if effect not in EFFECTS:
        raise ValueError("请选择有效的转场效果。")
    if effect == "cut":
        duration = 0
    elif not math.isfinite(duration) or not .02 <= duration < interval:
        raise ValueError("转场时长须至少 0.02 秒，并小于每张时长。")
    return interval, effect, duration


def overrides(raw):
    """Path keyed overrides survive queue reordering; never use row positions."""
    data = json.loads(raw) if raw else []
    if (not isinstance(data, list) or any(
            not isinstance(item, dict) or not set(item) <= SLIDE_KEYS | {"file"}
            or not isinstance(item.get("file"), str) or not item["file"]
            or any(not isinstance(value, str) for value in item.values()) for item in data)):
        raise ValueError("逐张转场设置无效，请重新选择图片设置。")
    result = {}
    for item in data:
        key = str(Path(item["file"]).resolve())
        if key in result:
            raise ValueError("逐张设置中存在重复图片：" + item["file"])
        result[key] = {key: value for key, value in item.items() if key != "file"}
    return result


def slides(job):
    from .common import Job
    from .slideshow_edits import edits
    from .slideshow_compression import settings as compression_settings
    files = job.files()
    if not files or len(files) > 10000:
        raise ValueError("请添加 1～10000 张图片。")
    settings(job)
    custom = overrides(job.opt("slide-settings"))
    image_edits = edits(job.opt("image-edits"))
    compression = compression_settings(job)
    result = []
    for path in files:
        values = dict(job.opts, **custom.get(str(path.resolve()), {}))
        interval, effect, duration = settings(Job(job.tool, values, job.outdir))
        result.append(dict(file=path, interval=interval, effect=effect, duration=duration,
                           edits=image_edits.get(str(path.resolve()), []), compression=compression))
    return result


def music_files(job):
    return job.files("music")
