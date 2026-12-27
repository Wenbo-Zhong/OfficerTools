"""Explicit original effect/timing selection for PSK export."""
from collections import Counter
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .engine.common import Cancelled, Job
from .engine.slideshow_effects import EFFECTS, EFFECT_LABELS, overrides, psk_origin, slides
from .engine.slideshow_psk import read_project
from .engine.slideshow_psk_export import export_project, extraction_directory, shared_steps, TIMING_FIELDS


def effect_groups(template, items, values):
    """Two original effects mapped to the same local preview must stay distinct."""
    records = overrides(values.get("slide-settings", ""))
    result = []
    for item in items:
        record = records.get(str(item["file"].resolve()), {})
        original = None
        if "psk-origin" in record:
            digest, number, effect = psk_origin(record["psk-origin"])
            if digest == template.digest and number <= len(template.images) and effect == item["effect"]:
                original = template.images[number-1]["effect"]
        result.append((item["effect"], original))
    return result


class ExportDialog:
    def __init__(self, host, template_path):
        self.host = host
        self.template = read_project(template_path)
        self.values = host.values()
        self.items = slides(Job("slideshow", self.values, self.template.path.parent))
        self.events, self.cancel = queue.Queue(), threading.Event()
        self.busy = False
        self.window = tk.Toplevel(host.win)
        self.window.title("导出原版 PSK 工程")
        self.window.geometry(host.app._geo(760, 660))
        self.window.minsize(640, 540)
        body = ttk.Frame(self.window, padding=16)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="样板：{} · 导出当前 {} 张图片".format(
            self.template.path.name, len(self.items))).pack(anchor="w")
        ttk.Label(body, text="同一 PSK 导入后未换转场的图片会预选原有效果，可手动调整。原版播放使用下方计时值，"
                  "本项目的每张秒数不会自动换算。图片包含本次编辑和压缩，音乐保留原文件。"
                  "Windows 原版载入与音乐播放仍待实测。", wraplength=700).pack(fill="x", pady=10)
        directory = ttk.Frame(body)
        directory.pack(fill="x", pady=5)
        ttk.Label(directory, text="Windows 原版工程解包目录").pack(anchor="w")
        self.directory = tk.StringVar(master=self.window, value=extraction_directory(self.template))
        ttk.Entry(directory, textvariable=self.directory).pack(fill="x", pady=5)
        ttk.Label(directory, text="已填入样板中记录的目录；原版使用其他目录时，请填写其完整路径。",
                  wraplength=700).pack(anchor="w")
        timing = ttk.Frame(body)
        timing.pack(fill="x", pady=10)
        self.timing = {}
        steps = shared_steps(self.items)
        initial = {**self.template.configs, **steps}
        for column, (name, label) in enumerate(zip(
                TIMING_FIELDS, ("显示间隔（原版值）", "转场步长（%）", "步进间隔（毫秒）"))):
            ttk.Label(timing, text=label).grid(row=0, column=column, sticky="w", padx=5)
            var = tk.StringVar(master=self.window, value=initial.get(name, ""))
            ttk.Entry(timing, textvariable=var, width=16).grid(row=1, column=column, sticky="ew", padx=5)
            self.timing[name] = var
            timing.columnconfigure(column, weight=1)
        self.exact = tk.BooleanVar(master=self.window, value=initial.get("ExactTiming") in ("1", "-1"))
        self.exact_button = ttk.Checkbutton(timing, text="精确计时", variable=self.exact)
        self.exact_button.grid(row=2, column=0, sticky="w", padx=5)
        explanation = ("已沿用当前工程的统一步进设置。" if steps else
                       "PSK 只保存一组步进参数，当前按样板填写。")
        ttk.Label(timing, text=explanation).grid(row=2, column=1, columnspan=2, sticky="w", padx=5)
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
        rows.columnconfigure(1, weight=1)
        self.mapping = {}
        effects = self.template.effects
        # Keep an empty original effect distinguishable from an unselected row.
        self.choices = ["{}. {}".format(index, effect or "（原版未指定效果）")
                        for index, effect in enumerate(effects, 1)]
        self.groups = effect_groups(self.template, self.items, self.values)
        initial_by_name = dict(zip(effects, self.choices))
        counts = Counter(self.groups)
        for row, (group, count) in enumerate(counts.items()):
            effect, original = group
            ttk.Label(rows, text="{} · {} 张{}".format(
                EFFECT_LABELS[EFFECTS.index(effect)], count, " · 已匹配原工程" if original is not None else "")).grid(
                    row=row, column=0, sticky="w", padx=5, pady=8)
            var = tk.StringVar(master=self.window, value=initial_by_name.get(original, ""))
            ttk.Combobox(rows, textvariable=var, values=self.choices, state="readonly").grid(
                row=row, column=1, sticky="ew", padx=5, pady=8)
            self.mapping[group] = var
        actions = ttk.Frame(body)
        actions.pack(fill="x", pady=(12, 0))
        ttk.Button(actions, text="取消", command=self.close).pack(side="right", padx=5)
        self.export_button = ttk.Button(actions, text="选择位置并导出 PSK", command=self.apply)
        self.export_button.pack(side="right", padx=5)
        self.status = tk.StringVar(master=self.window)
        ttk.Label(actions, textvariable=self.status).pack(side="left", padx=5)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Destroy>", lambda event: self.cancel.set() if event.widget == self.window else None)

    def close(self):
        if self.busy:
            self.cancel.set()
            self.status.set("正在取消并清理临时素材…")
        else:
            self.window.destroy()

    def apply(self):
        if self.busy:
            return
        selected = {}
        originals = dict(zip(self.choices, self.template.effects))
        for group, var in self.mapping.items():
            if var.get() not in self.choices:
                messagebox.showerror("尚未选择原版效果", "请为每一种当前转场选择原版效果。", parent=self.window)
                return
            selected[group] = originals[var.get()]
        path = filedialog.asksaveasfilename(parent=self.window, title="保存原版 PSK 工程",
                                          defaultextension=".psk", filetypes=[("原版 PSK 工程", "*.psk")])
        if not path:
            return
        directory = self.directory.get()
        timing = {key: var.get() for key, var in self.timing.items()}
        timing["ExactTiming"] = "-1" if self.exact.get() else "0"
        effects = [selected[group] for group in self.groups]
        self.busy = True
        self.cancel.clear()
        self.export_button.configure(state="disabled")
        self.status.set("正在打包工程素材…")

        def check():
            if self.cancel.is_set():
                raise Cancelled("已取消导出。")

        def worker():
            try:
                result = export_project(self.template, path, self.values, effects, directory, timing, check)
                self.events.put(("ok", result))
            except Exception as exc:
                self.events.put(("error", exc))
        threading.Thread(target=worker, daemon=True).start()
        self.window.after(50, self.poll)

    def poll(self):
        if not self.window.winfo_exists():
            return
        try:
            kind, result = self.events.get_nowait()
        except queue.Empty:
            self.window.after(50, self.poll)
            return
        self.busy = False
        self.export_button.configure(state="normal")
        self.status.set("")
        if kind == "ok":
            self.host.write("已导出 PSK：{}。\n素材已装入工程；原版效果与计时按本次选择保存。"
                            "Windows 原版载入与音乐播放尚未验收。".format(result))
            self.window.destroy()
        elif isinstance(result, Cancelled):
            self.window.destroy()
        else:
            messagebox.showerror("PSK 导出失败", str(result), parent=self.window)
