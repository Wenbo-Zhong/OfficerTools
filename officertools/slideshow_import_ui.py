"""Explicit effect/timing choices when importing an original PSK project."""
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .engine.slideshow_effects import EFFECTS, EFFECT_LABELS
from .engine.slideshow_psk import read_project, import_project, original_timing
from .engine.common import Cancelled


class ImportDialog:
    def __init__(self, host, path):
        self.host = host
        self.project = read_project(path)
        self.events, self.cancel = queue.Queue(), threading.Event()
        self.busy = False
        self.window = tk.Toplevel(host.win)
        self.window.title("导入原版 PSK 工程")
        self.window.geometry(host.app._geo(730, 620))
        self.window.minsize(620, 520)
        body = ttk.Frame(self.window, padding=16)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="{} · {} 张图片 · {} 段音乐".format(
            self.project.path.name, len(self.project.images), len(self.project.music))).pack(anchor="w")
        ttk.Label(body, text="恢复素材顺序、循环、背景、边框、缩放和压缩尺寸。请为原版效果选择"
                  "导入后的转场，并设置播放时长。工程会保留原始 XML 和参数。", wraplength=670).pack(fill="x", pady=10)
        timing = ttk.Frame(body)
        timing.pack(fill="x", pady=6)
        self.interval = tk.StringVar(master=self.window, value="4")
        self.duration = tk.StringVar(master=self.window, value="0.7")
        for label, var in (("每张总时长（秒）", self.interval), ("其中转场时长（秒）", self.duration)):
            ttk.Label(timing, text=label).pack(side="left", padx=5)
            entry = ttk.Entry(timing, textvariable=var, width=8)
            entry.pack(side="left", padx=5)
            if var is self.duration:
                self.duration_entry = entry
        original = self.project.configs
        step = original_timing(self.project)
        self.use_original_timing = tk.BooleanVar(master=self.window, value=step is not None)
        if step:
            self.timing_button = ttk.Checkbutton(
                body, variable=self.use_original_timing, command=self._toggle_timing,
                text="使用工程中的转场步进（每步 {}%，间隔 {} ms，精确计时{}）".format(
                    step["transition-step"], step["transition-delay"],
                    "开启" if step["transition-exact"] == "1" else "关闭"))
            self.timing_button.pack(anchor="w", pady=4)
            self._toggle_timing()
            note = "取消勾选后可自定义转场时长。"
        else:
            note = "步进设置缺失或超出支持范围，请自定义转场时长。"
        ttk.Label(body, text="原版显示间隔 {}。{}".format(original.get("DisplayInterval", "未记载"), note),
                  wraplength=670).pack(fill="x", pady=6)
        listing = ttk.Frame(body)
        listing.pack(fill="both", expand=True)
        canvas = tk.Canvas(listing, highlightthickness=0)
        scrollbar = ttk.Scrollbar(listing, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        rows = ttk.Frame(canvas)
        item = canvas.create_window((0, 0), window=rows, anchor="nw")
        rows.bind("<Configure>", lambda event: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(item, width=event.width))
        rows.columnconfigure(0, weight=1)
        self.mapping = {}
        for index, effect in enumerate(self.project.effects):
            ttk.Label(rows, text=effect or "（原版未指定效果）", wraplength=320).grid(
                row=index, column=0, sticky="w", padx=5, pady=7)
            var = tk.StringVar(master=self.window)
            ttk.Combobox(rows, textvariable=var, values=EFFECT_LABELS, state="readonly", width=24).grid(
                row=index, column=1, padx=5, pady=7)
            self.mapping[effect] = var
        actions = ttk.Frame(body)
        actions.pack(fill="x", pady=(12, 0))
        ttk.Button(actions, text="取消", command=self.close).pack(side="right", padx=5)
        self.import_button = ttk.Button(actions, text="选择保存位置并导入", command=self.apply)
        self.import_button.pack(side="right", padx=5)
        self.status = tk.StringVar(master=self.window)
        ttk.Label(actions, textvariable=self.status).pack(side="left", padx=5)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Destroy>", lambda event: self.cancel.set() if event.widget == self.window else None)

    def _toggle_timing(self):
        self.duration_entry.configure(state="disabled" if self.use_original_timing.get() else "normal")

    def close(self):
        if self.busy:
            self.cancel.set()
            self.status.set("正在取消并清理临时素材…")
        else:
            self.window.destroy()

    def apply(self):
        if self.busy:
            return
        choices = {}
        for name, var in self.mapping.items():
            if var.get() not in EFFECT_LABELS:
                messagebox.showerror("尚未选择转场", "请为每一种原版效果选择转场。", parent=self.window)
                return
            choices[name] = EFFECTS[EFFECT_LABELS.index(var.get())]
        parent = filedialog.askdirectory(title="选择导入工程的保存位置", parent=self.window)
        if not parent:
            return
        base = Path(parent) / (self.project.path.stem + "-导入")
        destination = base
        suffix = 2
        while destination.exists():
            destination = base.with_name(base.name + "-" + str(suffix))
            suffix += 1
        use_steps = self.use_original_timing.get()
        interval, duration = self.interval.get(), "0.7" if use_steps else self.duration.get()
        self.busy = True
        self.cancel.clear()
        self.import_button.configure(state="disabled")
        self.status.set("正在导入素材…")

        def check():
            if self.cancel.is_set():
                raise Cancelled("已取消导入。")

        def worker():
            try:
                result = import_project(self.project, destination, choices, interval, duration, check,
                                        use_original_timing=use_steps)
                self.events.put(("ok", result, destination))
            except Exception as exc:
                self.events.put(("error", exc, destination))
        threading.Thread(target=worker, daemon=True).start()
        self.window.after(50, self.poll)

    def poll(self):
        try:
            kind, result, destination = self.events.get_nowait()
        except queue.Empty:
            self.window.after(50, self.poll)
            return
        self.busy = False
        self.import_button.configure(state="normal")
        self.status.set("")
        if kind == "ok":
            values = result
            self.host.restore_slideshow_project(values)
            self.host.write("已导入原版 PSK：{} 张图片、{} 段音乐。新工程：{}\n"
                            "已按本次选择设置转场与时长；原版参数保存在同目录。".format(
                                len(self.project.images), len(self.project.music), destination / "project.json"))
            self.window.destroy()
        elif isinstance(result, Cancelled):
            self.window.destroy()
        else:
            messagebox.showerror("PSK 导入失败", str(result), parent=self.window)
