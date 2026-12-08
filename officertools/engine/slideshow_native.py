"""Create standalone PE executables, using the bundled native player."""
import io
import os
import shutil
import struct
import tempfile
from pathlib import Path

from officertools.paths import application_root
from .common import Result, safe_stem, unique
from .slideshow_effects import EFFECTS, settings, slides
from .slideshow_rules import RULESET_TAG, PLAYER_FORMAT
from .slideshow_audio import prepare
from .slideshow_layout import settings as layout_settings, BACKGROUND_MODES, open_image
from .slideshow_edits import prepared_image


def player_template():
    root = application_root()
    for path in (root / "vendor/slideshow/player.exe", root / ".toolchain/slideshow/player.exe"):
        if path.is_file():
            if path.read_bytes()[:2] != b"MZ":
                raise RuntimeError("幻灯片播放组件损坏，请重新安装完整包。")
            if PLAYER_FORMAT not in path.read_bytes():
                raise RuntimeError("幻灯片播放组件需更新以支持原版步进计时；请重新构建组件或安装最新完整包。")
            if RULESET_TAG.encode("utf-16le") not in path.read_bytes():
                raise RuntimeError("幻灯片播放组件需更新共享转场规则；请重新构建组件或安装最新完整包。")
            if not (path.parent / "source.zip").is_file():
                raise RuntimeError("幻灯片组件缺少随附源码与许可，请重新构建组件或安装完整包。")
            return path
    raise RuntimeError("缺少 EXE/SCR 播放组件。请使用完整发布包；源码运行时先执行 python -m officertools_build.prepare_slideshow。")


def export(job):
    fmt = job.opt("format")
    if fmt not in ("exe", "scr"):
        raise ValueError("请选择 EXE 或 SCR 格式。")
    seconds, effect, transition = settings(job)
    template = player_template()
    items = slides(job)
    layout = layout_settings(job)
    title = job.opt("title", "幻灯片")
    encoded_title = title.encode("utf-8")
    if len(encoded_title) > 4096:
        raise ValueError("幻灯片标题过长。")
    dest = unique(job.outdir / (safe_stem(Path(title)) + "." + fmt))
    sources = unique(job.outdir / (dest.stem + "_源码与许可.zip"))
    with tempfile.TemporaryDirectory(prefix=".slides-", dir=job.outdir) as work:
        work = Path(work)
        audio = b""
        wav = prepare(job, work)
        if wav:
            audio = wav.read_bytes()
        background = b""
        if layout["background-image"]:
            png = io.BytesIO()
            open_image(layout["background-image"]).save(png, format="PNG")
            background = png.getvalue()
        staged = work / "player.exe"
        with staged.open("wb") as out:
            out.write(template.read_bytes())
            start = out.tell()
            flags = int(job.flag("loop", True)) | (int(job.flag("music-loop", True)) << 1)
            out.write(struct.pack("<IIIIIII", len(items), round(seconds * 1000), len(encoded_title), len(audio),
                                  EFFECTS.index(effect), round(transition*1000), flags))
            layout_flags = sum(int(layout[key]) << bit for bit, key in enumerate(
                ("image-center", "image-scale", "image-aspect")))
            out.write(struct.pack("<6I", 0xff000000 | int(layout["background-color"][1:], 16),
                                  0xff000000 | int(layout["border-color"][1:], 16), layout["border-width"],
                                  layout_flags, BACKGROUND_MODES.index(layout["background-mode"]), len(background)))
            out.write(encoded_title)
            out.write(audio)
            out.write(background)
            for index, item in enumerate(items):
                source = item["file"]
                job.checkpoint(index * 95 / len(items), "嵌入图片：" + source.name)
                png = io.BytesIO()
                prepared_image(item, job.checkpoint).save(png, format="PNG", optimize=bool(item["compression"]))
                data = png.getvalue()
                timing = item["timing"]
                out.write(struct.pack("<8I", round(item["interval"] * 1000), EFFECTS.index(item["effect"]),
                                      round(item["duration"] * 1000), int(timing["mode"] == "step"),
                                      timing["step"], timing["delay"], int(timing["exact"]), len(data)))
                out.write(data)
                if out.tell() - start > 1024 ** 3:
                    raise ValueError("嵌入素材超过 1 GB，请减少图片或音乐时长。")
            length = out.tell() - start
            out.write(PLAYER_FORMAT + struct.pack("<Q", length))
        job.checkpoint(100, "原生幻灯片已生成")
        shutil.copy2(template.parent / "source.zip", work / "source.zip")
        os.replace(staged, dest)
        os.replace(work / "source.zip", sources)
    return Result("已导出 Windows x64 {}，图片和音乐均嵌入文件。{}".format(fmt.upper(),
        "支持 /s 播放、/p 预览、/c 设置说明；鼠标或键盘可退出屏保。" if fmt == "scr"
        else "窗口提供翻页、暂停、全屏和退出；也可用方向键、空格、F11、Esc。")
        + "分享时请一并提供随附源码与许可 ZIP。", [dest, sources])
