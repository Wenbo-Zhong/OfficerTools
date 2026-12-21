"""System appearance detection with a light fallback and no extra dependencies."""
import subprocess
import sys
from officertools.platform_support import platform_profile


LIGHT = {
    "PAGE": "#f5f5f7", "SIDE": "#ececef", "SIDE_MUTED": "#626268",
    "SIDE_ACTIVE": "#dce9f8", "SIDE_INK": "#45454b", "SIDE_TITLE": "#1d1d1f",
    "SIDE_SELECTED": "#005bb5", "CARD": "#ffffff", "INK": "#1d1d1f",
    "MUTED": "#626268", "LINE": "#dcdce1", "ACCENT": "#0066cc",
    "ACCENT_ACTIVE": "#004e9c", "BUTTON_HOVER": "#e8f0fa", "ON_ACCENT": "#fefeff",
    "SCROLL": "#c3c3c9", "SCROLL_HOVER": "#96969e",
    "SIDE_SCROLL": "#bbbbc2", "SIDE_SCROLL_HOVER": "#92929b",
}
DARK = {
    "PAGE": "#1c1c1e", "SIDE": "#242426", "SIDE_MUTED": "#aaaab2",
    "SIDE_ACTIVE": "#243b55", "SIDE_INK": "#d2d2d7", "SIDE_TITLE": "#f5f5f7",
    "SIDE_SELECTED": "#91c4ff", "CARD": "#2c2c2e", "INK": "#f5f5f7",
    "MUTED": "#aaaab2", "LINE": "#444448", "ACCENT": "#91c4ff",
    "ACCENT_ACTIVE": "#b7d8ff", "BUTTON_HOVER": "#35465b", "ON_ACCENT": "#102640",
    "SCROLL": "#505055", "SCROLL_HOVER": "#73737b",
    "SIDE_SCROLL": "#54545b", "SIDE_SCROLL_HOVER": "#76767f",
}


def system_theme():
    try:
        profile = platform_profile(sys.platform)
        if profile.name == "win32":
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
                value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return "dark" if value == 0 else "light"
        if not profile.appearance_command:
            return "light"
        result = subprocess.run(list(profile.appearance_command), capture_output=True, text=True, timeout=1)
        if result.returncode == 0 and "dark" in result.stdout.lower():
            return "dark"
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return "light"


def palette(name):
    return dict(DARK if name == "dark" else LIGHT)
