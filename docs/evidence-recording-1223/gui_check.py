"""Real Mac Tk buttons, controlled screen content and native capture.

Run with the project's Python: python gui_check.py <local-evidence-directory>
Only the colored canvas is recorded; never store a full desktop screenshot.
"""
from pathlib import Path
import json
import math
import struct
import subprocess
import sys
import time
import tkinter as tk
from tkinter import ttk
from unittest.mock import patch
import wave

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from officertools.catalog import BY_ID
from officertools.engine.media.recording_devices import audio_devices
from officertools.engine.media.recording_output import probe_media
from officertools.ui import App, ToolWindow

folder = Path(sys.argv[1]).resolve()
folder.mkdir(parents=True, exist_ok=True)
result = {}


def create():
    root = tk.Tk()
    errors = []
    root.report_callback_exception = lambda *args: errors.append(str(args))
    with patch("officertools.ui.app.load_state", return_value={"favorites": [], "recent": []}):
        app = App(root)
    root.withdraw()
    target = tk.Toplevel(root)
    target.title("OfficerTools 受控采集")
    target.geometry("160x120+160+160")
    target.attributes("-topmost", True)
    canvas = tk.Canvas(target, bg="#ff0000", highlightthickness=0)
    canvas.pack(fill="both", expand=True)
    root.update()
    bbox = f"{canvas.winfo_rootx()},{canvas.winfo_rooty()},160,120"
    return root, app, canvas, bbox, errors


def wait(root, predicate, seconds=20):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        root.update()
        if predicate():
            return
        time.sleep(.02)
    raise AssertionError("Tk operation timed out")


def idle(root, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        root.update()
        time.sleep(.02)


def widgets(widget):
    for child in widget.winfo_children():
        yield child
        yield from widgets(child)


def button(host, label):
    matches = [item for item in widgets(host.win)
               if isinstance(item, ttk.Button) and str(item.cget("text")) == label]
    assert len(matches) == 1, label
    return matches[0]


def tool(app, name, bbox=""):
    host = ToolWindow(app, BY_ID[name])
    host.output_folder = folder / name
    host.win.geometry("780x1000+400+100")
    if "seconds" in host.vars:
        host.vars["seconds"].set("0" if name == "screen-record" else "10")
    if "bbox" in host.vars:
        host.vars["bbox"].set(bbox)
    if "fps" in host.vars:
        host.vars["fps"].set("12")
    return host


def completed(root, host):
    wait(root, lambda: not host.worker.is_alive() and host.events.empty())
    log = host.log.get("1.0", "end")
    assert "已保存" in log or "已按原版" in log, log
    return log


tone = folder / "tone.wav"
with wave.open(str(tone), "wb") as output:
    values = [int(3500 * math.sin(2 * math.pi * 440 * i / 48000)) for i in range(48000 * 30)]
    output.setparams((1, 2, 48000, 0, "NONE", ""))
    output.writeframes(struct.pack("<" + str(len(values)) + "h", *values))
player = None
root = None
try:
    root, app, canvas, bbox, errors = create()
    host = tool(app, "screen-record", bbox)
    button(host, "检测显示器").invoke()
    assert "显示器 0" in host.log.get("1.0", "end")
    button(host, "在屏幕上选择区域").invoke()
    wait(root, lambda: any(isinstance(item, tk.Toplevel) and item.overrideredirect()
                          for item in host.win.winfo_children()))
    overlay = next(item for item in host.win.winfo_children()
                   if isinstance(item, tk.Toplevel) and item.overrideredirect())
    selection = next(item for item in overlay.winfo_children() if isinstance(item, tk.Canvas))
    x, y, width, height = map(int, bbox.split(","))
    selection.event_generate("<ButtonPress-1>", x=x, y=y)
    selection.event_generate("<B1-Motion>", x=x + width, y=y + height)
    selection.event_generate("<ButtonRelease-1>", x=x + width, y=y + height)
    assert host.vars["bbox"].get() == bbox, host.vars["bbox"].get()
    result["region_selection"] = {"bbox": bbox}
    microphones = [item for item in widgets(host.win) if isinstance(item, ttk.Combobox)
                   and str(item.cget("textvariable")) == str(host.vars["audio-device"])]
    assert len(microphones) == 1
    # Invoke the actual detection button adjacent to the microphone selector.
    audio_buttons = [item for item in widgets(host.win)
                     if isinstance(item, ttk.Button) and item.cget("text") == "检测音频设备"]
    audio_buttons[0].invoke()
    wait(root, lambda: len(microphones[0].cget("values")) > 1)
    microphone = audio_devices()[0]
    microphones[0].set(microphone)
    tests = [item for item in widgets(host.win)
             if isinstance(item, ttk.Button) and item.cget("text") == "测试音量"]
    tests[0].invoke()
    wait(root, lambda: "两秒音量检测" in host.log.get("1.0", "end"))
    host.vars["audio-mode"].set("两路混音")
    player = subprocess.Popen(["afplay", "-v", ".1", str(tone)])
    start = time.monotonic()
    button(host, "开始").invoke()
    wait(root, lambda: any(path.stat().st_size > 4096 for path in host.outdir().glob("recording-*/*.mov")))
    idle(root, .8)
    host.pause_button.invoke()
    wait(root, lambda: "已暂停，已录片段已保存。" in host.log.get("1.0", "end"))
    canvas.configure(bg="#0000ff")
    idle(root, 1)
    canvas.configure(bg="#00ff00")
    host.pause_button.invoke()
    wait(root, lambda: "已继续录制。" in host.log.get("1.0", "end"))
    idle(root, 1.2)
    button(host, "取消").invoke()
    log = completed(root, host)
    path = max(host.outdir().glob("capture*.mp4"), key=lambda path: path.stat().st_mtime)
    info = probe_media(path)
    video, audio = info["streams"]
    assert abs(float(video["duration"]) - float(audio["duration"])) < .15, info
    frames = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(path), "-vf",
                                      "crop=2:2:40:40,format=rgb24",
                                      "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
    colors = [tuple(frames[index:index + 3]) for index in range(0, len(frames), 3)]
    assert any(r > 200 and g < 50 for r, g, b in colors), colors
    assert any(g > 200 and r < 50 for r, g, b in colors), colors
    assert not any(b > 200 and r < 50 and g < 50 for r, g, b in colors), colors
    result["pause_resume_cancel_mix"] = {"path": str(path), "elapsed": time.monotonic() - start,
                                        "video": video["duration"], "audio": audio["duration"],
                                        "sampled_colors": sorted(set(colors)), "log": log}
    (folder / "gui-results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
    assert not errors, errors
    root.destroy()
    root = None
    player.terminate()
    player.wait(timeout=5)
    player = None

    for name, close_main in (("screen-record", True), ("voice-record", False), ("gif-record", False)):
        root, app, canvas, bbox, errors = create()
        host = None
        host = tool(app, name, bbox)
        if name == "voice-record":
            host.vars["audio-device"].set(microphone)
        button(host, "开始").invoke()
        if name == "voice-record":
            pattern = "voice-*/*.mov"
        else:
            pattern = "recording-*/*.mov" if name == "screen-record" else "gif-*/recording-*/*.mov"
        wait(root, lambda: any(path.stat().st_size > 4096 for path in host.outdir().glob(pattern)))
        idle(root, .8)
        if close_main:
            root.tk.call(root.protocol("WM_DELETE_WINDOW"))
            while host.worker.is_alive():
                root.update()
                time.sleep(.02)
            root.update()
            root = None
        else:
            host.win.tk.call(host.win.protocol("WM_DELETE_WINDOW"))
            wait(root, lambda: not host.win.winfo_exists())
        path = max((p for p in host.outdir().glob("*") if p.is_file()), key=lambda p: p.stat().st_mtime)
        info = probe_media(path)
        result[name + ("_main_close" if close_main else "_tool_close")] = {
            "path": str(path), "streams": [item["codec_type"] for item in info["streams"]],
            "duration": info["format"]["duration"]}
        (folder / "gui-results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
        assert not errors, errors
        if root:
            root.destroy()
            root = None

    root, app, canvas, bbox, errors = create()
    host = tool(app, "audio-mix")
    first, second = folder / "first.wav", folder / "second.wav"
    for path, value in ((first, 1000), (second, 2000)):
        with wave.open(str(path), "wb") as output:
            output.setparams((1, 2, 48000, 0, "NONE", ""))
            output.writeframes(struct.pack("<h", value) * 48000)
    host.vars["first"].set(str(first))
    host.vars["second"].set(str(second))
    host.vars["second-delay"].set(".25")
    button(host, "开始").invoke()
    log = completed(root, host)
    with wave.open(str(next(host.outdir().glob("mixed*.wav"))), "rb") as output:
        values = struct.unpack("<" + str(output.getnframes() * output.getnchannels()) + "h",
                               output.readframes(output.getnframes()))
        assert output.getnchannels() == 2
        assert values[2000] == 1000
        assert values[40000] == 2938
    result["audio_mix_start"] = {"log": log, "sample_before_delay": values[2000],
                                  "sample_after_delay": values[40000]}
    assert not errors, errors
    result["passed"] = len(result)
finally:
    if root and "host" in globals() and host and host.win.winfo_exists():
        result["last_window_log"] = host.log.get("1.0", "end")
        host.cancel_event.set()
        if host.worker:
            while host.worker.is_alive():
                root.update()
                time.sleep(.02)
    if root:
        root.destroy()
    if player and player.poll() is None:
        player.terminate()
        player.wait(timeout=5)
    (folder / "gui-results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
print(json.dumps(result, ensure_ascii=False, indent=2))
