"""Save ordered slideshow inputs and settings using portable relative paths."""
import json
import os
from pathlib import Path
from .slideshow_layout import DEFAULTS
from .slideshow_compression import DEFAULTS as COMPRESSION_DEFAULTS
from .slideshow_timing import DEFAULTS as TIMING_DEFAULTS

SETTINGS = {"title", "interval", "format", "width", "height", "fps", "transition", "transition-duration",
            "loop", "music-loop"} | (set(DEFAULTS) - {"background-image"}) | set(COMPRESSION_DEFAULTS) | set(TIMING_DEFAULTS)


def save_project(path, values):
    path = Path(path).resolve()
    files = [Path(item).resolve() for item in values.get("files", "").split("|") if item]
    music = [Path(item).resolve() for item in values.get("music", "").split("|") if item]
    background = Path(values["background-image"]).resolve() if values.get("background-image") else None
    if not files:
        raise ValueError("请先添加幻灯片图片。")
    missing = [str(item) for item in files + music + ([background] if background else []) if not item.is_file()]
    if missing:
        raise ValueError("找不到素材：\n" + "\n".join(missing[:12]))
    def reference(item):
        try:
            return os.path.relpath(item, path.parent)
        except ValueError:  # Different Windows drive.
            return str(item)
    from .slideshow_effects import overrides
    from .slideshow_edits import edits
    custom = overrides(values.get("slide-settings", ""))
    image_edits = edits(values.get("image-edits", ""))
    data = {"type": "OfficerTools-slideshow", "version": 6,
            "files": [reference(item) for item in files], "music": [reference(item) for item in music],
            "background": reference(background) if background else "",
            "slides": [dict(file=reference(item), **custom[str(item)])
                       for item in dict.fromkeys(files) if str(item) in custom],
            "edits": [dict(file=reference(item), operations=image_edits[str(item)])
                      for item in dict.fromkeys(files) if str(item) in image_edits],
            "settings": {key: value for key, value in values.items() if key in SETTINGS}}
    # Version 6 readers only accept a fixed set of keys per slide. Keep the
    # optional provenance outside those records and use the same relative path.
    origins = {item["file"]: item.pop("psk-origin") for item in data["slides"] if "psk-origin" in item}
    if origins:
        data["psk-origins"] = origins
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def load_project(path):
    path = Path(path).resolve()
    data = json.loads(path.read_text("utf-8-sig"))
    if (not isinstance(data, dict) or data.get("type") != "OfficerTools-slideshow" or data.get("version") not in (1, 2, 3, 4, 5, 6)
            or not isinstance(data.get("files"), list) or not data["files"]
            or any(not isinstance(item, str) or not item or "|" in item for item in data["files"])
            or not isinstance(data.get("settings"), dict)
            or not set(data["settings"]) <= SETTINGS
            or any(not isinstance(value, str) for value in data["settings"].values())):
        raise ValueError("不是有效的幻灯片工程文件。")
    version = data["version"]
    music = data.get("music")
    if version == 1 and isinstance(music, str):
        music = [music] if music else []
    if (not isinstance(music, list) or any(
            not isinstance(item, str) or not item or "|" in item for item in music)):
        raise ValueError("工程的音乐队列无效。")
    def absolute(item):
        return (path.parent / item).resolve()
    files = [absolute(item) for item in data["files"]]
    music = [absolute(item) for item in music]
    background = data.get("background", "") if version >= 3 else ""
    if not isinstance(background, str) or "|" in background:
        raise ValueError("工程的背景图片无效。")
    background = absolute(background) if background else None
    custom = data.get("slides", []) if version >= 2 else []
    from .slideshow_effects import overrides
    # Validate the portable records before converting paths.
    overrides(json.dumps(custom))
    origins = data.get("psk-origins", {})
    if not isinstance(origins, dict) or not set(origins) <= {item["file"] for item in custom}:
        raise ValueError("PSK 来源记录引用了逐张设置以外的文件。")
    if origins:
        for item in custom:
            if item["file"] in origins:
                item["psk-origin"] = origins[item["file"]]
        overrides(json.dumps(custom))
    custom = [dict(item, file=str(absolute(item["file"]))) for item in custom]
    if any(Path(item["file"]) not in files for item in custom):
        raise ValueError("逐张设置引用了工程图片队列以外的文件。")
    from .slideshow_edits import edits
    image_edits = data.get("edits", []) if version >= 4 else []
    edits(json.dumps(image_edits))
    image_edits = [dict(item, file=str(absolute(item["file"]))) for item in image_edits]
    edits(json.dumps(image_edits))
    if any(Path(item["file"]) not in files for item in image_edits):
        raise ValueError("图片编辑引用了工程图片队列以外的文件。")
    missing = [str(item) for item in files + music + ([background] if background else []) if not item.is_file()]
    if missing:
        raise ValueError("工程引用的素材不存在；请恢复素材与工程的相对位置：\n" + "\n".join(missing[:12]))
    return dict(dict(DEFAULTS, **COMPRESSION_DEFAULTS, **TIMING_DEFAULTS, loop="1", **{"music-loop": "1"}), **data["settings"],
                files="|".join(str(item) for item in files),
                music="|".join(str(item) for item in music),
                **{"background-image": str(background) if background else "",
                   "slide-settings": json.dumps(custom, ensure_ascii=False),
                   "image-edits": json.dumps(image_edits, ensure_ascii=False)})
