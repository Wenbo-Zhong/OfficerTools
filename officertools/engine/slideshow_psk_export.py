"""Write the observed PSK container with explicitly chosen original effects.

The template supplies display/threading fields. A uniform percentage clock
can be carried across without guessing a conversion from duration mode.
"""
import os
from pathlib import Path, PureWindowsPath
import re
import tempfile
import xml.etree.ElementTree as ET
import zipfile

from .common import Job
from .slideshow_compression import settings as compression_settings
from .slideshow_edits import prepared_image
from .slideshow_effects import slides, music_files
from .slideshow_layout import open_image, settings as layout_settings
from .slideshow_psk import MAX_MEMBER, MAX_TOTAL, MUSIC_EXTENSIONS, _digest, read_project

TIMING_FIELDS = ("DisplayInterval", "ProgressStep", "ProgressInterval")


def shared_steps(items):
    """PSK stores one clock per project. Do not silently copy just the first one."""
    clock = items[0]["timing"]
    if clock["mode"] != "step" or any(item["timing"] != clock for item in items[1:]):
        return {}
    return {"ProgressStep": str(clock["step"]), "ProgressInterval": str(clock["delay"]),
            "ExactTiming": "-1" if clock["exact"] else "0"}


def extraction_directory(template):
    """Suggest only the directory actually recorded by this template."""
    directories = {str(PureWindowsPath(fields.get("NewImage") or fields.get("NewImageName", "")).parent)
                   for fields in (item["original"] for item in template.images)}
    if len(directories) == 1:
        directory = directories.pop()
        if PureWindowsPath(directory).is_absolute():
            return directory
    return ""


def export_project(template, destination, values, original_effects, directory, timing=None,
                   check=lambda: None):
    """Package the current queue; failed/cancelled writes preserve the destination."""
    destination = Path(destination).resolve()
    directory = PureWindowsPath(directory)
    if (not directory.is_absolute() or ".." in directory.parts
            or any(c in str(directory) for c in ("\0", "|", "<", ">", '"', "*", "?"))
            or any(":" in part or part.endswith((".", " ")) for part in directory.parts[1:])):
        raise ValueError("请填写原版在 Windows 上的完整工程解包目录。")
    if _digest(template.path) != template.digest:
        raise ValueError("原版 PSK 样板已改变，请重新选择。")
    job = Job("slideshow", dict(values), destination.parent)
    items = slides(job)
    music = music_files(job)
    layout = layout_settings(job)
    bounds = compression_settings(job)
    if (not isinstance(original_effects, list) or len(original_effects) != len(items)
            or any(effect not in template.effects for effect in original_effects)):
        raise ValueError("请为每张图片选择样板中实际记录的原版效果。")
    if layout["background-image"] and layout["background-mode"] not in ("tile", "stretch", "center"):
        raise ValueError("PSK 背景图片仅支持平铺、拉伸或居中，请先调整背景设置。")
    inputs = [item["file"].resolve() for item in items] + [path.resolve() for path in music]
    if layout["background-image"]:
        inputs.append(Path(layout["background-image"]).resolve())
    if destination in inputs or destination == template.path:
        raise ValueError("PSK 导出文件不能覆盖样板或输入素材。")
    configs = dict(template.configs)
    configs.update(shared_steps(items))
    if timing is None:
        timing = {}
    if not isinstance(timing, dict) or not set(timing) <= {*TIMING_FIELDS, "ExactTiming"}:
        raise ValueError("原版计时字段无效。")
    if "ExactTiming" in timing:
        if timing["ExactTiming"] not in ("0", "1", "-1"):
            raise ValueError("原版精确计时须为开启或关闭。")
        configs["ExactTiming"] = "0" if timing["ExactTiming"] == "0" else "-1"
    for key in TIMING_FIELDS:
        raw = timing.get(key, configs.get(key))
        try:
            if not isinstance(raw, str) or not re.fullmatch(r"[0-9]+", raw.strip()):
                raise ValueError
            value = int(raw)
        except (ValueError, TypeError):
            raise ValueError("原版计时须为整数：" + key) from None
        if not 0 <= value <= 2147483647 or (key == "ProgressStep" and not 1 <= value <= 100):
            raise ValueError("原版计时超出支持范围：" + key)
        configs[key] = str(value)
    for source, target in (("loop", "ImageLoop"), ("music-loop", "MusicLoop"),
                           ("image-center", "Center"), ("image-scale", "StretchShrink"),
                           ("image-aspect", "AspectRatio")):
        configs[target] = "-1" if job.flag(source, source in ("image-center", "image-scale", "image-aspect")) else "0"
    for source, target in (("background-color", "BackgroundColor"), ("border-color", "FrameColor")):
        red, green, blue = bytes.fromhex(layout[source][1:])
        configs[target] = str(red | green << 8 | blue << 16)
    configs["FrameWidth"] = str(layout["border-width"])
    # Edits/compression are materialized once in the archive, never reapplied.
    configs["CompressImage"] = "0"
    if bounds:
        configs["CompressWidth"], configs["CompressHeight"] = map(str, bounds)
    configs["BackgroundMode"] = str({"tile": 1, "stretch": 2, "center": 3}[layout["background-mode"]]
                                    if layout["background-image"] else 0)
    configs["BackgroundImage"] = ""
    check()
    with tempfile.TemporaryDirectory(prefix=".psk-export-", dir=destination.parent) as temporary:
        stage = Path(temporary)
        root = ET.Element("PhotoSlideshow")
        config_node = ET.SubElement(root, "Configs")
        image_node = ET.SubElement(root, "Images")
        music_node = ET.SubElement(root, "Musics")
        assets, total = [], 0

        def retain(path, name):
            nonlocal total
            source_stat = path.stat()
            size = source_stat.st_size
            if size > MAX_MEMBER:
                raise ValueError("PSK 单个素材超过 128 MiB：" + name)
            total += size
            if total > MAX_TOTAL - 2 * 1024 * 1024:
                raise ValueError("PSK 素材合计超过支持的 512 MiB。")
            assets.append((path, name, source_stat))
            return str(directory / name)

        for index, (item, effect) in enumerate(zip(items, original_effects), 1):
            check()
            name = "image-{:05d}.png".format(index)
            output = stage / name
            prepared_image(item, check).save(output, "PNG")
            reference = retain(output, name)
            ET.SubElement(image_node, "Image", OldImage=item["file"].name,
                          NewImage=reference, NewImageName=reference).text = effect
        for index, source in enumerate(music, 1):
            check()
            # Keep encoded audio intact. The original decoder owns validation.
            suffix = source.suffix.lower()
            if suffix not in MUSIC_EXTENSIONS:
                raise ValueError("PSK 音乐文件需要可识别的音频扩展名：" + source.name)
            name = "music-{:05d}".format(index) + suffix
            reference = retain(source, name)
            # Original verification compares the literal "No". Do not mark new
            # music as verified by Windows merely because it decodes on this host.
            # ShowExecutor reads the text, so point both forms at the packed
            # track even when two input folders contain the same filename.
            ET.SubElement(music_node, "Music", OldMusic=source.name,
                          NewMusicName=reference, Verified="No").text = reference
        if layout["background-image"]:
            check()
            output = stage / "background.png"
            open_image(layout["background-image"]).save(output, "PNG")
            configs["BackgroundImage"] = retain(output, output.name)
        for key, value in configs.items():
            ET.SubElement(config_node, key).text = value
        content = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        if len(content) > 2 * 1024 * 1024:
            raise ValueError("PSK 工程 XML 超过 2 MiB。")
        output = stage / "project.psk"
        with zipfile.ZipFile(output, "w", allowZip64=False) as archive:
            for path, name, expected_stat in assets:
                info = zipfile.ZipInfo(name)
                info.file_size = expected_stat.st_size
                # Original demo stores images without ZIP compression.
                with path.open("rb") as source, archive.open(info, "w") as target:
                    def fingerprint(value):
                        return value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns
                    expected = fingerprint(expected_stat)
                    opened = os.fstat(source.fileno())
                    if fingerprint(opened) != expected:
                        raise ValueError("导出期间素材已改变，请重新导出：" + path.name)
                    copied = 0
                    while block := source.read(1024 * 1024):
                        check()
                        copied += len(block)
                        if copied > info.file_size:
                            raise ValueError("导出期间素材已改变，请重新导出：" + path.name)
                        target.write(block)
                    if copied != info.file_size:
                        raise ValueError("导出期间素材已改变，请重新导出：" + path.name)
                    # Windows Python can report creation time via stat and
                    # change time via fstat. Compare each to its own baseline.
                    finished = os.fstat(source.fileno())
                    current = path.stat()
                    if (fingerprint(finished) != expected or fingerprint(current) != expected
                            or opened.st_ctime_ns != finished.st_ctime_ns
                            or expected_stat.st_ctime_ns != current.st_ctime_ns):
                        raise ValueError("导出期间素材已改变，请重新导出：" + path.name)
            archive.writestr("photo_slideshow.xml", content, compress_type=zipfile.ZIP_DEFLATED)
        check()
        # Validate every reference before publishing the complete archive.
        result = read_project(output)
        if len(result.images) != len(items) or len(result.music) != len(music):
            raise ValueError("PSK 打包后素材数量不一致。")
        check()
        os.replace(output, destination)
    return destination
