"""Recording operations."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from officertools.engine.common import Job, Result, find_tool, run_cmd, unique
from officertools.runtime import child_launch_options
from .common import _ffmpeg
from officertools.engine.capture import parse_bbox

def recording_audio_devices():
    ffmpeg = _ffmpeg()
    try:
        result = subprocess.run(
            [ffmpeg, "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
            capture_output=True, timeout=12, **child_launch_options(ffmpeg),
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("检测音频设备超时。") from exc
    output = result.stderr.decode("utf-8", errors="replace")
    return list(dict.fromkeys(re.findall(r'"([^"\r\n]+)"\s+\(audio\)', output)))


def recording_audio_level(device):
    if not device.strip():
        raise ValueError("请先选择要测试的音频设备。")
    ffmpeg = _ffmpeg()
    try:
        result = subprocess.run(
            [ffmpeg, "-hide_banner", "-f", "dshow", "-i", "audio=" + device,
             "-t", "2", "-af", "volumedetect", "-f", "null", "-"],
            capture_output=True, timeout=12, **child_launch_options(ffmpeg),
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("音频测试超时。") from exc
    output = result.stderr.decode("utf-8", errors="replace")
    readings = {key: level for key, level in re.findall(r"(mean|max)_volume:\s*([^\s]+) dB", output)}
    if result.returncode or not {"mean", "max"} <= readings.keys():
        raise RuntimeError("无法检测该设备的音量。\n" + output[-750:])
    return "两秒音量检测：平均 {} dBFS，峰值 {} dBFS。".format(readings["mean"], readings["max"])


def _record_args(job: Job, gif: bool):
    ffmpeg = _ffmpeg()
    seconds = int(job.number("seconds", 10))
    fps = int(job.number("fps", 12 if gif else 30))
    dest = job.outdir / ("capture.gif" if gif else "capture.mp4")
    cmd = [ffmpeg, "-y"]
    if sys.platform == "win32":
        cmd += ["-f", "gdigrab", "-framerate", str(fps)]
        if job.opt("bbox"):
            x,y,w,h=parse_bbox(job.opt("bbox"))
            cmd += ["-offset_x",str(x),"-offset_y",str(y),"-video_size","{}x{}".format(w,h)]
        cmd += ["-i", "desktop"]
        if job.opt("audio-device") and not gif:
            cmd += ["-f","dshow","-i","audio="+job.opt("audio-device")]
    elif sys.platform == "darwin":
        cmd += ["-f", "avfoundation", "-framerate", str(fps), "-i", "1:none"]
    else:
        cmd += ["-f", "x11grab", "-framerate", str(fps), "-i", os.environ.get("DISPLAY", ":0.0")]
    if seconds > 0:
        cmd += ["-t", str(seconds)]
    if gif:
        cmd += ["-vf", "fps={},scale=iw:-1:flags=lanczos".format(fps), str(dest)]
    else:
        cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(dest)]
    return cmd, dest, seconds


def screen_record(job: Job) -> Result:
    cmd, dest, seconds = _record_args(job, False)
    # Restart capture at resume so the paused interval never enters the output.
    # Keep the finalized fragments on failure so a muxing error cannot erase the recording.
    dest = unique(dest)
    folder = Path(tempfile.mkdtemp(prefix="recording-", dir=job.outdir))
    segments = []
    remaining = float(seconds)
    try:
        while not job.cancel.is_set():
            if job.pause.is_set():
                job.cancel.wait(.15)
                continue
            part = folder / "{:05d}.mp4".format(len(segments))
            command = cmd[:-1]
            if seconds > 0:
                command[command.index("-t") + 1] = format(max(.05, remaining), ".3f")
            started = time.monotonic()
            reason = _capture_segment(job, [*command, str(part)])
            if part.is_file() and part.stat().st_size > 0:
                segments.append(part)
            if reason != "pause":
                break
            if seconds > 0:
                duration = time.monotonic() - started
                probe = find_tool(["ffprobe"])
                if probe and part in segments:
                    try:
                        timing = subprocess.run([probe, "-v", "error", "-show_entries", "format=duration",
                                                 "-of", "default=nw=1:nk=1", str(part)],
                                                capture_output=True, timeout=5,
                                                **child_launch_options(probe))
                        if timing.returncode == 0:
                            duration = float(timing.stdout)
                    except (OSError, ValueError, subprocess.TimeoutExpired):
                        pass
                remaining -= duration
                if remaining <= .05:
                    break
        if not segments:
            return Result("没有录制到可保存的片段。")
        if len(segments) == 1:
            segments[0].replace(dest)
        else:
            index = folder / "segments.txt"
            index.write_text("".join("file '{}'\n".format(part.name) for part in segments), encoding="ascii")
            combined = folder / "combined.mp4"
            # Stop requests also set job.cancel. Finalization must still be allowed to finish.
            completed = subprocess.run([cmd[0], "-y", "-f", "concat", "-safe", "1", "-i",
                                        str(index), "-c", "copy", str(combined)], capture_output=True,
                                       **child_launch_options(cmd[0]))
            if completed.returncode:
                raise RuntimeError(completed.stderr.decode("utf-8", errors="replace")[-2000:])
            combined.replace(dest)
    except Exception as exc:
        raise RuntimeError("{}\n已生成的片段保存在：{}".format(exc, folder)) from exc
    else:
        return Result("录像已保存。", [dest])
    finally:
        if dest.is_file() or not any(folder.glob("*.mp4")):
            shutil.rmtree(folder)


def _capture_segment(job, cmd):
    with tempfile.TemporaryFile() as log:
        options=child_launch_options(cmd[0])
        proc=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=log,stderr=log,**options)
        reason = "complete"
        while True:
            try:
                code=proc.wait(timeout=.2)
                break
            except subprocess.TimeoutExpired:
                if job.cancel.is_set() or job.pause.is_set():
                    reason = "stop" if job.cancel.is_set() else "pause"
                    try:
                        proc.communicate(input=b"q\n", timeout=15)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.communicate()
                        raise RuntimeError("FFmpeg 停止超时。")
                    code=proc.returncode
                    break
        if code:
            log.seek(0)
            raise RuntimeError(log.read().decode("utf-8",errors="replace")[-3000:])
    return reason


def gif_record(job: Job) -> Result:
    cmd, dest, seconds = _record_args(job, True)
    run_cmd(cmd)
    return Result("GIF 已保存。", [dest])


def voice_record(job: Job) -> Result:
    ffmpeg = _ffmpeg()
    seconds = max(1, int(job.number("seconds", 10)))
    dest = job.outdir / "voice.wav"
    if sys.platform == "win32":
        src = ["-f", "dshow", "-i", "audio=virtual-audio-capturer"]
        # Default to the first dshow audio device name is machine-specific.
        # Use WASAPI loop of microphone via dshow alternative "audio=@device_cm_{...}" is unknown.
        listed = subprocess.run([ffmpeg, "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True,
                                **child_launch_options(ffmpeg))
        name = None
        for line in (listed.stdout or "").splitlines():
            if "(audio)" in line and '"' in line:
                name = line.split('"')[1]
                break
        if not name:
            raise RuntimeError("没有找到麦克风。FFmpeg 设备列表：\n" + (listed.stdout or "")[-1500:])
        src = ["-f", "dshow", "-i", "audio=" + name]
    elif sys.platform == "darwin":
        src = ["-f", "avfoundation", "-i", ":0"]
    else:
        src = ["-f", "pulse", "-i", "default"]
    run_cmd([ffmpeg, "-y"] + src + ["-t", str(seconds), str(dest)])
    return Result("已录音 {} 秒。".format(seconds), [dest])
