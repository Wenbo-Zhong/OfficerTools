"""Recording operations."""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from officertools.engine.common import Job, Result, unique
from officertools.runtime import child_launch_options
from .common import _ffmpeg
from .desktop import check_region, windows_monitors
from ..capture import parse_bbox
from .recording_devices import audio_devices, audio_input, selected_audio, video_input, mac_record_args, mac_display
from .recording_output import probe_media, finalize_capture, finish_command, recover_interrupted_capture

def recording_audio_devices(role="microphone"):
    return audio_devices(role)


def recording_audio_level(device, role="microphone"):
    if not device.strip():
        raise ValueError("请先选择要测试的音频设备。")
    ffmpeg = _ffmpeg()
    if sys.platform == "darwin":
        from .recording_devices import mac_capture_helper
        folder = Path(tempfile.mkdtemp(prefix="audio-level-"))
        try:
            path = folder / "level.mov"
            command = [mac_capture_helper(), "--output", str(path), "--seconds", "2", "--audio-only"]
            command += ["--system-audio"] if role == "system" else ["--microphone", device]
            # Do not send EOF: it is the recorder's crash/parent-exit stop signal.
            with tempfile.TemporaryFile() as log:
                with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=log, stderr=log,
                                      **child_launch_options(command[0])) as proc:
                    try:
                        code = proc.wait(timeout=12)
                    except subprocess.TimeoutExpired as exc:
                        proc.kill()
                        proc.wait(timeout=5)
                        raise RuntimeError("音量测试采集超时。") from exc
                    if code:
                        log.seek(0)
                        raise RuntimeError(log.read().decode("utf-8", errors="replace")[-1500:])
            result = subprocess.run([ffmpeg, "-hide_banner", "-i", str(path), "-af", "volumedetect",
                                     "-f", "null", "-"], capture_output=True, timeout=12,
                                    **child_launch_options(ffmpeg))
        finally:
            shutil.rmtree(folder)
    else:
        try:
            result = subprocess.run(
                [ffmpeg, "-hide_banner", *audio_input(device),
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
    if seconds < 0 or not 1 <= fps <= 120:
        raise ValueError("录制秒数不能小于 0，帧率需为 1～120。")
    dest = unique(job.outdir / ("capture.gif" if gif else "capture.mp4"))
    source, _ = video_input(job, fps)
    cmd = [ffmpeg, "-hide_banner", "-y", *source]
    devices = selected_audio(job, gif)
    for device in devices:
        cmd += audio_input(device)
    if seconds > 0:
        cmd += ["-t", str(seconds)]
    if gif:
        cmd += ["-vf", "fps={},scale=iw:-1:flags=lanczos".format(fps), str(dest)]
    else:
        cmd += ["-map", "0:v:0"]
        for index in range(len(devices)):
            cmd += ["-map", f"{index + 1}:a:0"]
        # Preserve absolute desktop pixels. An odd edge needs one padding
        # pixel for 4:2:0, not a resize of both displays.
        cmd += ["-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2:0:0:black", "-c:v", "libx264", "-tune", "zerolatency",
                "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", "-f", "matroska", str(dest)]
    return cmd, dest, seconds


def _desktop_layout(job, cmd):
    if sys.platform == "win32" and "gdigrab" in cmd:
        layout = windows_monitors()
        if job.opt("bbox"):
            selected = getattr(job, "selected_layout", None)
            if selected is not None and selected != layout:
                raise ValueError("选择区域后显示器布局已变化，请重新选择录制区域。")
            check_region(layout, parse_bbox(job.opt("bbox")))
        return layout
    return None


def _layout_changed(layout):
    try:
        return windows_monitors() != layout
    except (OSError, RuntimeError):
        return True


def screen_record(job: Job) -> Result:
    seconds, fps = int(job.number("seconds", 10)), int(job.number("fps", 30))
    if seconds < 0 or not 1 <= fps <= 120:
        raise ValueError("录制秒数不能小于 0，帧率需为 1～120。")
    expected_audio = len(selected_audio(job))
    if sys.platform == "darwin":
        job.opts["display-id"] = str(mac_display(job)["id"])
    cmd = None
    layout = None
    dest = job.outdir / "capture.mp4"
    if sys.platform != "darwin":
        cmd, dest, seconds = _record_args(job, False)
        layout = _desktop_layout(job, cmd)
    # Restart capture at resume so the paused interval never enters the output.
    # Keep the finalized fragments on failure so a muxing error cannot erase the recording.
    dest = unique(dest)
    folder = Path(tempfile.mkdtemp(prefix="recording-", dir=job.outdir))
    segments = []
    remaining = float(seconds)
    saved = False
    changed = False
    interrupted = None
    sequence = 0
    try:
        while not job.cancel.is_set():
            if job.pause.is_set():
                job.cancel.wait(.15)
                continue
            part = folder / ("{:05d}".format(sequence) + (".mov" if sys.platform == "darwin" else ".mkv"))
            final = folder / "{:05d}.mp4".format(sequence)
            sequence += 1
            if sys.platform == "darwin":
                command = mac_record_args(job, part, max(.05, remaining) if seconds else 0, fps)
            else:
                command = cmd[:-1]
                if seconds > 0:
                    command[command.index("-t") + 1] = format(max(.05, remaining), ".3f")
                command = [*command, str(part)]
            if layout and _layout_changed(layout):
                if not segments:
                    raise RuntimeError("显示器布局已变化，请重新选择录制区域。")
                changed = True
                break
            job.progress(0, "正在录制。" if not segments else "已继续录制。")
            try:
                reason = (_capture_segment(job, command, layout=layout) if layout
                          else _capture_segment(job, command))
                # An input can signal EOF and FFmpeg can then close cleanly.
                # An unbounded run still needs a user or layout stop request.
                if (part.suffix == ".mkv" and not seconds and reason == "complete"
                        and not job.cancel.is_set() and not job.pause.is_set()):
                    raise RuntimeError("录制输入意外结束，请检查设备连接。")
            except RuntimeError:
                if not segments and part.suffix == ".mkv" and part.is_file():
                    interrupted = part
                raise
            changed = reason == "display-change"
            if not part.is_file() or part.stat().st_size == 0:
                raise RuntimeError("没有采集到有效片段。")
            duration = finalize_capture(part, final, expected_audio, limit=remaining if seconds else None)
            segments.append(final)
            part.unlink()
            remaining -= duration
            if seconds > 0 and remaining <= .05:
                break
            if reason != "pause":
                break
            job.progress(0, "已暂停，已录片段已保存。")
        if not segments:
            return Result("没有录制到可保存的片段。")
        _publish_segments(segments, dest, folder)
        saved = True
    except Exception as exc:
        recovery = ""
        if interrupted is not None:
            try:
                recovered = recover_interrupted_capture(interrupted, dest, expected_audio,
                                                        limit=remaining if seconds else None)
                recovery = f"\n录制不完整，仅将中断前可播放的部分另存为：{recovered}"
            except (OSError, RuntimeError, ValueError) as salvage_error:
                recovery = f"\n未能恢复中断片段：{salvage_error}"
        elif segments and not dest.exists():
            try:
                recovered = unique(dest.with_name(dest.stem + "-recovered.mp4"))
                # Copy the one-segment case; the checked original should remain
                # available beside the failing raw capture and diagnostics.
                _publish_segments(segments, recovered, folder, preserve=True)
                recovery = f"\n已确认的 {len(segments)} 段另存为：{recovered}"
            except (OSError, RuntimeError, ValueError) as salvage_error:
                recovery = f"\n已确认片段合并未完成：{salvage_error}"
        raise RuntimeError("{}{}\n已生成的片段保存在：{}".format(exc, recovery, folder)) from exc
    else:
        return Result("显示器布局已变化，已停止并保存录像。请重新选择区域。" if changed
                      else "录像已保存。", [dest])
    finally:
        if saved or not any(folder.iterdir()):
            shutil.rmtree(folder)


def _publish_segments(segments, dest, folder, preserve=False):
    if len(segments) == 1:
        if preserve:
            temporary = folder / "recovered.mp4"
            shutil.copyfile(segments[0], temporary)
            temporary.replace(dest)
        else:
            segments[0].replace(dest)
        return
    index = folder / "segments.txt"
    index.write_text("".join("file '{}'\n".format(part.name) for part in segments), encoding="ascii")
    combined = folder / "combined.mp4"
    # Cancellation stops acquisition, but must not interrupt a playable export.
    finish_command([_ffmpeg(), "-hide_banner", "-y", "-f", "concat", "-safe", "1",
                    "-i", str(index), "-c", "copy", "-movflags", "+faststart", str(combined)])
    probe_media(combined)
    combined.replace(dest)


def _capture_segment(job, cmd, startup_timeout=30, layout=None):
    with tempfile.TemporaryFile() as log:
        options=child_launch_options(cmd[0])
        proc=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=log,stderr=log,**options)
        reason = "complete"
        started = time.monotonic()
        next_display_check = started + .5
        native = cmd[0] != _ffmpeg()
        ready = not native
        try:
            while True:
                try:
                    code=proc.wait(timeout=.2)
                    break
                except subprocess.TimeoutExpired:
                    if not ready:
                        log.seek(0)
                        ready = b"READY\n" in log.read()
                        if not ready and time.monotonic() - started > startup_timeout:
                            proc.kill()
                            proc.wait(timeout=5)
                            raise RuntimeError("录制启动超时，请检查屏幕、麦克风权限及设备连接。")
                    if layout and time.monotonic() >= next_display_check:
                        next_display_check = time.monotonic() + .5
                        if _layout_changed(layout):
                            reason = "display-change"
                    if reason == "display-change" or job.cancel.is_set() or job.pause.is_set():
                        if reason != "display-change":
                            reason = "stop" if job.cancel.is_set() else "pause"
                        try:
                            proc.communicate(input=b"q\n", timeout=15)
                        except subprocess.TimeoutExpired as exc:
                            proc.kill()
                            proc.communicate(timeout=5)
                            raise RuntimeError("录制程序停止超时，已录片段会保留。") from exc
                        code=proc.returncode
                        break
            if native and "--output" in cmd:
                # Keep callback timing with the raw media, including when
                # capture exits normally but the later mux check rejects it.
                log.seek(0)
                timing = [line for line in log if line.startswith(b"MIC_TIMING ")]
                if timing:
                    output = Path(cmd[cmd.index("--output") + 1])
                    output.with_suffix(".capture.log").write_bytes(b"".join(timing))
            if code:
                log.seek(0)
                raise RuntimeError("录制程序异常退出。\n" + log.read().decode(
                    "utf-8",errors="replace")[-3000:])
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
            if proc.stdin:
                proc.stdin.close()
    return reason


def gif_record(job: Job) -> Result:
    if sys.platform == "darwin":
        folder = Path(tempfile.mkdtemp(prefix="gif-", dir=job.outdir))
        capture = Job("screen-record", dict(job.opts, **{"audio-mode": "none"}), folder,
                      progress=job.progress, cancel=job.cancel)
        try:
            video = screen_record(capture).files[0]
            dest = unique(job.outdir / "capture.gif")
            fps = int(job.number("fps", 12))
            finish_command([_ffmpeg(), "-y", "-i", str(video), "-vf",
                            f"fps={fps},split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse",
                            str(dest)])
        except Exception as exc:
            raise RuntimeError(f"{exc}\n已录片段保存在：{folder}") from exc
        else:
            shutil.rmtree(folder)
        return Result("GIF 已保存。", [dest])
    cmd, dest, seconds = _record_args(job, True)
    reason = _capture_segment(job, cmd, layout=_desktop_layout(job, cmd))
    if reason == "display-change":
        if not dest.is_file() or not dest.stat().st_size:
            raise RuntimeError("显示器布局已变化，未能生成 GIF。")
        return Result("显示器布局已变化，已停止并保存 GIF。", [dest])
    return Result("GIF 已保存。", [dest])


def voice_record(job: Job) -> Result:
    ffmpeg = _ffmpeg()
    seconds = max(1, int(job.number("seconds", 10)))
    dest = unique(job.outdir / "voice.wav")
    device = job.opt("audio-device")
    if not device:
        raise ValueError("请先检测并选择麦克风。")
    if sys.platform == "darwin":
        from .recording_devices import mac_capture_helper
        folder = Path(tempfile.mkdtemp(prefix="voice-", dir=job.outdir))
        raw = folder / "voice.mov"
        try:
            _capture_segment(job, [mac_capture_helper(), "--output", str(raw), "--seconds", str(seconds),
                                   "--microphone", device, "--audio-only"])
            finish_command([ffmpeg, "-y", "-i", str(raw), "-vn", "-c:a", "pcm_s16le", str(dest)])
        except Exception as exc:
            raise RuntimeError(f"{exc}\n已录片段保存在：{folder}") from exc
        else:
            shutil.rmtree(folder)
    else:
        _capture_segment(job, [ffmpeg, "-y", *audio_input(device), "-t", str(seconds), str(dest)])
    return Result("录音已保存。", [dest])
