"""Shared transition IDs, frames and timing for video, HTML and native players."""
import math
import json
from pathlib import Path
from .slideshow_rules import (
    EFFECTS, EFFECT_LABELS as EFFECT_LABELS, COVER_DIRECTIONS as COVER_DIRECTIONS,
    RULES, geometry, fade_weight, intersection_layers, quantized_progress,
)
from .slideshow_timing import DEFAULTS as TIMING_DEFAULTS, settings as timing_settings, nominal_duration

SLIDE_KEYS = {"interval", "transition", "transition-duration", "psk-origin"} | set(TIMING_DEFAULTS)
__all__ = ["EFFECTS", "EFFECT_LABELS", "COVER_DIRECTIONS", "preview_frame",
           "settings", "overrides", "slides", "music_files"]


def preview_frame(before, after, effect, progress, random_state=None):
    """Compose RGB preview/video frames using the shared transition geometry."""
    from PIL import Image, ImageDraw, ImageChops
    if effect not in EFFECTS or before.size != after.size or not math.isfinite(progress):
        raise ValueError("转场预览参数无效。")
    params = RULES[EFFECTS.index(effect)][3]
    percent = quantized_progress(progress)
    if random_state is None and (effect == "cut" or percent >= 100 or percent <= 0):
        return (after if effect == "cut" or percent >= 100 else before).copy()
    if effect == "pixelate":
        from .slideshow_random import prepare
        owned = random_state is None
        state = prepare(effect, after, before=before) if owned else random_state
        try:
            if state.effect != effect:
                raise ValueError("转场效果已改变，请重新准备转场。")
            if owned:
                state.update_duration(progress)
            return state.frame(before, after, progress)
        finally:
            if owned:
                state.close()
    if params.get("random") or params.get("uneven"):
        from .slideshow_random import prepare
        owned = random_state is None
        state = prepare(effect, after) if owned else random_state
        try:
            if state.effect != effect:
                raise ValueError("随机转场效果已改变，请重新准备转场。")
            return state.frame(before, after, progress)
        finally:
            if owned:
                state.close()
    if effect == "cut" or percent >= 100:
        return after.copy()
    if percent <= 0:
        return before.copy()
    if RULES[EFFECTS.index(effect)][2] in ("polygon", "rounded", "pivot"):
        from .slideshow_region import frame
        return frame(before, after, effect, progress)
    if RULES[EFFECTS.index(effect)][2] == "stretch":
        from .slideshow_stretch import frame
        return frame(before, after, effect, progress)
    if effect == "fade":
        # A binary 1/256 alpha makes Pillow's integer output identical to the
        # original per-channel floor, including decreasing channel values.
        return Image.blend(before, after, fade_weight(progress)/256)
    width, height = before.size
    params = RULES[EFFECTS.index(effect)][3]
    if "intersect" in params:
        masks = []
        mask = None
        try:
            for layer in intersection_layers(effect, width, height, progress):
                operand = Image.new("L", before.size)
                masks.append(operand)
                drawing = ImageDraw.Draw(operand)
                for left, top, right, bottom, _, _ in layer:
                    if left < right and top < bottom:
                        drawing.rectangle((left, top, right-1, bottom-1), fill=255)
            mask = ImageChops.multiply(*masks)
            return Image.composite(after, before, mask)
        finally:
            for operand in masks:
                operand.close()
            if mask is not None:
                mask.close()
    values = geometry(effect, width, height, progress)
    background, foreground = (after, before) if params.get("closing") else (before, after)
    image = Image.new(background.mode, background.size)
    image.paste(background, (int(values["bx"]), int(values["by"])))
    copies = values.get("copies", (tuple(values[key] for key in ("left", "top", "right", "bottom", "ax", "ay")),))
    for left, top, right, bottom, ax, ay in copies:
        box = tuple(map(int, (left, top, right, bottom)))
        if box[0] < box[2] and box[1] < box[3]:
            ax, ay = int(ax), int(ay)
            image.paste(foreground.crop((box[0]-ax, box[1]-ay, box[2]-ax, box[3]-ay)), box[:2])
    return image


def settings(job):
    interval = job.number("interval", 4)
    effect = job.opt("transition", "fade")
    duration = job.number("transition-duration", min(.7, interval / 2))
    if not math.isfinite(interval) or not .2 <= interval <= 3600:
        raise ValueError("每张时长须为 0.2～3600 秒。")
    if effect not in EFFECTS:
        raise ValueError("请选择有效的转场效果。")
    timing = timing_settings(job)
    if effect == "cut":
        duration = 0
    elif timing["mode"] == "step":
        duration = nominal_duration(timing)
    elif not math.isfinite(duration) or not .02 <= duration < interval:
        raise ValueError("转场时长须至少 0.02 秒，并小于每张时长。")
    return interval, effect, duration


def psk_origin(value):
    """Identify one original slide without persisting any external path."""
    parts = value.split(":")
    if (len(parts) != 3 or len(parts[0]) != 64 or any(c not in "0123456789abcdef" for c in parts[0])
            or not 1 <= len(parts[1]) <= 5 or not parts[1].isascii() or not parts[1].isdigit()
            or not 1 <= int(parts[1]) <= 10000 or parts[2] not in EFFECTS):
        raise ValueError("幻灯片的 PSK 来源记录无效。")
    return parts[0], int(parts[1]), parts[2]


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
        if "psk-origin" in item:
            psk_origin(item["psk-origin"])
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
        individual = Job(job.tool, values, job.outdir)
        interval, effect, duration = settings(individual)
        result.append(dict(file=path, interval=interval, effect=effect, duration=duration,
                           timing=timing_settings(individual),
                           edits=image_edits.get(str(path.resolve()), []), compression=compression))
    return result


def music_files(job):
    return job.files("music")
