"""Analysis operations."""
from __future__ import annotations

import math
import re
import tempfile
from pathlib import Path
from PIL import Image, ImageStat


def otsu(image):
    histogram = image.convert("L").histogram()
    count = sum(histogram)
    total = sum(i * n for i, n in enumerate(histogram))
    weight, subtotal, best, threshold = 0, 0, -1, 127
    for i, n in enumerate(histogram):
        weight += n
        subtotal += i * n
        if not weight or weight == count:
            continue
        variance = (subtotal / weight - (total - subtotal) / (count - weight)) ** 2 * weight * (count - weight)
        if variance > best:
            best, threshold = variance, i
    return threshold


def estimate_angle(image, maximum=10, check=lambda: None, method="projection", trim_sample=True):
    if method == "hough":
        from officertools.engine.scan_geometry import hough_angle
        return hough_angle(image, maximum, otsu, check, trim_sample)
    if method != "projection":
        raise ValueError("请选择 hough 或 projection 纠偏算法。")
    maximum = max(0.2, min(90, float(maximum)))
    small = image.convert("L")
    small.thumbnail((900, 900))
    threshold = otsu(small)
    bw = small.point(lambda p: 0 if p <= threshold else 255)
    if ImageStat.Stat(bw).stddev[0] < 2:
        return 0.0
    def score(angle):
        check()
        turned = bw.rotate(angle, resample=Image.Resampling.NEAREST, fillcolor=255)
        rows = list(turned.resize((1, turned.height), Image.Resampling.BOX).getdata())
        return sum((255 - value) ** 2 for value in rows)
    coarse = [round(-maximum + i, 2) for i in range(int(maximum * 2) + 1)] + [0.0]
    angle = max(coarse, key=score)
    fine = [round(angle + i * 0.1, 2) for i in range(-6, 7) if abs(angle + i * .1) <= maximum]
    result = max(fine, key=score)
    return result if abs(result) >= .15 else 0.0


def detect_orientation(image, job):
    """Use OSD, retaining small glyphs on a bounded high-resolution retry."""
    from officertools.engine.common import find_tool, run_cmd
    executable = find_tool(["tesseract"])
    if not executable:
        raise RuntimeError("自动朝向需要 Tesseract 和 osd 模型，请使用完整发布包或安装相应组件。")
    data = Path(executable).parent.parent / "tessdata"
    if not data.is_dir():
        data = Path(executable).parent / "tessdata"
    options = []
    if data.is_dir():
        if not (data / "osd.traineddata").is_file():
            raise RuntimeError("缺少 osd.traineddata 自动朝向模型，请更新完整发布包。")
        options = ["--tessdata-dir", str(data)]
    threshold = job.number("orientation-confidence", 5)
    if not math.isfinite(threshold) or threshold < 0:
        raise ValueError("朝向最低置信度必须是大于或等于 0 的数值。")

    def recognize(path, edge):
        sample = image.copy()
        sample.thumbnail((edge, edge))
        sample.save(path, dpi=(200, 200))
        job.checkpoint()
        try:
            output = run_cmd([executable, str(path.resolve()), "stdout", *options,
                              "-l", "osd", "--psm", "0", "--dpi", "200"])
        except RuntimeError as exc:
            if "Too few characters" in str(exc) or "Empty page" in str(exc):
                return None
            raise
        rotation = re.search(r"(?m)^Rotate:\s*(0|90|180|270)\s*$", output)
        confidence = re.search(r"(?m)^Orientation confidence:\s*([0-9.]+)", output)
        if not rotation or not confidence:
            raise RuntimeError("Tesseract 未返回有效的页面朝向。")
        return int(rotation.group(1)), float(confidence.group(1))

    with tempfile.TemporaryDirectory(prefix="officertools-orientation-") as folder:
        path = Path(folder) / "page.png"
        initial = recognize(path, 2400)
        if initial and initial[1] >= threshold:
            return -initial[0], "朝向顺时针校正 {}°（置信度 {:.2f}）".format(*initial)
        reason = ("朝向置信度 {:.2f}".format(initial[1]) if initial else "文字不足")
        # Upscaling cannot recover missing glyph details. Retry only when the
        # first pass discarded at least a quarter of the available resolution.
        if max(image.size) >= 3000:
            detailed = recognize(path, 4000)
            if initial and detailed and initial[0] != detailed[0]:
                return 0, reason + "；高分辨率复核方向不一致，保留原朝向"
            if detailed and detailed[1] >= threshold:
                confirmation = initial
                if confirmation is None and max(image.size) > 3200:
                    confirmation = recognize(path, 3200)
                    if confirmation and confirmation[1] < threshold:
                        confirmation = None
                if confirmation and confirmation[0] == detailed[0]:
                    return -detailed[0], (
                        "朝向顺时针校正 {}°（高分辨率复核置信度 {:.2f}；{}）"
                        .format(*detailed, reason))
            reason += "；高分辨率复核未获一致的充分依据"
    return 0, reason + "，保留原朝向"


def _trim(image, margin):
    from officertools.engine.scan_geometry import content_box
    return image.crop(content_box(image, margin))
