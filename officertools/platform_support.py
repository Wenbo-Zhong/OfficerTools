"""Shared platform capabilities; native integration stays in its own adapters."""
from __future__ import annotations

import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class PlatformProfile:
    name: str
    qwen_backends: tuple
    font_family: str
    ttk_theme: str
    native_buttons: bool = False
    pdf_search_row: bool = False
    pdf_wheel_changes_page: bool = False
    appearance_command: tuple = ()

    @property
    def qwen_choices(self):
        return ("auto",) + self.qwen_backends

    @property
    def qwen_help(self):
        if self.name == "win32":
            return "自动模式优先通过 Vulkan 使用独立显卡，显卡不可用或识别失败时回退到 CPU。"
        labels = {"metal": "Metal", "opencl": "OpenCL", "vulkan": "Vulkan", "cpu": "CPU"}
        names = [labels[backend] for backend in self.qwen_backends]
        if len(names) == 1:
            order = "auto：使用 CPU。"
        else:
            order = "auto：优先 " + names[0]
            for name in names[1:-1]:
                order += "，再尝试 " + name
            order += "，最后回退 CPU。"
        return order + "Qwen 较慢且占用更多内存。"

    def shortcuts(self, key):
        bindings = ("<Control-" + key + ">",)
        return bindings + ("<Command-" + key + ">",) if self.name == "darwin" else bindings

    def shortcut_label(self, key):
        return ("⌘ " if self.name == "darwin" else "Ctrl + ") + key.upper()

    def wheel_distance(self, event):
        number = getattr(event, "num", None)
        if number == 4:
            return -80
        if number == 5:
            return 80
        delta = getattr(event, "delta", 0)
        return -delta * 3 if self.name == "darwin" else -delta / 120 * 80


_MAC = PlatformProfile(
    "darwin", ("metal", "opencl", "cpu"), "PingFang SC", "aqua",
    native_buttons=True, pdf_search_row=True, pdf_wheel_changes_page=True,
    appearance_command=("defaults", "read", "-g", "AppleInterfaceStyle"),
)
_WINDOWS = PlatformProfile("win32", ("vulkan", "cpu"), "Microsoft YaHei UI", "clam")
_LINUX = PlatformProfile(
    "linux", ("cpu",), "Noto Sans CJK SC", "clam",
    appearance_command=("gsettings", "get", "org.gnome.desktop.interface", "color-scheme"),
)
_OTHER = PlatformProfile("other", ("cpu",), "Noto Sans CJK SC", "clam")


def platform_profile(platform=None):
    """Resolve at call time so tests and embedded entry points use the actual OS."""
    platform = sys.platform if platform is None else platform
    if platform == "darwin":
        return _MAC
    if platform == "win32":
        return _WINDOWS
    if platform.startswith("linux"):
        return _LINUX
    return _OTHER
