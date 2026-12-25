"""Capture adapters. Device identity and coordinates never depend on fixed indices."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

from officertools.engine.capture import parse_bbox
from officertools.engine.common import find_tool
from officertools.paths import application_root
from officertools.runtime import child_launch_options
from .common import _ffmpeg

AUDIO_MODES = ("静音", "麦克风", "系统声音", "两路混音")


def audio_mode(job):
    return dict(zip(AUDIO_MODES, ("none", "microphone", "system", "mix"))).get(
        job.opt("audio-mode"), job.opt("audio-mode", "device"))


def _run(args, timeout=12):
    try:
        result = subprocess.run(args, capture_output=True, timeout=timeout,
                                **child_launch_options(args[0]))
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("检测录制设备超时，请检查设备连接及系统权限。") from exc
    return result, result.stderr.decode("utf-8", errors="replace")


def avfoundation_devices():
    _, output = _run([_ffmpeg(), "-hide_banner", "-list_devices", "true",
                      "-f", "avfoundation", "-i", ""])
    # FFmpeg deliberately returns nonzero for its list-only invocation.
    section, devices = None, {"video": [], "audio": []}
    for line in output.splitlines():
        if "AVFoundation video devices:" in line:
            section = "video"
        elif "AVFoundation audio devices:" in line:
            section = "audio"
        elif section:
            match = re.search(r"\[(\d+)\]\s+(.+)$", line)
            if match:
                devices[section].append((match[1], match[2].strip()))
    if not any(devices.values()):
        raise RuntimeError("无法读取 Mac 录制设备。\n" + output[-1000:])
    return devices


@lru_cache(maxsize=1)
def mac_capture_helper():
    bundled = application_root() / "vendor/Library/bin/officertools-capture"
    if bundled.is_file():
        return str(bundled)
    if getattr(sys, "frozen", False):
        raise RuntimeError("安装包缺少 Mac 录屏组件，请重新构建包含原生采集组件的安装包。")
    source = application_root() / "packaging/macos/recording_capture.swift"
    compiler = find_tool(["swiftc"])
    if not compiler or not source.is_file():
        raise RuntimeError("Mac 录屏组件尚未构建，需要 Xcode 命令行工具。")
    import hashlib
    signature = hashlib.sha256(source.read_bytes()).hexdigest()[:16]
    folder = Path.home() / "Library/Caches/OfficerTools/capture"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / ("capture-" + signature)
    if not target.is_file():
        command = [compiler, "-parse-as-library", "-O", str(source), "-o", str(target)]
        result, output = _run(command, timeout=90)
        if result.returncode:
            target.unlink(missing_ok=True)
            raise RuntimeError("Mac 原生录屏组件编译失败。\n" + output[-2000:])
    return str(target)


def mac_devices():
    result, error = _run([mac_capture_helper(), "--list"])
    if result.returncode:
        raise RuntimeError("无法检测 Mac 录制设备。\n" + error[-1000:])
    return json.loads(result.stdout)


def audio_devices(role="microphone"):
    if sys.platform == "darwin":
        if role == "system":
            return ["系统声音（ScreenCaptureKit）"]
        return [item["name"] + " [" + item["id"] + "]" for item in mac_devices()["audio"]]
    if sys.platform == "win32":
        _, output = _run([_ffmpeg(), "-hide_banner", "-list_devices", "true",
                          "-f", "dshow", "-i", "dummy"])
        return list(dict.fromkeys(re.findall(r'"([^"\r\n]+)"\s+\(audio\)', output)))
    pactl = find_tool(["pactl"])
    if not pactl:
        raise RuntimeError("检测声音源需要 pactl；可手动填写 PulseAudio / PipeWire 源名称。")
    result, error = _run([pactl, "list", "short", "sources"])
    if result.returncode:
        raise RuntimeError("无法读取声音源。\n" + error[-1000:])
    names = [line.split()[1] for line in result.stdout.decode().splitlines() if len(line.split()) >= 2]
    return [name for name in names if (".monitor" in name) == (role == "system")]


def audio_input(device):
    if sys.platform == "win32":
        return ["-thread_queue_size", "512", "-f", "dshow", "-i", "audio=" + device]
    if sys.platform == "darwin":
        devices = avfoundation_devices()["audio"]
        matches = [index for index, name in devices if name == device or index == device]
        if len(matches) != 1:
            raise ValueError("音频设备已失效或名称不唯一，请重新检测并选择。")
        return ["-thread_queue_size", "512", "-f", "avfoundation", "-i", ":" + matches[0]]
    return ["-thread_queue_size", "512", "-f", "pulse", "-i", device]


def selected_audio(job, gif=False):
    if gif:
        return []
    mode = audio_mode(job)
    mic = job.opt("audio-device")
    system = job.opt("system-audio-device")
    if mode == "none":
        return []
    if mode == "device":  # compatibility with saved forms predating audio-mode
        return [mic] if mic else []
    if mode not in ("microphone", "system", "mix"):
        raise ValueError("请选择静音、麦克风、系统声音或两路混音。")
    if mode in ("microphone", "mix") and not mic:
        raise ValueError("请先检测并选择麦克风。")
    if mode in ("system", "mix") and sys.platform != "darwin" and not system:
        raise ValueError("请先选择系统声音的回环设备。")
    inputs = ([system or "系统声音（ScreenCaptureKit）"] if mode in ("system", "mix") else [])
    if mode in ("microphone", "mix"):
        inputs.append(mic)
    if len(inputs) == 2 and inputs[0] == inputs[1]:
        raise ValueError("两路混音需要两个不同的声音源。")
    return inputs


def video_input(job, fps):
    bbox = parse_bbox(job.opt("bbox")) if job.opt("bbox") else None
    if sys.platform == "win32":
        args = ["-f", "gdigrab", "-framerate", str(fps)]
        if bbox:
            x, y, width, height = bbox
            args += ["-offset_x", str(x), "-offset_y", str(y),
                     "-video_size", f"{width}x{height}"]
        return args + ["-i", "desktop"], []
    if sys.platform == "darwin":
        screens = [(index, name) for index, name in avfoundation_devices()["video"]
                   if name.startswith("Capture screen ")]
        selected = job.opt("display", "0")
        matches = [index for index, name in screens if name == "Capture screen " + selected]
        if not matches:
            raise ValueError("没有找到该显示器，请重新检测屏幕；不会改用相机录制。")
        # Mac screen-record uses ScreenCaptureKit for global coordinates. GIF's
        # AVFoundation path cannot infer mixed-DPI global offsets.
        if bbox:
            raise ValueError("Mac 区域 GIF 请先录制区域视频，再用视频转 GIF。")
        return ["-f", "avfoundation", "-framerate", str(fps), "-i", matches[0] + ":none"], []
    args = ["-f", "x11grab", "-framerate", str(fps)]
    display = os.environ.get("DISPLAY")
    if not display:
        raise RuntimeError("未找到 X11 显示服务；Wayland 录屏需在系统中开启 X11 会话。")
    if bbox:
        x, y, width, height = bbox
        args += ["-video_size", f"{width}x{height}"]
        display += f"{x:+d},{y:d}"
    return args + ["-i", display], []


def mac_record_args(job, dest, seconds, fps):
    mode = audio_mode(job)
    selected_audio(job)
    args = [mac_capture_helper(), "--output", str(dest), "--seconds", str(seconds),
            "--fps", str(fps), "--display", job.opt("display", "0")]
    if job.opt("display-id"):
        args += ["--display-id", job.opt("display-id")]
    if job.opt("bbox"):
        parse_bbox(job.opt("bbox"))
        args += ["--bbox", job.opt("bbox")]
    if mode in ("system", "mix"):
        args.append("--system-audio")
    if mode in ("microphone", "mix", "device") and job.opt("audio-device"):
        args += ["--microphone", job.opt("audio-device")]
    return args


def mac_display(job):
    """Resolve once per recording; resume never silently changes displays."""
    devices = mac_devices()["displays"]
    identity = job.opt("display-id")
    if identity:
        matches = [item for item in devices if str(item["id"]) == identity]
    else:
        matches = [item for item in devices if str(item["index"]) == job.opt("display", "0")]
    if len(matches) != 1:
        raise ValueError("所选显示器已断开或编号无效，请重新检测并选择。")
    return matches[0]


def mac_region_preview(display):
    """Capture the selected display and convert native pixels to logical points."""
    import tempfile
    from PIL import Image
    with tempfile.TemporaryDirectory(prefix="record-region-") as folder:
        path = Path(folder) / "screen.png"
        result, error = _run([mac_capture_helper(), "--snapshot", "--display-id", str(display["id"]),
                              "--output", str(path)], timeout=30)
        if result.returncode:
            raise RuntimeError(error[-1500:])
        with Image.open(path) as image:
            return image.resize((round(display["width"]), round(display["height"])))
