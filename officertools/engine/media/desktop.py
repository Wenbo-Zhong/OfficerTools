"""Windows virtual desktop geometry. No images or device streams are opened."""
from __future__ import annotations

import ctypes
from typing import NamedTuple


class Monitor(NamedTuple):
    device: str
    primary: bool
    left: int
    top: int
    right: int
    bottom: int


def windows_monitors():
    """Return absolute physical bounds in the app's per-monitor DPI context."""
    from ctypes import wintypes as w

    class Info(ctypes.Structure):
        _fields_ = [("size", w.DWORD), ("screen", w.RECT), ("work", w.RECT),
                    ("flags", w.DWORD), ("device", w.WCHAR * 32)]

    callback = ctypes.WINFUNCTYPE(w.BOOL, w.HANDLE, w.HDC, ctypes.POINTER(w.RECT), w.LPARAM)
    api = ctypes.WinDLL("user32", use_last_error=True)
    api.GetMonitorInfoW.argtypes = [w.HANDLE, ctypes.POINTER(Info)]
    api.EnumDisplayMonitors.argtypes = [w.HDC, ctypes.POINTER(w.RECT), callback, w.LPARAM]
    monitors = []

    @callback
    def collect(handle, _dc, _rect, _data):
        info = Info()
        info.size = ctypes.sizeof(info)
        if not api.GetMonitorInfoW(handle, ctypes.byref(info)):
            return False
        r = info.screen
        monitors.append(Monitor(info.device, bool(info.flags & 1), r.left, r.top, r.right, r.bottom))
        return True

    if not api.EnumDisplayMonitors(None, None, collect, 0) or not monitors:
        raise RuntimeError("无法读取显示器布局，请检查显示器连接。")
    return tuple(sorted(monitors))


def desktop_region(monitors, primary=False):
    selected = [m for m in monitors if not primary or m.primary]
    if not selected:
        raise ValueError("没有找到所选显示器。")
    left = min(m.left for m in selected)
    top = min(m.top for m in selected)
    return left, top, max(m.right for m in selected) - left, max(m.bottom for m in selected) - top


def check_region(monitors, region):
    x, y, width, height = region
    left, top, w, h = desktop_region(monitors)
    if (x < left or y < top or x + width > left + w or y + height > top + h
            or not any(x < m.right and x + width > m.left and y < m.bottom and y + height > m.top
                       for m in monitors)):
        raise ValueError("录制区域超出当前桌面或没有覆盖任何屏幕，请重新选择。")


def overlay_geometry(width, height, left, top):
    # Tk interprets '-1920' as a distance from the *right* edge. '+-1920'
    # is an absolute coordinate to the left of the primary display.
    return f"{width}x{height}+{left}+{top}"
