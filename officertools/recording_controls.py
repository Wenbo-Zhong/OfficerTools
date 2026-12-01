"""Windows recording hotkeys and a click-through pointer highlight."""
import ctypes
from ctypes import wintypes
import threading
import tkinter as tk


def start_hotkeys(job, events):
    def listen():
        user = ctypes.WinDLL("user32", use_last_error=True)
        # Ctrl+Shift+F9 pauses/resumes, and Ctrl+Shift+F10 stops.
        bindings = ((1, 0x78), (2, 0x79))
        registered = [number for number, key in bindings
                      if user.RegisterHotKey(None, number, 0x4006, key)]
        if len(registered) != len(bindings):
            events.put(("notice", "部分录屏快捷键已被占用，可以使用录屏控制按钮。"))
        message = wintypes.MSG()
        try:
            while not job.cancel.wait(.035):
                while user.PeekMessageW(ctypes.byref(message), None, 0x312, 0x312, 1):
                    if message.wParam == 1:
                        events.put(("toggle-pause", None))
                    elif message.wParam == 2:
                        job.cancel.set()
        finally:
            for number in registered:
                user.UnregisterHotKey(None, number)

    worker = threading.Thread(target=listen, daemon=True)
    worker.start()
    return worker


class PointerHighlight:
    def __init__(self, parent):
        self.window = tk.Toplevel(parent)
        self.window.overrideredirect(True)
        self.window.attributes("-topmost", True, "-transparentcolor", "#ff00ff")
        self.window.geometry("44x44")
        canvas = tk.Canvas(self.window, width=44, height=44, bg="#ff00ff", highlightthickness=0)
        canvas.pack()
        canvas.create_oval(3, 3, 40, 40, outline="#ffcb44", width=4)
        self.window.update_idletasks()
        self.user = ctypes.WinDLL("user32", use_last_error=True)
        self.user.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        self.user.GetAncestor.restype = wintypes.HWND
        self.user.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        self.user.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.LONG]
        self.user.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int,
                                           ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        self.handle = self.user.GetAncestor(self.window.winfo_id(), 2)
        # Transparent hit testing, no activation, no Alt-Tab entry.
        style = self.user.GetWindowLongW(self.handle, -20)
        self.user.SetWindowLongW(self.handle, -20, style | 0x080000A0)
        self.update()

    def update(self):
        pointer = wintypes.POINT()
        if self.user.GetCursorPos(ctypes.byref(pointer)):
            self.user.SetWindowPos(self.handle, None, pointer.x - 22, pointer.y - 22, 0, 0, 0x15)
        self.timer = self.window.after(25, self.update)

    def close(self):
        if self.window.winfo_exists():
            self.window.after_cancel(self.timer)
            self.window.destroy()
