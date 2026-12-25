"""OfficeBox signed-16 mixing, shared by live captures and file exports."""
from __future__ import annotations

import math
import struct


def mix_sample(first: int, second: int) -> int:
    """Match the identified original x86 routine, including truncation to zero."""
    if not (-32768 <= first <= 32767 and -32768 <= second <= 32767):
        raise ValueError("混音输入必须是 16 位有符号采样。")
    product = first * second / 32767.0
    value = first + second + (product if first < 0 and second < 0 else -product)
    return max(-32768, min(32767, math.trunc(value)))


def mix_pcm(first: bytes, second: bytes) -> bytes:
    """Mix equally timed interleaved little-endian PCM; no implicit clock repair."""
    if len(first) != len(second) or len(first) % 2:
        raise ValueError("两路 PCM 必须具有相同字节数，且包含完整的 16 位采样。")
    return b"".join(struct.pack("<h", mix_sample(x[0], y[0]))
                    for x, y in zip(struct.iter_unpack("<h", first), struct.iter_unpack("<h", second)))


def _expression(first, second):
    x, y = f"(val({first})*32768)", f"(val({second})*32768)"
    value = f"({x}+{y}+if(lt({x},0)*lt({y},0),1,-1)*{x}*{y}/32767)"
    # aeval operates on normalized doubles. Convert the already quantized s16
    # inputs back to integers, then truncate and clamp before encoding.
    return f"clip(trunc({value}),-32768,32767)/32768"


def audio_graph(sources, duration, rate=48000):
    """Align tracks on their common origin and pad missing tail to video length.

    sources: [(ffmpeg stream label, channel count), ...], at most two.
    Callers retain the original PTS; independently subtracting STARTPTS would
    discard the actual delay between microphone and system audio.
    """
    if not 1 <= len(sources) <= 2 or not math.isfinite(duration) or duration <= 0:
        raise ValueError("混音需要一到两路声音及有效的输出时长。")
    filters = []
    for index, (label, channels) in enumerate(sources):
        if channels not in (1, 2):
            raise ValueError("录屏混音目前支持单声道或立体声输入。")
        pan = "pan=stereo|c0=c0|c1=c0," if channels == 1 else ""
        filters.append(
            f"[{label}]{pan}aresample={rate}:async=1:first_pts=0,"
            f"aformat=sample_fmts=s16:channel_layouts=stereo,"
            f"apad,atrim=duration={duration:.9f}[track{index}]")
    if len(sources) == 2:
        filters.append("[track0][track1]amerge=inputs=2,"
                       f"aeval=exprs='{_expression(0, 2)}|{_expression(1, 3)}'"
                       ":channel_layout=stereo,pan=stereo|c0=c0|c1=c1[mixed]")
    else:
        filters.append("[track0]anull[mixed]")
    return ";".join(filters)
