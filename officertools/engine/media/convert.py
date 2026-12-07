"""Convert operations."""
from __future__ import annotations

from officertools.engine.common import Job, Result, run_cmd, safe_stem
from .common import _ffmpeg

def audio_convert(job: Job) -> Result:
    ffmpeg = _ffmpeg()
    fmt = job.opt("fmt") or "mp3"
    outputs = []
    paths=job.files()
    for n,path in enumerate(paths):
        job.checkpoint(n*100/len(paths),path.name)
        dest = job.outdir / (safe_stem(path) + "." + fmt)
        args=[ffmpeg,"-y","-i",str(path)]
        if job.number("start",0)>0: args += ["-ss",job.opt("start")]
        if job.number("duration",0)>0: args += ["-t",job.opt("duration")]
        if job.number("bitrate",0)>0 and fmt not in ("wav","flac"): args += ["-b:a",job.opt("bitrate")+"k"]
        if job.number("sample-rate",0)>0: args += ["-ar",job.opt("sample-rate")]
        if job.number("channels",0)>0: args += ["-ac",job.opt("channels")]
        run_cmd(args+[str(dest)])
        outputs.append(dest)
    return Result("已转换 {} 个音频。".format(len(outputs)), outputs)


def video_convert(job: Job) -> Result:
    ffmpeg = _ffmpeg()
    fmt = job.opt("fmt") or "mp4"
    outputs = []
    paths=job.files()
    for n,path in enumerate(paths):
        job.checkpoint(n*100/len(paths),path.name)
        dest = job.outdir / (safe_stem(path) + "." + fmt)
        args=[ffmpeg,"-y","-i",str(path)]
        if job.number("start",0)>0: args += ["-ss",job.opt("start")]
        if job.number("duration",0)>0: args += ["-t",job.opt("duration")]
        width=int(job.number("width",0))
        if width>0:
            if width%2: raise RuntimeError("输出宽度需为偶数。")
            args += ["-vf","scale={}:-2".format(width)]
        if job.number("fps",0)>0: args += ["-r",job.opt("fps")]
        if fmt in ("mp4","mkv","mov"):
            args += ["-c:v","libx264","-crf",str(max(0,min(51,int(job.number("crf",23))))),"-pix_fmt","yuv420p"]
        run_cmd(args+[str(dest)])
        outputs.append(dest)
    return Result("已转换 {} 个视频。".format(len(outputs)), outputs)
