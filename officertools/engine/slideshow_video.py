"""FFmpeg slideshow export using each incoming slide's transition and duration."""
import os
import tempfile
from pathlib import Path
from .common import Result, find_tool, run_cmd, safe_stem, unique
from .slideshow_effects import slides, preview_frame
from .slideshow_audio import prepare
from .slideshow_layout import settings as layout_settings, open_image, compose
from .slideshow_edits import prepared_image
from .slideshow_timing import sample_progress
from .slideshow_random import prepare as prepare_random
from .slideshow_uneven import UnevenTransition
from .slideshow_pixelate import PixelateTransition, validate_size


def frames(job, items, size, layout, background, fps):
    """Keep only adjacent slides and one transient frame; never stage raw video."""
    total = sum(item["frames"] for item in items)
    previous, current, emitted, random_state = None, None, 0, None
    try:
        for item in items:
            sampled_callbacks = 0
            job.checkpoint(message="准备图片：" + item["file"].name)
            with prepared_image(item, job.checkpoint) as source:
                current = compose(source, size, layout, background)
            still = current.tobytes()
            if previous is not None and item["transition-frames"]:
                random_state = prepare_random(item["effect"], current, job.checkpoint, before=previous)
            for index in range(item["frames"]):
                job.checkpoint()
                if emitted % fps == 0:
                    job.checkpoint(5 + emitted * 95 / total, "正在编码 MP4…")
                if previous is not None and item["effect"] != "cut" and index < item["transition-frames"]:
                    timing = item.get("timing", {})
                    if isinstance(random_state, (UnevenTransition, PixelateTransition)) and timing.get("mode") == "step":
                        # A video frame may span several ideal timer callbacks.
                        # Advance every changed original percentage, even when
                        # its frame is not sampled by the output frame rate.
                        callbacks = min((100+timing["step"]-1)//timing["step"],
                                        index*1000//(fps*timing["delay"]))
                        for callback in range(sampled_callbacks+1, callbacks+1):
                            random_state.update(min(100, callback*timing["step"])/100)
                        sampled_callbacks = callbacks
                    progress = (sample_progress(timing, index, fps) if timing.get("mode") == "step"
                                else index / item["transition-frames"])
                    if isinstance(random_state, (UnevenTransition, PixelateTransition)) and timing.get("mode") != "step":
                        random_state.update_duration(progress)
                    with preview_frame(previous, current, item["effect"], progress, random_state) as image:
                        yield image.tobytes()
                else:
                    yield still
                emitted += 1
                if random_state is not None and index+1 >= item["transition-frames"]:
                    random_state.close()
                    random_state = None
            if random_state is not None:
                random_state.close()
                random_state = None
            if previous is not None:
                previous.close()
            previous = current
    finally:
        if random_state is not None:
            random_state.close()
        if previous is not None:
            previous.close()
        if current is not None and current is not previous:
            current.close()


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
    if any(item["effect"] == "pixelate" for item in items):
        validate_size((width, height))
    for index, item in enumerate(items):
        item["frames"] = max(1, round(item["interval"] * fps))
        item["transition-frames"] = max(1, round(item["duration"] * fps)) if item["duration"] else 0
        if item["timing"]["mode"] == "step":
            # First image is already displayed. Later images transition first,
            # then retain their full hold time; video uses ideal periodic ticks.
            ticks = (100 + item["timing"]["step"] - 1) // item["timing"]["step"]
            item["transition-frames"] = ((ticks * item["timing"]["delay"] * fps + 999) // 1000
                                         if index and item["effect"] != "cut" else 0)
            item["frames"] += item["transition-frames"]
        elif item["transition-frames"] >= item["frames"]:
            raise ValueError("当前帧率下转场不足一帧或占满整张时长，请提高帧率或每张时长。")
    duration = sum(item["frames"] for item in items) / fps
    dest = unique(job.outdir / (safe_stem(Path(job.opt("title", "幻灯片"))) + ".mp4"))
    with tempfile.TemporaryDirectory(prefix=".slides-", dir=job.outdir) as temporary:
        folder = Path(temporary)
        audio = prepare(job, folder)
        staged = folder / "video.mp4"
        args = [encoder, "-hide_banner", "-y", "-f", "rawvideo", "-pixel_format", "rgb24",
                "-video_size", "{}x{}".format(width, height), "-framerate", str(fps), "-i", "pipe:0"]
        if audio:
            if job.flag("music-loop", True):
                args += ["-stream_loop", "-1"]
            args += ["-i", str(audio)]
        args += ["-map", "0:v:0"]
        if audio:
            args += ["-map", "1:a:0", "-c:a", "aac", "-b:a", "192k"]
        else:
            args += ["-an"]
        args += ["-t", str(duration), "-r", str(fps), "-c:v", "libx264", "-pix_fmt", "yuv420p",
                 "-threads", str(min(8, os.cpu_count() or 1)),
                 "-movflags", "+faststart", str(staged)]
        job.checkpoint(5, "正在编码 MP4…")
        run_cmd(args, cwd=str(folder),
                input_chunks=frames(job, items, (width, height), layout, background, fps))
        job.checkpoint(100, "视频已生成")
        os.replace(staged, dest)
    note = ("步进转场按固定间隔的理想回调采样，转场完成后再停留；"
            if any(item["timing"]["mode"] == "step" for item in items) else "")
    return Result("已导出 {} 张幻灯片，视频时长 {:.2f} 秒。{}MP4 保存一次完整播放；循环由视频播放器控制。".format(len(items), duration, note), [dest])
