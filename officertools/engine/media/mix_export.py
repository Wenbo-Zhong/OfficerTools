"""Two file inputs use exactly the same signed-16 mixer as recording."""
from __future__ import annotations

import math
from officertools.engine.common import Job, Result, run_cmd, unique
from .audio_mixer import audio_graph
from .common import _ffmpeg
from .recording_output import probe_media, media_duration


def audio_mix(job: Job) -> Result:
    first, second = job.file("first"), job.file("second")
    delay = job.number("second-delay", 0)
    if not math.isfinite(delay) or delay < 0:
        raise ValueError("第二路延迟必须是大于等于 0 的秒数。")
    sources, durations = [], []
    for index, path in enumerate((first, second)):
        info = probe_media(path)
        audio = [stream for stream in info["streams"] if stream["codec_type"] == "audio"]
        if not audio:
            raise ValueError("输入文件没有声音：" + str(path))
        sources.append((f"{index}:a:0", int(audio[0]["channels"])))
        durations.append(media_duration(info, audio[0]) + (delay if index else 0))
    duration = max(durations)
    target = unique(job.outdir / "mixed.wav")
    # File timelines begin at zero; the requested delay is retained in PTS.
    run_cmd([_ffmpeg(), "-hide_banner", "-y", "-i", str(first),
             "-itsoffset", str(delay), "-i", str(second),
             "-filter_complex", audio_graph(sources, duration),
             "-map", "[mixed]", "-c:a", "pcm_s16le", str(target)])
    return Result("已按原版两路混音公式保存；两路统一为 48 kHz 立体声。", [target])
