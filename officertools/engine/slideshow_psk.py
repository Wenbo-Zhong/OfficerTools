"""Import the observed PhotoSlideshow ZIP/XML project format.

Original timing and effect names are retained for review. Known percentage
timing fields can be applied independently of the explicit effect mapping.
"""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path, PurePosixPath
import stat
import tempfile
import xml.etree.ElementTree as ET
import zipfile

from PIL import Image

from .common import Job
from .slideshow_compression import DEFAULTS as COMPRESSION_DEFAULTS, settings as compression_settings
from .slideshow_effects import EFFECTS, settings as effect_settings
from .slideshow_layout import DEFAULTS, settings as layout_settings
from .slideshow_project import save_project
from .slideshow_timing import settings as timing_settings

MAX_TOTAL = 512 * 1024 * 1024
MAX_MEMBER = 128 * 1024 * 1024
MUSIC_EXTENSIONS = (".mp3", ".wav", ".wma", ".ogg", ".mid", ".midi", ".flac", ".aac", ".m4a")


@dataclass
class Project:
    path: Path
    digest: str
    configs: dict
    images: list
    music: list
    background: str
    values: dict

    @property
    def effects(self):
        return list(dict.fromkeys(item["effect"] for item in self.images))


def _digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _members(archive):
    files, total = {}, 0
    for item in archive.infolist():
        path = PurePosixPath(item.filename.replace("\\", "/"))
        if (path.is_absolute() or ".." in path.parts or ":" in item.filename
                or "|" in item.filename or "\0" in item.filename
                or stat.S_ISLNK(item.external_attr >> 16)):
            raise ValueError("PSK 含不安全的素材路径：" + item.filename)
        if item.is_dir():
            continue
        if item.file_size > MAX_MEMBER or item.file_size < 0:
            raise ValueError("PSK 单个素材超过 128 MiB。")
        key = str(path).casefold()
        if key in files:
            raise ValueError("PSK 含重复素材路径：" + item.filename)
        files[key] = item
        total += item.file_size
        if len(files) > 20000 or total > MAX_TOTAL:
            raise ValueError("PSK 解包大小超过 512 MiB 或文件数超过 20000。")
    return files


def read_project(path):
    path = Path(path).resolve()
    if path.stat().st_size > MAX_TOTAL:
        raise ValueError("PSK 文件超过 512 MiB。")
    try:
        with zipfile.ZipFile(path) as archive:
            members = _members(archive)
            xmls = [item for key, item in members.items()
                    if PurePosixPath(key).name == "photo_slideshow.xml"]
            if len(xmls) != 1 or xmls[0].file_size > 2 * 1024 * 1024:
                raise ValueError("PSK 必须包含一份有效的 photo_slideshow.xml。")
            content = archive.read(xmls[0])
            if b"<!DOCTYPE" in content.upper() or b"<!ENTITY" in content.upper():
                raise ValueError("PSK 工程 XML 不支持外部实体或文档类型。")
            root = ET.fromstring(content)
            if root.tag != "PhotoSlideshow":
                raise ValueError("不是原版 PhotoSlideshow 工程。")
            if (any(len(root.findall(name)) > 1 for name in ("Configs", "Images", "Musics"))
                    or any(node.tag != "Image" for node in root.findall("./Images/*"))):
                raise ValueError("PSK 包含重复分组或尚未识别的图片记录。")

            by_name = {}
            for key in members:
                by_name.setdefault(PurePosixPath(key).name, []).append(key)
            # A user can re-zip the whole extracted project directory, leaving
            # the XML and its assets together under an extra wrapper folder.
            prefix = xmls[0].filename.replace("\\", "/").casefold()
            prefix = str(PurePosixPath(prefix)).rpartition("/")[0]
            if prefix:
                prefix += "/"

            def member(reference, *, optional=False, alternative=None):
                reference = (reference or "").strip()
                if not reference:
                    if optional:
                        return None
                    raise ValueError("PSK 缺少素材引用。")
                key = str(PurePosixPath(reference.replace("\\", "/"))).casefold()
                if key in members:
                    if prefix and prefix + key in members:
                        raise ValueError("PSK 素材同名不唯一：" + reference)
                    return members[key].filename
                if prefix and prefix + key in members:
                    return members[prefix + key].filename
                # A relocated project can retain its previous extraction root.
                # Match a whole archived subpath, never a partial parent name
                # or a path on the host. Flat demo archives still use basenames.
                matches = by_name.get(PurePosixPath(key).name, [])
                if len(matches) > 1:
                    nested = []
                    for path in matches:
                        relative = path.removeprefix(prefix)
                        if ("/" in path and key.endswith("/" + path)
                                or "/" in relative and key.endswith("/" + relative)):
                            nested.append(path)
                    if len(nested) == 1:
                        return members[nested[0]].filename
                    # Only a second, unambiguous reference to the same name
                    # can settle this tie. Never substitute another asset.
                    if alternative and not nested:
                        other = PurePosixPath(alternative.strip().replace("\\", "/"))
                        if other.name.casefold() == PurePosixPath(key).name:
                            return member(alternative)
                if not matches and optional:
                    return None
                if len(matches) != 1:
                    raise ValueError("PSK 素材缺失或同名不唯一：" + reference)
                return members[matches[0]].filename

            configs = {}
            section = root.find("Configs")
            if section is not None:
                for node in section:
                    if node.tag in configs:
                        raise ValueError("PSK 包含重复设置：" + node.tag)
                    configs[node.tag] = (node.text or "").strip()
            images = []
            for node in root.findall("./Images/Image"):
                reference = node.get("NewImageName")
                other = node.get("NewImage")
                image = member(reference, optional=True, alternative=other) or member(other or reference)
                images.append({"member": image,
                               "effect": (node.text or "").strip(),
                               "original": dict(node.attrib)})
            if not 1 <= len(images) <= 10000:
                raise ValueError("PSK 需要包含 1～10000 张图片。")
            music = []
            for node in root.findall("./Musics/*"):
                if node.tag != "Music":
                    raise ValueError("PSK 包含尚未识别的音乐记录，无法完整导入。")
                # The editor reads NewMusicName, while ShowExecutor builds its
                # playlist from the node text (SL6/SL8). Only use ZIP members.
                reference = (node.get("NewMusicName") or "").strip()
                text = (node.text or "").strip()
                fallback = text if text.lower().endswith(MUSIC_EXTENSIONS) else None
                track = member(reference, optional=True, alternative=fallback)
                if track is None:
                    if not fallback:
                        raise ValueError("PSK 缺少可识别的音乐素材：" + (reference or text))
                    track = member(fallback)
                music.append(track)
            values = dict(DEFAULTS, **COMPRESSION_DEFAULTS)

            def integer(name, default, low, high):
                try:
                    value = int(configs.get(name, str(default)))
                except ValueError:
                    raise ValueError("PSK 设置不是整数：" + name) from None
                if not low <= value <= high:
                    raise ValueError("PSK 设置超出支持范围：" + name)
                return value

            for source, target, default in (
                    ("ImageLoop", "loop", 0), ("MusicLoop", "music-loop", 0),
                    ("Center", "image-center", -1), ("StretchShrink", "image-scale", -1),
                    ("AspectRatio", "image-aspect", -1), ("CompressImage", "image-compress", 0)):
                values[target] = "1" if integer(source, default, -1, 1) else "0"
            for source, target in (("BackgroundColor", "background-color"), ("FrameColor", "border-color")):
                value = integer(source, 0, 0, 0xffffff)
                values[target] = "#{:02x}{:02x}{:02x}".format(value & 255, value >> 8 & 255, value >> 16)
            values["border-width"] = str(integer("FrameWidth", 0, 0, 1000))
            background_mode = integer("BackgroundMode", 0, 0, 3)
            values["background-mode"] = ("tile", "tile", "stretch", "center")[background_mode]
            background = member(configs["BackgroundImage"]) if background_mode and configs.get("BackgroundImage") else ""
            # Effective dimensions are explicit; preset indices vary by version.
            values["image-preset"] = "custom"
            values["image-max-width"] = str(integer("CompressWidth", 1024, 1, 16384))
            values["image-max-height"] = str(integer("CompressHeight", 768, 1, 16384))
    except (zipfile.BadZipFile, ET.ParseError, RuntimeError, NotImplementedError) as exc:
        raise ValueError("无法读取 PSK 工程：" + str(exc)) from exc
    return Project(path, _digest(path), configs, images, music, background, values)


def original_timing(project):
    """Return only complete PSK percentage settings accepted by our playback engine."""
    step, delay, exact = (project.configs.get(key, "") for key in
                          ("ProgressStep", "ProgressInterval", "ExactTiming"))
    if not step.isdecimal() or not delay.isdecimal() or exact not in ("0", "-1", "1"):
        return None
    fields = {"transition-timing": "step", "transition-step": step,
              "transition-delay": delay, "transition-exact": "0" if exact == "0" else "1"}
    try:
        timing_settings(Job("slideshow", fields, project.path.parent))
    except ValueError:
        return None
    return fields


def import_project(project, destination, effect_map, interval, duration, check=lambda: None, *,
                   use_original_timing=False):
    try:
        return _import_project(project, destination, effect_map, interval, duration, check, use_original_timing)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
        from .common import Cancelled
        if isinstance(exc, Cancelled):
            raise
        raise ValueError("无法导入 PSK 工程：" + str(exc)) from exc


def _import_project(project, destination, effect_map, interval, duration, check, use_original_timing):
    """Materialize an explicitly mapped project into a new portable directory."""
    if set(effect_map) != set(project.effects) or any(value not in EFFECTS for value in effect_map.values()):
        raise ValueError("请为每一种原版效果选择导入后的转场。")
    destination = Path(destination).resolve()
    if destination.exists():
        raise ValueError("导入目录已存在，请选择一个新目录。")
    if _digest(project.path) != project.digest:
        raise ValueError("原 PSK 文件已改变，请重新打开工程。")
    values = dict(project.values, title=project.path.stem, interval=str(interval),
                  transition="cut", **{"transition-duration": str(duration)})
    if use_original_timing:
        timing = original_timing(project)
        if timing is None:
            raise ValueError("PSK 的转场步进参数不完整或超出支持范围，请改用自定义时长。")
        values.update(timing)
    # Job creates its output directory. Validation must use an existing directory,
    # otherwise a failed import would leave an empty destination behind.
    validation_dir = project.path.parent
    effect_settings(Job("slideshow", dict(values, transition="fade"), validation_dir))
    for effect in effect_map.values():
        effect_settings(Job("slideshow", dict(values, transition=effect), validation_dir))
    compression_settings(Job("slideshow", values, validation_dir))
    layout_settings(Job("slideshow", values, validation_dir))
    check()
    destination.parent.mkdir(parents=True, exist_ok=True)
    # No directory or queue survives a failed import. Never overwrite existing assets.
    with tempfile.TemporaryDirectory(prefix=".psk-import-", dir=destination.parent) as temporary:
        stage = Path(temporary) / "project"
        stage.mkdir()
        with zipfile.ZipFile(project.path) as archive:
            members = _members(archive)
            xml = next(item for key, item in members.items() if PurePosixPath(key).name == "photo_slideshow.xml")
            (stage / "原版工程.xml").write_bytes(archive.read(xml))

            def extract(name, prefix, image=False):
                basename = PurePosixPath(name.replace("\\", "/")).name
                output = stage / (prefix + basename)
                with archive.open(name) as source, output.open("xb") as target:
                    while block := source.read(1024 * 1024):
                        check()
                        target.write(block)
                if image:
                    try:
                        with Image.open(output) as source:
                            if max(source.size) > 16384:
                                raise ValueError("图片边长超过 16384 像素")
                            source.verify()
                        with Image.open(output) as source:
                            source.load()
                    except (OSError, ValueError, Image.DecompressionBombError) as exc:
                        raise ValueError("PSK 图片无法解码：" + basename) from exc
                check()
                return output

            files, custom = [], []
            for index, item in enumerate(project.images):
                file = extract(item["member"], "image-{:05d}-".format(index+1), image=True)
                files.append(file)
                transition = effect_map[item["effect"]]
                custom.append({"file": str(file), "transition": transition,
                               "psk-origin": f"{project.digest}:{index+1}:{transition}"})
            music = [extract(name, "music-{:05d}-".format(index+1)) for index, name in enumerate(project.music)]
            background = extract(project.background, "background-", image=True) if project.background else None
        values.update(files="|".join(str(path) for path in files),
                      music="|".join(str(path) for path in music),
                      **{"background-image": str(background) if background else "",
                         "slide-settings": json.dumps(custom, ensure_ascii=False), "image-edits": "[]"})
        save_project(stage / "project.json", values)
        (stage / "原版工程参数.json").write_text(json.dumps(
            {"source": project.path.name, "sha256": project.digest, "configs": project.configs,
             "images": project.images, "music": project.music, "effect_map": effect_map,
             "imported_interval": str(interval), "imported_duration": str(duration),
             "transition_timing": values.get("transition-timing", "duration"),
             "scope": "已导入素材和布局。每张时长和转场效果由用户指定，未复现原版线程与叠绘。"},
            ensure_ascii=False, indent=2), encoding="utf-8")
        check()
        stage.rename(destination)
    from .slideshow_project import load_project
    return load_project(destination / "project.json")
