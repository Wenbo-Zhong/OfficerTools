"""Picture editing with source-coordinate crop selection and reversible operations."""
import json
import math
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from PIL import Image, ImageTk

from .engine.slideshow_edits import apply, automatic_threshold, edits, prepared_image, validate


class ImageEditor:
    def __init__(self, host):
        self.host = host
        self.files = list(dict.fromkeys(Path(p).resolve() for p in host.vars["files"].get().split("|") if p))
        if not self.files:
            raise ValueError("请先添加幻灯片图片。")
        self.custom = edits(host.vars["image-edits"].get())
        self.history, self.future = {}, {}
        self.cancel = threading.Event()
        self.busy, self.pending, self.worker = False, None, None
        self.image, self.crop_box, self.drag = None, None, None
        self.window = tk.Toplevel(host.win)
        self.window.title("幻灯片图片编辑")
        self.window.geometry(host.app._geo(1050, 760))
        self.window.minsize(880, 650)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        body = ttk.Frame(self.window, padding=10)
        body.pack(fill="both", expand=True)
        self.listing = tk.Listbox(body, width=27, selectmode="extended", exportselection=False)
        self.listing.pack(side="left", fill="y", padx=(0, 10))
        view = ttk.Frame(body)
        view.pack(side="left", fill="both", expand=True)
        self.canvas = tk.Canvas(view, background="#30343a", highlightthickness=0)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        horizontal = ttk.Scrollbar(view, orient="horizontal", command=self.canvas.xview)
        vertical = ttk.Scrollbar(view, orient="vertical", command=self.canvas.yview)
        horizontal.grid(row=1, column=0, sticky="ew")
        vertical.grid(row=0, column=1, sticky="ns")
        self.canvas.configure(xscrollcommand=horizontal.set, yscrollcommand=vertical.set)
        view.rowconfigure(0, weight=1)
        view.columnconfigure(0, weight=1)
        self.zoom = tk.StringVar(master=self.window, value="适应窗口")
        zooms = ttk.Combobox(view, textvariable=self.zoom, state="readonly",
                             values=("适应窗口", "25%", "50%", "100%", "200%"), width=12)
        zooms.grid(row=2, column=0, sticky="w", pady=5)
        zooms.bind("<<ComboboxSelected>>", self.draw)
        self.canvas.bind("<Configure>", self.draw)
        self.canvas.bind("<ButtonPress-1>", self.crop_start)
        self.canvas.bind("<B1-Motion>", self.crop_drag)
        self.canvas.bind("<ButtonRelease-1>", self.crop_end)
        self.listing.bind("<<ListboxSelect>>", self.select)
        panel = ttk.Frame(self.window, padding=(10, 0, 10, 8))
        panel.pack(fill="x")
        self.buttons = []

        def button(row, label, callback):
            control = ttk.Button(row, text=label, command=callback)
            control.pack(side="left", padx=3, pady=3)
            self.buttons.append(control)
            return control

        row = ttk.Frame(panel)
        row.pack(fill="x")
        for label, operation in (("水平翻转", {"kind": "flip-horizontal"}),
                                 ("垂直翻转", {"kind": "flip-vertical"}),
                                 ("左转 90°", {"kind": "rotate", "angle": 90, "smooth": True}),
                                 ("右转 90°", {"kind": "rotate", "angle": -90, "smooth": True}),
                                 ("灰度", {"kind": "grayscale"}), ("边缘检测", {"kind": "edges"})):
            button(row, label, lambda op=operation: self.apply_operation(op))
        button(row, "撤销", self.undo)
        button(row, "重做", self.redo)
        button(row, "恢复选中原图", self.reset)

        row = ttk.Frame(panel)
        row.pack(fill="x")
        self.angle = tk.StringVar(master=self.window, value="0")
        self.smooth = tk.BooleanVar(master=self.window, value=True)
        ttk.Label(row, text="旋转角度（正数向左）").pack(side="left")
        ttk.Spinbox(row, from_=-360, to=360, increment=.1, textvariable=self.angle, width=7).pack(side="left")
        ttk.Checkbutton(row, text="边缘柔化", variable=self.smooth).pack(side="left", padx=5)
        button(row, "应用旋转", self.rotate)
        self.maximum = tk.StringVar(master=self.window, value="10")
        ttk.Label(row, text="纠偏角度范围 ±").pack(side="left", padx=(15, 0))
        ttk.Spinbox(row, from_=.2, to=90, textvariable=self.maximum, width=6).pack(side="left")
        button(row, "自动纠偏选中图片", self.deskew)

        row = ttk.Frame(panel)
        row.pack(fill="x")
        self.crop_vars = []
        ttk.Label(row, text="裁剪（在预览中拖选）").pack(side="left")
        for label in ("左", "上", "右", "下"):
            ttk.Label(row, text=label).pack(side="left", padx=(8, 0))
            value = tk.StringVar(master=self.window, value="0")
            self.crop_vars.append(value)
            ttk.Entry(row, textvariable=value, width=6).pack(side="left")
        button(row, "裁剪当前图片", self.crop)
        button(row, "取消框选", self.clear_crop)

        row = ttk.Frame(panel)
        row.pack(fill="x")
        self.factors = {}
        for kind, label in (("brightness", "亮度"), ("contrast", "对比度"), ("sharpness", "锐化")):
            value = tk.StringVar(master=self.window, value="1.2")
            self.factors[kind] = value
            ttk.Label(row, text=label + "倍数").pack(side="left", padx=(5, 0))
            ttk.Spinbox(row, from_=0, to=10, increment=.1, textvariable=value, width=5).pack(side="left")
            button(row, "应用" + label, lambda k=kind: self.adjust(k))

        row = ttk.Frame(panel)
        row.pack(fill="x")
        self.level = tk.StringVar(master=self.window, value="128")
        self.dither = tk.StringVar(master=self.window, value="阈值")
        ttk.Label(row, text="黑白阈值").pack(side="left")
        ttk.Spinbox(row, from_=0, to=255, textvariable=self.level, width=6).pack(side="left")
        button(row, "自动阈值", self.auto_level)
        ttk.Combobox(row, textvariable=self.dither, state="readonly",
                     values=("阈值", "有序抖动"), width=9).pack(side="left", padx=5)
        button(row, "应用黑白", self.black_white)
        button(row, "恢复全部原图", lambda: self.reset(True))
        button(row, "取消当前处理", self.cancel.set)
        ttk.Button(row, text="完成", command=self.close).pack(side="right", padx=5)
        self.cancel_button = self.buttons[-1]
        self.status = tk.StringVar(master=self.window)
        ttk.Label(self.window, textvariable=self.status, wraplength=980, padding=(12, 0, 12, 10)).pack(fill="x")
        self.refresh([0])
        self.select()

    def selected(self):
        return list(self.listing.curselection())

    def refresh(self, selected):
        self.listing.delete(0, "end")
        for index, path in enumerate(self.files):
            count = len(self.custom.get(str(path), []))
            self.listing.insert("end", "{}. {}{}".format(index + 1, path.name, " · {}步".format(count) if count else ""))
        for index in selected:
            self.listing.selection_set(index)

    def save(self):
        self.host.vars["image-edits"].set(json.dumps([
            {"file": str(p), "operations": self.custom[str(p)]}
            for p in self.files if self.custom.get(str(p))], ensure_ascii=False))

    def select(self, event=None):
        if self.busy or not self.selected():
            return
        path = self.files[self.selected()[0]]
        try:
            self.image = prepared_image({"file": path, "edits": self.custom.get(str(path), [])})
            self.clear_crop()
            self.status.set("{} · {}×{}；已选 {} 张。按住 Ctrl / ⌘ 或 Shift 多选；裁剪只作用于预览中的当前图片。源文件不会改动。".format(
                path.name, *self.image.size, len(self.selected())))
        except (OSError, ValueError) as exc:
            self.image = None
            self.canvas.delete("all")
            self.status.set("无法预览：" + str(exc))

    def draw(self, event=None):
        if self.image is None:
            return
        width, height = max(2, self.canvas.winfo_width()), max(2, self.canvas.winfo_height())
        scale = (min((width - 2) / self.image.width, (height - 2) / self.image.height)
                 if self.zoom.get() == "适应窗口" else float(self.zoom.get().rstrip("%")) / 100)
        # Large previews stay bounded; full-resolution edits/export are unaffected.
        scale = min(scale, 8192 / max(self.image.size), math.sqrt(24_000_000 / (self.image.width * self.image.height)))
        size = (max(1, round(self.image.width * scale)), max(1, round(self.image.height * scale)))
        image = self.image.resize(size, Image.Resampling.LANCZOS)
        self.scale = (size[0] / self.image.width, size[1] / self.image.height)
        self.origin = (max(0, (width - size[0]) // 2), max(0, (height - size[1]) // 2))
        self.photo = ImageTk.PhotoImage(image, master=self.window)
        self.canvas.delete("all")
        self.canvas.create_image(*self.origin, image=self.photo, anchor="nw")
        self.canvas.configure(scrollregion=(0, 0, max(width, size[0]), max(height, size[1])))
        self.draw_crop()

    def point(self, event):
        return tuple(max(0, min(limit, (value - offset) / scale)) for value, offset, scale, limit in zip(
            (self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)), self.origin, self.scale, self.image.size))

    def crop_start(self, event):
        if self.image is not None and not self.busy:
            self.drag = self.point(event)

    def crop_drag(self, event):
        if self.drag is None or self.busy:
            return
        x, y = self.point(event)
        a, b = self.drag
        self.crop_box = [math.floor(min(a, x)), math.floor(min(b, y)),
                         math.ceil(max(a, x)), math.ceil(max(b, y))]
        for var, value in zip(self.crop_vars, self.crop_box):
            var.set(str(value))
        self.draw_crop()

    def crop_end(self, event):
        self.crop_drag(event)
        self.drag = None

    def draw_crop(self):
        self.canvas.delete("crop")
        if self.crop_box:
            points = [self.origin[i % 2] + value * self.scale[i % 2] for i, value in enumerate(self.crop_box)]
            self.canvas.create_rectangle(*points, outline="#ffca45", width=2, dash=(5, 3), tags="crop")

    def clear_crop(self):
        self.crop_box = self.drag = None
        for var, value in zip(self.crop_vars, (0, 0, *(self.image.size if self.image else (0, 0)))):
            var.set(str(value))
        self.draw()

    def fail(self, exc):
        messagebox.showerror("幻灯片图片编辑", str(exc), parent=self.window)

    def rotate(self):
        try:
            self.apply_operation({"kind": "rotate", "angle": float(self.angle.get()), "smooth": self.smooth.get()})
        except ValueError as exc:
            self.fail(exc)

    def adjust(self, kind):
        try:
            self.apply_operation({"kind": kind, "factor": float(self.factors[kind].get())})
        except ValueError as exc:
            self.fail(exc)

    def crop(self):
        try:
            self.apply_operation({"kind": "crop", "box": [int(v.get()) for v in self.crop_vars]}, current=True)
        except ValueError as exc:
            self.fail(exc)

    def auto_level(self):
        if self.image is not None:
            self.level.set(str(automatic_threshold(self.image)))

    def black_white(self):
        try:
            self.apply_operation({"kind": "threshold", "level": int(self.level.get()),
                                  "mode": "ordered" if self.dither.get() == "有序抖动" else "threshold"})
        except ValueError as exc:
            self.fail(exc)

    def deskew(self):
        try:
            maximum = float(self.maximum.get())
            if not math.isfinite(maximum) or not .2 <= maximum <= 90:
                raise ValueError("纠偏范围须为 0.2～90°。")
            self.process(None, maximum=maximum)
        except ValueError as exc:
            self.fail(exc)

    def apply_operation(self, operation, current=False):
        try:
            validate([operation])
            self.process(operation, current=current)
        except ValueError as exc:
            self.fail(exc)

    def process(self, operation, current=False, maximum=None):
        indices = self.selected()
        if self.busy or not indices:
            return
        if current:
            indices = indices[:1]
        selected = self.selected()
        self.busy = True
        self.cancel.clear()
        self.listing.configure(state="disabled")
        for button in self.buttons:
            button.configure(state="disabled")
        self.cancel_button.configure(state="normal")
        results = queue.Queue()
        smooth = self.smooth.get()

        def check():
            if self.cancel.is_set():
                raise InterruptedError("已取消，本次编辑未应用。")

        def work():
            try:
                changes = {}
                for number, index in enumerate(indices):
                    check()
                    path = self.files[index]
                    results.put(("status", "处理 {}/{}：{}".format(number + 1, len(indices), path.name)))
                    before = self.custom.get(str(path), [])
                    image = prepared_image({"file": path, "edits": before}, check)
                    op = operation
                    if maximum is not None:
                        from .engine.pdf_extended import estimate_angle
                        white = Image.new("RGBA", image.size, "white")
                        white.alpha_composite(image)
                        angle = estimate_angle(white.convert("RGB"), maximum, check)
                        op = {"kind": "rotate", "angle": angle, "smooth": smooth}
                    apply(image, [op], check)  # Validate against this picture's current dimensions.
                    changes[str(path)] = before + [op]
                    validate(changes[str(path)])
                check()
                results.put(("done", changes))
            except Exception as exc:
                results.put(("error", str(exc)))

        def update():
            self.pending = None
            while not results.empty():
                kind, value = results.get_nowait()
                if kind == "status":
                    self.status.set(value)
                    continue
                self.busy = False
                self.listing.configure(state="normal")
                for button in self.buttons:
                    button.configure(state="normal")
                if kind == "done" and not self.cancel.is_set():
                    for path, operations in value.items():
                        self.history.setdefault(path, []).append(self.custom.get(path, []))
                        self.future.pop(path, None)
                        self.custom[path] = operations
                    self.save()
                    self.refresh(selected)
                    self.select()
                else:
                    self.status.set(value if kind == "error" else "已取消，本次编辑未应用。")
                return
            self.pending = self.window.after(60, update)

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()
        self.pending = self.window.after(60, update)

    def undo(self, redo=False):
        if self.busy:
            return
        selected = self.selected()
        source, dest = (self.future, self.history) if redo else (self.history, self.future)
        for index in selected:
            key = str(self.files[index])
            if source.get(key):
                dest.setdefault(key, []).append(self.custom.get(key, []))
                self.custom[key] = source[key].pop()
            elif not redo and self.custom.get(key):
                # Saved projects retain the operation sequence, so undo works after reopening.
                self.future.setdefault(key, []).append(self.custom[key])
                self.custom[key] = self.custom[key][:-1]
        self.save()
        self.refresh(selected)
        self.select()

    def redo(self):
        self.undo(True)

    def reset(self, all_images=False):
        if self.busy:
            return
        selected = self.selected()
        for index in range(len(self.files)) if all_images else selected:
            key = str(self.files[index])
            if self.custom.get(key):
                self.history.setdefault(key, []).append(self.custom[key])
                self.future.pop(key, None)
                self.custom[key] = []
        self.save()
        self.refresh(selected)
        self.select()

    def close(self):
        self.cancel.set()
        if self.pending is not None:
            self.window.after_cancel(self.pending)
        self.window.destroy()
