"""Decode an ordered music queue once for native and video exports."""
import wave
from pathlib import Path

from .common import find_tool, run_cmd
from .slideshow_effects import music_files


def encoder():
    tool = find_tool(["ffmpeg"])
    if not tool:
        raise RuntimeError("处理背景音乐需要 FFmpeg，请使用完整发布包或安装 FFmpeg。")
    return tool


def validate(job):
    files = music_files(job)
    if not files:
        raise ValueError("请先添加背景音乐。")
    command = encoder()
    for i, path in enumerate(files):
        job.checkpoint(i * 100 / len(files), "验证音乐：" + path.name)
        run_cmd([command, "-v", "error", "-xerror", "-i", str(path),
                 "-map", "0:a:0", "-vn", "-f", "null", "-"])
    return "已完整解码验证 {} 首音乐，播放顺序与队列一致。".format(len(files))


def prepare(job, folder, max_seconds=3600):
    """A single PCM queue keeps boundaries and non-looping playback consistent."""
    files = music_files(job)
    if not files:
        return None
    command = encoder()
    destination = Path(folder) / "music.wav"
    limit = round(max_seconds * 44100)
    written = 0
    with wave.open(str(destination), "wb") as output:
        output.setnchannels(2)
        output.setsampwidth(2)
        output.setframerate(44100)
        for index, path in enumerate(files):
            job.checkpoint(message="准备音乐：" + path.name)
            part = Path(folder) / ("audio-{}.wav".format(index))
            run_cmd([command, "-v", "error", "-xerror", "-y", "-i", str(path),
                     "-map", "0:a:0", "-vn", "-t", str((limit - written) / 44100 + 1),
                     "-ac", "2", "-ar", "44100", "-c:a", "pcm_s16le", str(part)])
            with wave.open(str(part), "rb") as source:
                count = source.getnframes()
                if not count:
                    raise ValueError("音乐没有可播放的采样：" + path.name)
                if written + count > limit:
                    raise ValueError("音乐队列总时长超过 {} 秒，请缩短或减少音乐。".format(max_seconds))
                while True:
                    job.checkpoint()
                    data = source.readframes(65536)
                    if not data:
                        break
                    output.writeframesraw(data)
                written += count
            part.unlink()
    return destination
