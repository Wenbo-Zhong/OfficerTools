"""Human review and reversible cleanup for identical files and audio."""
from datetime import datetime
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from officertools.engine.common import Job, open_folder
from officertools.backup_restore import open_restore_dialog
from officertools.engine.duplicate_cleanup import identity, quarantine
from officertools.engine.files import AUDIO_EXT, duplicate_groups


class DuplicateReview:
    def __init__(self, parent, tool, options, output):
        self.window = tk.Toplevel(parent)
        self.window.title("重复音频试听与清理" if tool == "dup-audio" else "重复文件查看与清理")
        self.window.geometry("1000x620")
        self.cancel = threading.Event()
        self.groups, self.records, self.position = [], {}, 0
        self.backup = Path(output)/"重复文件备份"
        source = Path(options.get("dir") or ".").resolve()
        if self.backup.resolve() == source or source in self.backup.resolve().parents:
            self.backup = source.parent/(source.name+"_重复文件备份")
        self.messages = queue.Queue()
        self.busy = False
        self.status = tk.StringVar(master=self.window, value="正在按内容扫描…")
        ttk.Label(self.window, textvariable=self.status, padding=12).pack(fill="x")
        toolbar = ttk.Frame(self.window, padding=8)
        toolbar.pack(fill="x")
        for text, action in (
            ("上一组", lambda: self.show(-1)), ("下一组", lambda: self.show(1)),
            ("打开/试听选中文件", self.open_selected), ("查看所在目录", self.open_parent),
            ("保留首个，选择其余", self.select_others), ("将选中项移到备份", self.move_selected),
            ("恢复备份", self.open_restore),
        ):
            ttk.Button(toolbar, text=text, command=action).pack(side="left", padx=3)
        self.tree = ttk.Treeview(self.window, columns=("path", "size", "time"), show="headings", selectmode="extended")
        for key, title, width in (("path", "完整路径", 650), ("size", "字节数", 100), ("time", "修改时间", 180)):
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width)
        self.tree.pack(fill="both", expand=True, padx=12, pady=8)
        self.tree.bind("<Double-1>", lambda event: self.open_selected())
        self.backup_label = ttk.Label(self.window, text="可恢复备份目录："+str(self.backup), padding=10)
        self.backup_label.pack(fill="x")
        def search():
            try:
                job = Job(tool, options, output, cancel=self.cancel)
                groups = duplicate_groups(job, AUDIO_EXT if tool == "dup-audio" else None)
                records = {}
                for group in groups:
                    for path in group:
                        job.checkpoint()
                        records[str(path)] = identity(path)
                self.messages.put((groups, records, None))
            except Exception as exc:
                self.messages.put(([], {}, str(exc)))
        self.after_id = self.window.after(80, self.loaded)
        self.window.bind("<Destroy>", self.destroy, add="+")
        threading.Thread(target=search, daemon=True).start()

    def destroy(self, event):
        if event.widget == self.window:
            self.cancel.set()
            if self.after_id:
                self.window.after_cancel(self.after_id)
                self.after_id = None

    def loaded(self):
        self.after_id = None
        try:
            self.groups, self.records, error = self.messages.get_nowait()
        except queue.Empty:
            self.after_id = self.window.after(80, self.loaded)
            return
        if error:
            self.status.set("扫描失败："+error)
        else:
            self.show()

    def show(self, step=0):
        self.tree.delete(*self.tree.get_children())
        if not self.groups:
            self.status.set("没有重复文件。")
            return
        self.position = max(0, min(len(self.groups)-1, self.position+step))
        for index, path in enumerate(self.groups[self.position]):
            if path.exists():
                stat = path.stat()
                self.tree.insert("", "end", iid=str(index), values=(str(path), stat.st_size,
                                 datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S")))
        self.status.set("第 {} / {} 组 · 按完整文件内容相同分组 · 清理时至少保留一份".format(self.position+1, len(self.groups)))

    def selected(self):
        return [self.groups[self.position][int(key)] for key in self.tree.selection()] if self.groups else []

    def open_selected(self):
        selected = self.selected()
        if selected:
            open_folder(selected[0])

    def open_parent(self):
        selected = self.selected()
        if selected:
            open_folder(selected[0].parent)

    def select_others(self):
        self.tree.selection_set(self.tree.get_children()[1:])

    def move_selected(self):
        if self.busy:
            return
        selected = self.selected()
        if not selected:
            return
        kept = [path for path in self.groups[self.position] if path not in selected and path.is_file()]
        if not kept:
            messagebox.showerror("重复文件", "请至少保留同组中的一份文件。", parent=self.window)
            return
        if not messagebox.askyesno("移到备份", "将选中的 {} 个文件移到可恢复备份？\n{}".format(len(selected), self.backup),
                                   parent=self.window):
            return
        results = queue.Queue()
        self.busy = True
        self.status.set("正在核验并移动文件到备份…")
        def action():
            completed = []
            error = None
            try:
                for path in selected:
                    if self.cancel.is_set():
                        break
                    quarantine(path, kept[0], self.records[str(path)], self.backup)
                    completed.append(path)
            except (OSError, ValueError) as exc:
                error = str(exc)
            results.put((completed, error))
        def finish():
            self.after_id = None
            try:
                completed, error = results.get_nowait()
            except queue.Empty:
                self.after_id = self.window.after(80, finish)
                return
            self.busy = False
            if error:
                messagebox.showerror("清理结果", "已处理 {} 项；其余未处理：{}".format(len(completed), error), parent=self.window)
            self.show()
        threading.Thread(target=action, daemon=True).start()
        self.after_id = self.window.after(80, finish)

    def open_restore(self):
        return open_restore_dialog(self.window, self.backup, self.show)
