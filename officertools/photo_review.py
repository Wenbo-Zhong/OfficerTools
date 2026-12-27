"""Review similar photos with reversible backup and optional Windows Trash."""
import os
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from PIL import Image, ImageDraw, ImageTk

from officertools.backup_restore import open_restore_dialog
from officertools.engine.common import Job, open_folder
from officertools.engine.duplicate_cleanup import identity, quarantine_photo
from officertools.engine.files import similar_photo_groups
from officertools.engine.photo_match import Comparison, display_rgba, mismatch_reason, signature
from officertools.engine.photo_original import comparison_score, display_signature


def preview_image(frame):
    """Show transparent areas against a neutral checkerboard, after scaling."""
    frame.thumbnail((420, 370))
    if frame.getchannel("A").getextrema() == (255, 255):
        return frame
    board = Image.new("RGBA", frame.size, "#eeeeee")
    pen = ImageDraw.Draw(board)
    for y in range(0, frame.height, 12):
        for x in range(12 if y % 24 else 0, frame.width, 24):
            pen.rectangle((x, y, x+11, y+11), fill="#b8b8b8")
    board.alpha_composite(frame)
    return board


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
        self.window.bind("<Destroy>", self.destroy, add="+")
        self.after_id = None
        self.status = ttk.Label(self.window, text="正在查找相似图片…", padding=10)
        self.status.pack(fill="x")
        self.scan_note = ttk.Label(self.window, padding=(10, 0))
        self.scan_note.pack(fill="x")
        self.position = 0
        self.groups = []
        self.records, self.signatures = {}, {}
        self.display_checks = {}
        self.policy = None
        self.busy = False
        self.backup = Path(output) / "重复图片备份"
        source = Path(options.get("dir") or ".").resolve()
        if self.backup.resolve() == source or source in self.backup.resolve().parents:
            self.backup = source.parent / (source.name + "_重复图片备份")
        actions = ttk.Frame(self.window, padding=8)
        actions.pack(fill="x")
        ttk.Button(actions, text="恢复备份", command=self.open_restore).pack(side="left", padx=4)
        def open_backup():
            self.backup.mkdir(parents=True, exist_ok=True)
            open_folder(self.backup)
        ttk.Button(actions, text="打开备份目录", command=open_backup).pack(side="left", padx=4)
        self.result = queue.Queue()

        def search():
            try:
                job = Job("dup-photos", options, output, cancel=self.cancel)
                self.policy = Comparison.from_job(job)
                warnings = []
                groups = list(similar_photo_groups(job, warnings))
                records, signatures = {}, {}
                for group in groups:
                    for path in group:
                        job.checkpoint()
                        stamp = identity(path)
                        signatures[path] = self.policy.signature(path, job.checkpoint)
                        if self.policy.mode == "original-pixels":
                            self.display_checks[path] = signature(path, job.checkpoint)
                        if identity(path) != stamp:
                            raise ValueError("扫描期间图片发生变化，请重新扫描：" + str(path))
                        records[path] = stamp
                self.result.put((groups, records, signatures, warnings, None))
            except Exception as exc:
                self.result.put(([], {}, {}, [], str(exc)))

        threading.Thread(target=search, daemon=True).start()
        self.after_id = self.window.after(80, self.loaded)

    def destroy(self, event):
        if event.widget == self.window:
            self.cancel.set()
            if self.after_id:
                self.window.after_cancel(self.after_id)
                self.after_id = None

    def loaded(self):
        self.after_id = None
        try:
            self.groups, self.records, self.signatures, warnings, error = self.result.get_nowait()
        except queue.Empty:
            self.after_id = self.window.after(80, self.loaded)
            return
        if warnings:
            self.scan_note.configure(text="有 {} 张图片未参与比较：{}".format(len(warnings), warnings[0]))
            ttk.Button(self.window, text="查看未读取图片", command=lambda: messagebox.showinfo(
                "未参与比较的图片", "\n".join(warnings), parent=self.window)).pack()
        if not self.groups:
            self.status.configure(text=error or "没有找到相似图片。")
            return
        if self.policy.mode == "original-pixels":
            note = self.policy.description
            if warnings:
                note += "\n{} 张图片未参与比较，详情见「查看未读取图片」。".format(len(warnings))
            self.scan_note.configure(text=note, wraplength=940)
        bar = ttk.Frame(self.window, padding=8)
        bar.pack(fill="x")
        for label, step in (("上一组", -1), ("下一组", 1)):
            ttk.Button(bar, text=label, command=lambda delta=step: self.show_group(delta)).pack(side="left", padx=4)
        self.frame_bar = ttk.Frame(bar)
        self.previous_frame = ttk.Button(self.frame_bar, text="上一帧", command=lambda: self.change_frame(-1))
        self.next_frame = ttk.Button(self.frame_bar, text="下一帧", command=lambda: self.change_frame(1))
        self.frame_label = ttk.Label(self.frame_bar)
        for widget in (self.previous_frame, self.frame_label, self.next_frame):
            widget.pack(side="left", padx=4)
        body = ttk.Frame(self.window)
        body.pack(fill="both", expand=True)
        self.panes = []
        self.remove_buttons = []
        self.recycle_buttons = []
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
            button = ttk.Button(pane, text="移到可恢复备份", command=lambda side=column: self.move_to_backup(side))
            button.pack(anchor="w")
            self.remove_buttons.append(button)
            if os.name == "nt":
                button = ttk.Button(pane, text="移入回收站", command=lambda side=column: self.recycle(side))
                button.pack(anchor="w")
                self.remove_buttons.append(button)
                self.recycle_buttons.append(button)
            self.panes.append((selector, photo, meta))
        self.comparison = ttk.Label(self.window, padding=8, wraplength=940)
        self.comparison.pack(fill="x")
        self.show_group()

    def show_group(self, step=0):
        if self.busy:
            return
        self.position = min(max(0, self.position + step), len(self.groups) - 1)
        paths = self.groups[self.position]
        self.frame_index = 0
        self.preview_errors = set()
        self.current_luma = {}
        self.sequence = self.signatures[paths[0]] if self.policy.mode == "safe" else None
        self.frame_count = len(self.sequence.frames) if self.sequence else 1
        if self.frame_count > 1:
            self.frame_bar.pack(side="left", padx=14)
        else:
            self.frame_bar.pack_forget()
        self.metrics = []
        for path in paths:
            try:
                if self.sequence:
                    first = self.signatures[path].frames[0]
                    size = first.width, first.height
                else:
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
        # Set both selectors before previewing: the previous group's index may
        # be out of range when this group has fewer members.
        for side, index in enumerate((recommended, alternate)):
            selector, _, _ = self.panes[side]
            selector.configure(values=["{} {}".format("建议保留 ·" if i == recommended else str(i+1) + " ·",
                                                       path.name) for i, path in enumerate(paths)])
            selector.current(index)
        self.change_frame(0)

    def change_frame(self, delta):
        if self.busy:
            return
        self.frame_index = min(max(0, self.frame_index + delta), self.frame_count - 1)
        if self.frame_count > 1:
            poster = int(self.sequence.has_poster)
            if poster and self.frame_index == 0:
                title = "封面（不参与播放）"
            else:
                title = "第 {} / {} 帧".format(self.frame_index + 1 - poster, self.frame_count - poster)
                duration = self.sequence.durations[self.frame_index]
                if duration:
                    title += " · {:g} 毫秒".format(duration)
            self.frame_label.configure(text=title)
            self.previous_frame.configure(state="normal" if self.frame_index else "disabled")
            self.next_frame.configure(state="normal" if self.frame_index+1 < self.frame_count else "disabled")
        for side in range(2):
            self.preview(side)

    def preview(self, side):
        selector, photo, meta = self.panes[side]
        index = selector.current()
        if index < 0:
            return
        path = self.groups[self.position][index]
        try:
            with Image.open(path) as image:
                frame = display_rgba(image, self.frame_index)
                width, height = frame.size
                transparent = frame.getchannel("A").getextrema()[0] < 255
                if self.policy.mode == "safe":
                    self.current_luma[side] = (path, self.frame_index, display_signature(frame))
                photo.image = ImageTk.PhotoImage(preview_image(frame), master=self.window)
            self.preview_errors.discard(side)
            photo.configure(image=photo.image, text="")
            size = self.metrics[index][1]
            meta.configure(text="{} × {} · {:.1f} KiB{}\n{}".format(
                width, height, size / 1024, " · 含透明像素" if transparent else "", path))
        except (OSError, ValueError, EOFError, Image.DecompressionBombError) as exc:
            self.preview_errors.add(side)
            photo.configure(image="", text="无法预览")
            meta.configure(text=str(exc))
        self.compare()

    def pair_warning(self, path, kept):
        if self.policy.mode == "original-pixels":
            return mismatch_reason(self.display_checks[path], self.display_checks[kept], Comparison().threshold)

    def compare(self):
        paths = self.groups[self.position]
        selected = [pane[0].current() for pane in self.panes]
        valid = all(0 <= index < len(paths) for index in selected)
        can_move = False
        warning = None
        if not valid or self.preview_errors:
            message = "图片无法预览，请重新扫描后再处理。"
        elif selected[0] == selected[1]:
            message = "左右当前是同一张图片，请选择另一张进行对比。"
        else:
            a, b = (self.signatures[paths[index]] for index in selected)
            score = self.policy.score(a, b)
            if score is None:
                message = "所选图片尺寸不同，请重新扫描后再处理。"
            elif self.policy.mode == "original-pixels":
                # A and B can each match the representative without matching
                # each other. Only enable cleanup for the pair being shown.
                can_move = score >= self.policy.threshold
                message = ("原版亮度差评分 {:.1f}% · 当前两张{}达到 {}% · 同组仅保证与代表图匹配 · 清理前请核对画面"
                           ).format(score, "已" if can_move else "未", self.policy.threshold)
                if can_move:
                    warning = self.pair_warning(*(paths[index] for index in selected))
                    if warning:
                        message += f"\n注意，{warning}。仅可手动移到可恢复备份。"
            else:
                can_move = self.policy.matches(a, b)
                message = ("结构相似度 {:.1f}% · 颜色、透明度、比例及各帧已校验 · 清理前请核对画面".format(score)
                           if can_move else "图片已经变化，请重新扫描后再处理。")
                if all(self.current_luma.get(side, ())[:2] == (paths[index], self.frame_index)
                       for side, index in enumerate(selected)):
                    value = comparison_score(self.current_luma[0][2], self.current_luma[1][2])
                    if value is not None:
                        message += f"\n当前帧白底亮度差评分 {value:.1f}%（仅供对照，不参与筛选）"
        self.comparison.configure(text=message)
        for button in self.remove_buttons:
            enabled = can_move and not self.busy and not (warning and button in self.recycle_buttons)
            button.configure(state="normal" if enabled else "disabled")

    def selection_pair(self, side):
        paths = self.groups[self.position]
        index = self.panes[side][0].current()
        if len(paths) < 2 or not 0 <= index < len(paths):
            return None
        other = self.panes[1-side][0].current()
        if other == index or not 0 <= other < len(paths) or self.preview_errors:
            return None
        return index, paths[index], paths[other]

    def check_pair(self, path, kept):
        if identity(path) != self.records[path] or identity(kept) != self.records[kept]:
            raise ValueError("文件已变化，请重新扫描后再处理。")
        self.policy.validate_cleanup(path, kept)

    def move_to_backup(self, side):
        if self.busy:
            return
        pair = self.selection_pair(side)
        if pair is None:
            return
        index, path, kept = pair
        if not messagebox.askyesno("移到可恢复备份", "移动：{}\n保留：{}\n\n备份目录：{}".format(
                path, kept, self.backup), parent=self.window):
            return
        warning = self.pair_warning(path, kept)
        if warning and not messagebox.askyesno(
                "核对画面差异", f"{warning}，即使亮度评分为 100% 也可能是不同图片。"
                f"\n\n已核对画面，仍要将 {path.name} 移到可恢复备份吗？",
                parent=self.window, icon=messagebox.WARNING, default=messagebox.NO):
            return
        group = self.groups[self.position]
        results = queue.Queue()
        self.busy = True
        self.status.configure(text="正在核验图片并移动到可恢复备份…")
        for button in self.remove_buttons:
            button.configure(state="disabled")
        def action():
            error = None
            try:
                quarantine_photo(path, kept, self.records[path], self.records[kept], self.backup,
                                 comparison=self.policy, confirmed_warning=warning)
            except (OSError, ValueError) as exc:
                error = str(exc)
            results.put(error)
        def finish():
            self.after_id = None
            try:
                error = results.get_nowait()
            except queue.Empty:
                self.after_id = self.window.after(80, finish)
                return
            self.busy = False
            if error:
                messagebox.showerror("备份未完成", error, parent=self.window)
            else:
                group.pop(index)
            self.show_group()
        threading.Thread(target=action, daemon=True).start()
        self.after_id = self.window.after(80, finish)

    def open_restore(self):
        return open_restore_dialog(self.window, self.backup, lambda: self.scan_note.configure(
            text="恢复后请重新打开重复图片工具，重新扫描。"))

    def recycle(self, side):
        if self.busy:
            return
        pair = self.selection_pair(side)
        if pair is None:
            return
        index, path, kept = pair
        if not messagebox.askyesno("移入回收站", "确认处理此图片？\n" + str(path), parent=self.window):
            return
        try:
            self.check_pair(path, kept)
            recycle_photo(path)
        except (OSError, ValueError) as exc:
            messagebox.showerror("移入回收站", str(exc), parent=self.window)
            return
        self.groups[self.position].pop(index)
        self.show_group()
