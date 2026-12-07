"""Common operations."""
from __future__ import annotations

from officertools.engine.common import find_tool


def _ffmpeg() -> str:
    path = find_tool(["ffmpeg"])
    if not path:
        raise RuntimeError("需要安装 FFmpeg，并把 ffmpeg 加入 PATH。")
    return path
