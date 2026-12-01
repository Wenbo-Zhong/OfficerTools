"""Review similar photos and optionally send individual files to Windows Trash."""
import os
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from PIL import Image, ImageOps, ImageTk

from officertools.engine.common import Job
from officertools.engine.files import similar_photo_groups


def recycle_photo(path):
    import ctypes
    from ctypes import wintypes

    class FileOperation(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT),
                    ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
                    ("fFlags", wintypes.WORD), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]

    kernel = ctypes.WinDLL("kernel32")
    kernel.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
    if kernel.GetDriveTypeW(path.absolute().anchor) != 3:
        raise OSError("只支持将本机固定磁盘上的照片移入回收站。")
    # Keep shell confirmation so disabled or full Recycle Bins are visible.
    operation = FileOperation(wFunc=3, pFrom=str(path.absolute()) + "\0\0", fFlags=0x40)
    shell = ctypes.WinDLL("shell32")
    shell.SHFileOperationW.argtypes = [ctypes.POINTER(FileOperation)]
    shell.SHFileOperationW.restype = ctypes.c_int
    code = shell.SHFileOperationW(ctypes.byref(operation))
    if code or operation.fAnyOperationsAborted:
        raise OSError("回收站操作未完成（{}）。".format(code))


class PhotoReview:
    def __init__(self, parent, options, output):
        self.window = tk.Toplevel(parent)
        self.window.title("重复图片对比")
        self.window.geometry("980x630")
        self.cancel = threading.Event()
        self.window.bind("<Destroy>", lambda event: self.cancel.set() if event.widget == self.window else None)
        self.status = ttk.Label(self.window, text="正在查找相似图片…", padding=10)
        self.status.pack(fill="x")
        self.position = 0
        self.groups = []
        self.result = queue.Queue()

        def search():
            try:
                job = Job("dup-photos", options, output, cancel=self.cancel)
                self.result.put((list(similar_photo_groups(job)), None))
            except Exception as exc:
                self.result.put(([], str(exc)))

        threading.Thread(target=search, daemon=True).start()
        self.window.after(80, self.loaded)

    def loaded(self):
        try:
            self.groups, error = self.result.get_nowait()
        except queue.Empty:
            self.window.after(80, self.loaded)
            return
        if not self.groups:
            self.status.configure(text=error or "没有找到相似图片。")
            return
        bar = ttk.Frame(self.window, padding=8)
        bar.pack(fill="x")
        for label, step in (("上一组", -1), ("下一组", 1)):
            ttk.Button(bar, text=label, command=lambda delta=step: self.show_group(delta)).pack(side="left", padx=4)
        body = ttk.Frame(self.window)
        body.pack(fill="both", expand=True)
        self.panes = []
        for column in range(2):
            pane = ttk.Frame(body, padding=8)
            pane.pack(side="left", fill="both", expand=True)
            selector = ttk.Combobox(pane, state="readonly", width=40)
            selector.pack(fill="x")
            selector.bind("<<ComboboxSelected>>", lambda event, side=column: self.preview(side))
            photo = ttk.Label(pane)
            photo.pack(fill="both", expand=True)
            meta = ttk.Label(pane, wraplength=430)
            meta.pack(fill="x", pady=5)
            if os.name == "nt":
                ttk.Button(pane, text="移入回收站", command=lambda side=column: self.recycle(side)).pack(anchor="w")
            self.panes.append((selector, photo, meta))
        self.show_group()

    def show_group(self, step=0):
        self.position = min(max(0, self.position + step), len(self.groups) - 1)
        paths = self.groups[self.position]
        self.metrics = []
        for path in paths:
            try:
                with Image.open(path) as image:
                    size = image.size
                info = path.stat()
                self.metrics.append((size, info.st_size, info.st_mtime_ns))
            except OSError:
                self.metrics.append(((0, 0), -1, 0))
        recommended = max(range(len(paths)), key=lambda i: (
            self.metrics[i][0][0] * self.metrics[i][0][1], self.metrics[i][1]))
        alternate = next((i for i in range(len(paths)) if i != recommended), recommended)
        self.status.configure(text="第 {} / {} 组 · {} 张图片 · 建议优先保留像素较高的版本".format(
            self.position + 1, len(self.groups), len(paths)))
        for side, index in enumerate((recommended, alternate)):
            selector, _, _ = self.panes[side]
            selector.configure(values=["{} {}".format("建议保留 ·" if i == recommended else str(i+1) + " ·",
                                                       path.name) for i, path in enumerate(paths)])
            selector.current(index)
            self.preview(side)

    def preview(self, side):
        selector, photo, meta = self.panes[side]
        index = selector.current()
        if index < 0:
            return
        path = self.groups[self.position][index]
        try:
            with Image.open(path) as image:
                image.thumbnail((420, 370))
                image = ImageOps.exif_transpose(image)
                image.thumbnail((420, 370))
                photo.image = ImageTk.PhotoImage(image.convert("RGBA"), master=self.window)
            photo.configure(image=photo.image, text="")
            (width, height), size, _ = self.metrics[index]
            meta.configure(text="{} × {} · {:.1f} KiB\n{}".format(width, height, size / 1024, path))
        except OSError as exc:
            photo.configure(image="", text="无法预览")
            meta.configure(text=str(exc))

    def recycle(self, side):
        paths = self.groups[self.position]
        if len(paths) < 2:
            return
        index = self.panes[side][0].current()
        if index < 0:
            return
        path = paths[index]
        if not messagebox.askyesno("移入回收站", "确认处理此图片？\n" + str(path), parent=self.window):
            return
        try:
            current = path.stat()
            if path.is_symlink() or (current.st_size, current.st_mtime_ns) != self.metrics[index][1:]:
                raise OSError("文件已变化，请重新扫描后再处理。")
            recycle_photo(path)
        except OSError as exc:
            messagebox.showerror("移入回收站", str(exc), parent=self.window)
            return
        paths.pop(index)
        self.show_group()
