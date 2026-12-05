"""FFmpeg slideshow export using each incoming slide's transition and duration."""
import os
import tempfile
from pathlib import Path
from .common import Result, find_tool, run_cmd, safe_stem, unique
from .slideshow_effects import slides, xfade
from .slideshow_audio import prepare
from .slideshow_layout import settings as layout_settings, open_image, compose
from .slideshow_edits import prepared_image


def export(job):
    encoder = find_tool(["ffmpeg"])
    if not encoder:
        raise RuntimeError("未找到 FFmpeg，请安装或使用内置 FFmpeg 的完整发布包。")
    items = slides(job)
    layout = layout_settings(job)
    background = open_image(layout["background-image"]) if layout["background-image"] else None
    width, height = (int(job.number(key, default)) for key, default in (("width", 1920), ("height", 1080)))
    fps = int(job.number("fps", 25))
    if (not 2 <= width <= 7680 or not 2 <= height <= 4320 or width % 2 or height % 2
            or not 1 <= fps <= 60):
        raise ValueError("视频尺寸须为偶数（最大 7680×4320），帧率 1～60。")
    for item in items:
        item["interval"] = max(1, round(item["interval"] * fps)) / fps
        item["duration"] = max(1, round(item["duration"] * fps)) / fps if item["duration"] else 0
        if item["duration"] >= item["interval"]:
            raise ValueError("当前帧率下转场不足一帧或占满整张时长，请提高帧率或每张时长。")
    duration = sum(item["interval"] for item in items)
    dest = unique(job.outdir / (safe_stem(Path(job.opt("title", "幻灯片"))) + ".mp4"))
    with tempfile.TemporaryDirectory(prefix=".slides-", dir=job.outdir) as temporary:
        folder = Path(temporary)
        listing = []
        for index, item in enumerate(items):
            job.checkpoint(index * 25 / len(items), "准备图片：" + item["file"].name)
            image = prepared_image(item, job.checkpoint)
            compose(image, (width, height), layout, background).save(folder / ("{:06d}.png".format(index)))
            listing.extend(("file '{:06d}.png'".format(index), "duration {:.10f}".format(item["interval"])))
        listing.append("file '{:06d}.png'".format(len(items) - 1))
        manifest = folder / "frames.txt"
        manifest.write_text("\n".join(listing) + "\n", encoding="utf-8")
        audio = prepare(job, folder)
        staged = folder / "video.mp4"
        args = [encoder, "-hide_banner", "-y"]
        animated = any(item["effect"] != "cut" for item in items[1:])
        if animated:
            for index, item in enumerate(items):
                extra = max(1 / fps, items[index + 1]["duration"]) if index + 1 < len(items) else 0
                args += ["-loop", "1", "-framerate", str(fps), "-t", str(item["interval"] + extra),
                         "-i", str(folder / ("{:06d}.png".format(index)))]
        else:
            args += ["-f", "concat", "-safe", "1", "-i", str(manifest)]
        if audio:
            if job.flag("music-loop", True):
                args += ["-stream_loop", "-1"]
            args += ["-i", str(audio)]
        if animated:
            filters = ["[{}:v]settb=AVTB,setpts=PTS-STARTPTS,format=yuv444p[v{}]".format(i, i)
                       for i in range(len(items))]
            previous, offset = "v0", 0
            for index in range(1, len(items)):
                item = items[index]
                offset += items[index - 1]["interval"]
                label = "x{}".format(index)
                effect = xfade(item["effect"])
                filters.append("[{}][v{}]xfade=transition={}:duration={}:offset={}[{}]".format(
                    previous, index, effect, max(1 / fps, item["duration"]), offset, label))
                previous = label
            args += ["-filter_complex_threads", "1", "-filter_complex", ";".join(filters), "-map", "[" + previous + "]"]
        else:
            args += ["-map", "0:v:0", "-vf", "fps={}:round=near".format(fps)]
        if audio:
            args += ["-map", "{}:a:0".format(len(items) if animated else 1), "-c:a", "aac", "-b:a", "192k"]
        else:
            args += ["-an"]
        args += ["-t", str(duration), "-r", str(fps), "-c:v", "libx264", "-pix_fmt", "yuv420p",
                 "-movflags", "+faststart", str(staged)]
        job.checkpoint(25, "正在编码 MP4…")
        run_cmd(args, cwd=str(folder))
        job.checkpoint(100, "视频已生成")
        os.replace(staged, dest)
    return Result("已导出 {} 张幻灯片，视频时长 {:.2f} 秒。MP4 保存一次完整播放；循环由视频播放器控制。".format(len(items), duration), [dest])
