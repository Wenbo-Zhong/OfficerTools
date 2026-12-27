"""Shared audio/video finalization; capture adapters keep their original clocks."""
from __future__ import annotations

import json
import math
from pathlib import Path
import subprocess
import tempfile

from officertools.engine.common import find_tool, unique
from officertools.runtime import child_launch_options
from .audio_mixer import audio_graph
from .common import _ffmpeg


def probe_media(path):
    probe = find_tool(["ffprobe"])
    if not probe:
        raise RuntimeError("保存录制内容需要 FFprobe，请安装与 FFmpeg 配套的 FFprobe。")
    try:
        result = subprocess.run([probe, "-v", "error", "-show_streams", "-show_format",
                                 "-of", "json", str(path)], capture_output=True, timeout=12,
                                **child_launch_options(probe))
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("检查录制片段超时，原片段会保留。") from exc
    if result.returncode:
        raise RuntimeError("录制片段无法播放。\n" + result.stderr.decode("utf-8", errors="replace")[-1000:])
    return json.loads(result.stdout)


def media_duration(info, stream=None):
    candidates = [stream or {}, info.get("format", {})]
    for entry in candidates:
        try:
            duration = float(entry.get("duration", ""))
        except (TypeError, ValueError):
            tag = entry.get("tags", {}).get("DURATION", "")
            try:
                h, m, s = (float(value) for value in tag.split(":"))
                duration = h * 3600 + m * 60 + s
            except (ValueError, TypeError):
                continue
        if math.isfinite(duration) and duration > 0:
            return duration
    raise RuntimeError("片段没有有效时长，原片段会保留。")


def finish_command(command, timeout=60):
    try:
        result = subprocess.run(command, capture_output=True, timeout=timeout,
                                **child_launch_options(command[0]))
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("保存录制内容超时，原片段会保留。") from exc
    if result.returncode:
        raise RuntimeError("保存录制内容失败。\n" + result.stderr.decode("utf-8", errors="replace")[-2000:])


def verify_audio_timeline(path, streams, video_start, video_end, duration):
    """Check actual packet timestamps; nominal stream duration hides gaps."""
    probe = find_tool(["ffprobe"])
    if not probe:
        raise RuntimeError("检查录制音轨需要 FFprobe。")
    last_end = {int(stream["index"]): None for stream in streams}
    track_numbers = {index: number for number, index in enumerate(last_end, 1)}
    # Long recordings may have millions of packets. Spool only the compact
    # timestamps; do not hold all packet dictionaries in memory.
    with tempfile.TemporaryFile() as packets:
        try:
            result = subprocess.run([probe, "-v", "error", "-select_streams", "a",
                                     "-show_entries", "packet=stream_index,pts_time,duration_time",
                                     "-of", "csv=p=0", str(path)], stdout=packets, stderr=subprocess.PIPE,
                                    timeout=max(30, duration / 4), **child_launch_options(probe))
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("检查音轨连续性超时，原片段会保留。") from exc
        if result.returncode:
            raise RuntimeError("无法检查音轨连续性。\n" + result.stderr.decode("utf-8", errors="replace")[-1000:])
        packets.seek(0)
        for line in packets:
            if not line.strip():
                continue
            try:
                index, pts, length = line.strip().split(b",")[:3]
                index, pts, length = int(index), float(pts), float(length)
            except (ValueError, TypeError) as exc:
                raise RuntimeError("音轨采样时间无效，原片段会保留。") from exc
            if index not in last_end or not math.isfinite(pts) or not math.isfinite(length) or length <= 0:
                raise RuntimeError("音轨采样时间无效，原片段会保留。")
            previous = last_end[index]
            if previous is None and pts > video_start + .5:
                raise RuntimeError(f"第 {track_numbers[index]} 路声音比画面晚 {pts-video_start:.2f} 秒开始，"
                                   "无法确认完整录制；原片段会保留。")
            if previous is not None and pts - previous > .5:
                raise RuntimeError(f"第 {track_numbers[index]} 路声音中途断流 "
                                   f"{pts-previous:.2f} 秒，原片段会保留。")
            last_end[index] = max(previous, pts+length) if previous is not None else pts+length
    for index, end in last_end.items():
        if end is None:
            raise RuntimeError(f"第 {track_numbers[index]} 路声音没有采样，原片段会保留。")
        if end < video_end - .5:
            raise RuntimeError(f"第 {track_numbers[index]} 路声音比画面提前 {video_end-end:.2f} 秒结束，"
                               "无法确认完整录制；原片段会保留。")


def finalize_capture(source, target, expected_audio, limit=None):
    info = probe_media(source)
    videos = [stream for stream in info["streams"] if stream["codec_type"] == "video"]
    audio = [stream for stream in info["streams"] if stream["codec_type"] == "audio"]
    if not videos:
        raise RuntimeError("片段缺少屏幕画面，不能声明录制成功。")
    if len(audio) != expected_audio:
        raise RuntimeError(f"应采集 {expected_audio} 路声音，实际取得 {len(audio)} 路；"
                           "请检查声音设备、系统权限或断开情况。")
    duration = media_duration(info, videos[0])
    if audio:
        # The recording adapters write a common zero-based timeline; MKV's
        # DURATION tag is already the track end and must not add start twice.
        video = videos[0]
        start = float(video.get("start_time", 0))
        end = start + duration if video.get("duration") not in (None, "N/A") else duration
        verify_audio_timeline(source, audio, start, end, duration)
    if limit is not None:
        duration = min(duration, limit)
    command = [_ffmpeg(), "-hide_banner", "-y", "-copyts", "-start_at_zero", "-i", str(source),
               "-map", "0:v:0", "-c:v", "copy"]
    if audio:
        command += ["-filter_complex", audio_graph(
            [(f"0:a:{index}", int(stream["channels"])) for index, stream in enumerate(audio)], duration),
                    "-map", "[mixed]", "-c:a", "aac", "-b:a", "192k"]
    command += ["-t", format(duration, ".9f"), "-movflags", "+faststart", str(target)]
    finish_command(command, timeout=max(60, duration * 2))
    probe_media(target)
    return duration


def recover_interrupted_capture(source, destination, expected_audio, limit=None):
    """Recover a playable prefix from an interrupted Matroska writer, keeping the raw file."""
    with tempfile.TemporaryDirectory(prefix="recovery-", dir=source.parent) as work:
        # Abnormal exit can leave no duration, or a stale duration from a
        # damaged tail. Rebuild the container from readable packets, retaining
        # audio offsets and gaps so the normal timeline checks still apply.
        rebuilt = Path(work) / "rebuilt.mkv"
        ffmpeg = _ffmpeg()
        finish_command([ffmpeg, "-nostdin", "-v", "error", "-copyts", "-start_at_zero",
                        "-i", str(source), "-map", "0:v:0", "-map", "0:a?", "-c", "copy", str(rebuilt)])
        candidate = Path(work) / "checked.mp4"
        duration = finalize_capture(rebuilt, candidate, expected_audio, limit)
        # A valid container header says nothing about truncated frames.
        finish_command([ffmpeg, "-nostdin", "-v", "error", "-xerror", "-err_detect", "explode",
                        "-abort_on", "empty_output_stream", "-i", str(candidate),
                        "-map", "0:v:0", "-map", "0:a?", "-f", "null", "-"],
                       timeout=max(60, duration * 2))
        target = unique(destination.with_name(destination.stem + "-interrupted.mp4"))
        if target.exists():
            raise FileExistsError(target)
        candidate.rename(target)
        return target
