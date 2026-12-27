"""Per-picture slideshow controls and music verification."""
import json
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import colorchooser, filedialog, messagebox, ttk

from PIL import Image, ImageOps, ImageTk

from .engine.common import Job
from .engine.slideshow_effects import EFFECTS, EFFECT_LABELS, overrides, settings, preview_frame
from .engine.slideshow_random import prepare as prepare_random
from .engine.slideshow_uneven import UnevenTransition
from .engine.slideshow_pixelate import PixelateTransition
from .engine.slideshow_layout import (DEFAULTS as LAYOUT_DEFAULTS, BACKGROUND_MODES, BACKGROUND_LABELS,
                                      settings as layout_settings, compose, open_image)
from .engine.slideshow_edits import edits, apply as apply_edits, prepared_image
from .engine.slideshow_compression import (DEFAULTS as COMPRESSION_DEFAULTS,
                                           settings as compression_settings, resize)
from .engine.slideshow_timing import (DEFAULTS as TIMING_DEFAULTS, MODES as TIMING_MODES,
                                      LABELS as TIMING_LABELS, settings as timing_settings, TransitionClock)


class CompressionEditor:
    def __init__(self, host):
        self.host = host
        self.window = tk.Toplevel(host.win)
        self.window.title("幻灯片图片压缩与尺寸")
        self.window.geometry(host.app._geo(660, 650))
        self.window.minsize(560, 580)
        self.vars = {key: tk.StringVar(master=self.window, value=host.vars[key].get())
                     for key in COMPRESSION_DEFAULTS}
        self.pending, self.cache = None, None
        body = ttk.Frame(self.window, padding=16)
        body.pack(fill="both", expand=True)
        ttk.Checkbutton(body, text="压缩导出图片", variable=self.vars["image-compress"],
                        onvalue="1", offvalue="0").pack(anchor="w", pady=5)
        self.radios = []
        for preset, label in (("screen", "屏幕 · 1024×768"), ("dvd", "DVD 720P · 1280×720"),
                              ("custom", "自定义最大宽高")):
            radio = ttk.Radiobutton(body, text=label, variable=self.vars["image-preset"], value=preset)
            radio.pack(anchor="w", padx=18, pady=4)
            self.radios.append(radio)
        row = ttk.Frame(body)
        row.pack(anchor="w", padx=40, pady=5)
        self.entries = []
        for key, label in (("image-max-width", "宽"), ("image-max-height", "高")):
            ttk.Label(row, text=label).pack(side="left", padx=4)
            entry = ttk.Entry(row, textvariable=self.vars[key], width=8)
            entry.pack(side="left", padx=4)
            self.entries.append(entry)
        ttk.Label(body, text="按裁剪、旋转后的尺寸等比缩小，较小图片保持原尺寸。保留透明通道，"
                  "原文件不会改动。此设置用于四种导出；MP4 画布仍由视频宽高决定。",
                  wraplength=570).pack(fill="x", pady=10)
        self.preview = ttk.Label(body, anchor="center")
        self.preview.pack(fill="both", expand=True)
        self.status = tk.StringVar(master=self.window)
        ttk.Label(body, textvariable=self.status, wraplength=570).pack(fill="x", pady=10)
        actions = ttk.Frame(body)
        actions.pack(fill="x")
        ttk.Button(actions, text="应用", command=self.apply).pack(side="right", padx=5)
        ttk.Button(actions, text="取消", command=self.close).pack(side="right", padx=5)
        for var in self.vars.values():
            var.trace_add("write", self.queue_preview)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.queue_preview()

    def values(self):
        return {key: var.get() for key, var in self.vars.items()}

    def queue_preview(self, *_):
        enabled = self.vars["image-compress"].get() == "1"
        for radio in self.radios:
            radio.configure(state="normal" if enabled else "disabled")
        for entry in self.entries:
            entry.configure(state="normal" if enabled and self.vars["image-preset"].get() == "custom" else "disabled")
        if self.pending:
            self.window.after_cancel(self.pending)
        self.pending = self.window.after(180, self.render)

    def render(self):
        if self.pending:
            self.window.after_cancel(self.pending)
        self.pending = None
        try:
            bounds = compression_settings(Job("slideshow", self.values(), self.host.outdir()))
            files = self.host.vars["files"].get().split("|")
            if not files[0]:
                self.preview.configure(image="", text="添加幻灯片图片后可预览")
                self.status.set("压缩尺寸会应用到全部图片。")
                return
            path = Path(files[0]).resolve()
            raw = self.host.vars["image-edits"].get()
            key = (str(path), path.stat().st_mtime_ns, raw)
            if self.cache is None or self.cache[0] != key:
                image = prepared_image({"file": path, "edits": edits(raw).get(str(path), [])})
                self.cache = key, image
            original = self.cache[1]
            image = resize(original, bounds).copy()
            self.status.set("首张图片（编辑后）：{}×{} → {}×{} 像素".format(*original.size, *image.size))
            image.thumbnail((540, 250), Image.Resampling.LANCZOS)
            self.photo = ImageTk.PhotoImage(image, master=self.window)
            self.preview.configure(image=self.photo, text="")
        except (OSError, ValueError, OverflowError) as exc:
            self.preview.configure(image="", text="预览失败")
            self.status.set(str(exc))

    def apply(self):
        try:
            values = self.values()
            compression_settings(Job("slideshow", values, self.host.outdir()))
            for key, value in values.items():
                self.host.vars[key].set(value)
            self.close()
        except (OSError, ValueError) as exc:
            messagebox.showerror("图片压缩", str(exc), parent=self.window)

    def close(self):
        if self.pending:
            self.window.after_cancel(self.pending)
        self.window.destroy()


class LayoutEditor:
    def __init__(self, host):
        self.host = host
        self.window = tk.Toplevel(host.win)
        self.window.title("幻灯片背景、边框与图片位置")
        self.window.geometry(host.app._geo(900, 620))
        self.window.minsize(720, 520)
        self.vars = {key: tk.StringVar(master=self.window, value=host.vars[key].get()) for key in LAYOUT_DEFAULTS}
        self.mode = tk.StringVar(master=self.window, value=BACKGROUND_LABELS[
            BACKGROUND_MODES.index(self.vars["background-mode"].get())])
        self.pending = None
        self.cache = {}
        body = ttk.Frame(self.window, padding=12)
        body.pack(fill="both", expand=True)
        controls = ttk.Frame(body)
        controls.pack(side="left", fill="y")
        for key, label in (("background-color", "背景颜色"), ("border-color", "图片边框颜色")):
            row = ttk.Frame(controls)
            row.pack(fill="x", pady=5)
            ttk.Label(row, text=label, width=14).pack(side="left")
            ttk.Entry(row, textvariable=self.vars[key], width=10).pack(side="left")
            ttk.Button(row, text="选择", command=lambda k=key: self.choose_color(k)).pack(side="left", padx=5)
        ttk.Label(controls, text="边框宽度（输出像素，0 表示无边框）").pack(anchor="w", pady=(10, 2))
        ttk.Spinbox(controls, from_=0, to=1000, textvariable=self.vars["border-width"], width=10).pack(anchor="w")
        ttk.Label(controls, text="背景图片（可空）").pack(anchor="w", pady=(14, 2))
        ttk.Entry(controls, textvariable=self.vars["background-image"]).pack(fill="x")
        row = ttk.Frame(controls)
        row.pack(fill="x", pady=5)
        ttk.Button(row, text="选择图片", command=self.choose_background).pack(side="left")
        ttk.Button(row, text="移除背景图片", command=lambda: self.vars["background-image"].set("")).pack(side="left", padx=5)
        ttk.Label(controls, text="背景图片模式").pack(anchor="w", pady=(8, 2))
        modes = ttk.Combobox(controls, textvariable=self.mode, values=BACKGROUND_LABELS, state="readonly")
        modes.pack(fill="x")
        modes.bind("<<ComboboxSelected>>", lambda _: self.vars["background-mode"].set(
            BACKGROUND_MODES[BACKGROUND_LABELS.index(self.mode.get())]))
        for key, label in (("image-center", "图片居中（关闭后从左上角显示）"),
                           ("image-scale", "拉伸 / 收缩到窗口"),
                           ("image-aspect", "缩放时保留纵横比")):
            ttk.Checkbutton(controls, text=label, variable=self.vars[key],
                            onvalue="1", offvalue="0").pack(anchor="w", pady=(10, 0))
        right = ttk.Frame(body, padding=(14, 0))
        right.pack(side="left", fill="both", expand=True)
        self.preview = ttk.Label(right, anchor="center")
        self.preview.pack(fill="both", expand=True)
        self.status = tk.StringVar(master=self.window)
        ttk.Label(right, textvariable=self.status, wraplength=400).pack(fill="x", pady=8)
        ttk.Label(right, text="预览使用首张图片与当前视频尺寸。HTML、EXE、SCR 随播放窗口重新布局。",
                  wraplength=400).pack(fill="x", pady=6)
        actions = ttk.Frame(self.window, padding=12)
        actions.pack(fill="x")
        ttk.Button(actions, text="应用", command=self.apply).pack(side="right", padx=5)
        ttk.Button(actions, text="取消", command=self.close).pack(side="right", padx=5)
        for var in self.vars.values():
            var.trace_add("write", self.queue_preview)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.queue_preview()

    def choose_color(self, key):
        value = colorchooser.askcolor(self.vars[key].get(), parent=self.window)[1]
        if value:
            self.vars[key].set(value)

    def choose_background(self):
        path = filedialog.askopenfilename(parent=self.window,
                                         filetypes=[("图片", "*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff"), ("所有文件", "*")])
        if path:
            self.vars["background-image"].set(path)

    def values(self):
        return {key: var.get() for key, var in self.vars.items()}

    def queue_preview(self, *_):
        if self.pending:
            self.window.after_cancel(self.pending)
        self.pending = self.window.after(180, self.render)

    def image(self, path):
        key = (path, Path(path).stat().st_mtime_ns)
        if key not in self.cache:
            if len(self.cache) > 3:
                self.cache.clear()
            self.cache[key] = open_image(path)
        return self.cache[key]

    def render(self):
        if self.pending:
            self.window.after_cancel(self.pending)
        self.pending = None
        try:
            layout = layout_settings(Job("slideshow", self.values(), self.host.outdir()))
            files = self.host.vars["files"].get().split("|")
            if not files[0]:
                self.preview.configure(image="", text="添加幻灯片图片后可预览")
                return
            size = tuple(int(float(self.host.vars[key].get())) for key in ("width", "height"))
            if not 2 <= size[0] <= 7680 or not 2 <= size[1] <= 4320:
                raise ValueError("预览尺寸须在 2×2～7680×4320 范围内。")
            background = self.image(layout["background-image"]) if layout["background-image"] else None
            operations = edits(self.host.vars["image-edits"].get()).get(str(Path(files[0]).resolve()), [])
            bounds = compression_settings(Job("slideshow", self.host.values(), self.host.outdir()))
            prepared = resize(apply_edits(self.image(files[0]), operations), bounds)
            image = compose(prepared, size, layout, background)
            image.thumbnail((480, 390), Image.Resampling.LANCZOS)
            self.photo = ImageTk.PhotoImage(image, master=self.window)
            self.preview.configure(image=self.photo, text="")
            self.status.set("画布：{}×{}；图片：{}×{} 像素。原图片不会被修改。".format(*size, *prepared.size))
        except (OSError, ValueError, OverflowError) as exc:
            self.status.set(str(exc))

    def apply(self):
        try:
            values = self.values()
            layout = layout_settings(Job("slideshow", values, self.host.outdir()))
            if layout["background-image"]:
                self.image(layout["background-image"])
            for key, value in values.items():
                self.host.vars[key].set(value)
            self.close()
        except (OSError, ValueError) as exc:
            messagebox.showerror("幻灯片布局", str(exc), parent=self.window)

    def close(self):
        if self.pending:
            self.window.after_cancel(self.pending)
        self.window.destroy()


class SlideEditor:
    def __init__(self, host):
        self.host = host
        self.files = [Path(item).resolve() for item in host.vars["files"].get().split("|") if item]
        if not self.files:
            raise ValueError("请先添加幻灯片图片。")
        self.custom = overrides(host.vars["slide-settings"].get())
        self.preview_after, self.loading = None, False
        self.preview_clock = None
        self.frames, self.frame_key = None, None
        self.random_state = None
        self.window = tk.Toplevel(host.win)
        self.window.title("逐张时长与转场")
        self.window.geometry(host.app._geo(900, 850))
        self.window.minsize(720, 720)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Destroy>", lambda event: self.release_preview() if event.widget == self.window else None)
        body = ttk.Frame(self.window, padding=12)
        body.pack(fill="both", expand=True)
        self.listing = tk.Listbox(body, selectmode="extended", exportselection=False, width=46)
        self.listing.pack(side="left", fill="both", expand=True)
        side = ttk.Frame(body, padding=(12, 0))
        side.pack(side="left", fill="both", expand=True)
        self.preview = ttk.Label(side, anchor="center")
        self.preview.pack(fill="both", expand=True)
        self.progress = tk.DoubleVar(master=self.window, value=100)
        ttk.Scale(side, from_=0, to=100, variable=self.progress, command=self.scrub).pack(fill="x", pady=5)
        preview_actions = ttk.Frame(side)
        preview_actions.pack(fill="x")
        ttk.Button(preview_actions, text="重播转场", command=self.play_preview).pack(side="left")
        ttk.Button(preview_actions, text="暂停预览", command=self.stop_preview).pack(side="left", padx=5)
        ttk.Button(preview_actions, text="继续预览", command=self.resume_preview).pack(side="left")
        self.status = tk.StringVar(master=self.window)
        ttk.Label(side, textvariable=self.status, wraplength=330).pack(fill="x", pady=5)
        self.vars = {}
        for key, label in (("interval", "该张时长 / 转场后停留（秒）"), ("transition", "进入该张时的效果"),
                           ("transition-duration", "转场时长（秒，仅按时长模式）"),
                           ("transition-timing", "转场计时"),
                           ("transition-step", "百分比步长（1～25）"),
                           ("transition-delay", "步进间隔（5～5000 毫秒）"),
                           ("transition-exact", "精确计时（按实际回调间隔调整步长）")):
            ttk.Label(side, text=label).pack(anchor="w", pady=(8, 2))
            value = tk.StringVar(master=self.window)
            self.vars[key] = value
            if key == "transition":
                ttk.Combobox(side, textvariable=value, values=EFFECT_LABELS, state="readonly").pack(fill="x")
            elif key == "transition-timing":
                ttk.Combobox(side, textvariable=value, values=TIMING_LABELS, state="readonly").pack(fill="x")
            elif key == "transition-exact":
                ttk.Checkbutton(side, variable=value, onvalue="1", offvalue="0").pack(anchor="w")
            else:
                ttk.Entry(side, textvariable=value).pack(fill="x")
        ttk.Label(side, text="开始播放时直接显示首张；循环回到首张时应用它的转场。"
                  "步进模式在转场完成后才开始停留，时长模式则包含转场。",
                  wraplength=280).pack(anchor="w", pady=8)
        actions = ttk.Frame(self.window, padding=12)
        actions.pack(fill="x")
        for label, callback in (("应用到选中图片", self.apply), ("全部应用", lambda: self.apply(True)),
                                ("选中图片恢复全局设置", self.reset), ("完成", self.close)):
            ttk.Button(actions, text=label, command=callback).pack(side="left", padx=3)
        self.listing.bind("<<ListboxSelect>>", self.select)
        for var in self.vars.values():
            var.trace_add("write", self.queue_preview)
        self.refresh([0])
        self.select()

    def stop_preview(self):
        if self.preview_after:
            self.window.after_cancel(self.preview_after)
        self.preview_after = None
        if self.preview_clock:
            self.preview_clock.pause()

    def release_random(self):
        if self.random_state is not None:
            self.random_state.close()
            self.random_state = None

    def release_preview(self):
        self.stop_preview()
        self.release_random()
        for frame in self.frames or ():
            frame.close()
        rendered = getattr(self, "rendered", None)
        if rendered is not None:
            rendered.close()
        self.frames, self.frame_key = None, None
        self.rendered, self.photo, self.preview_clock = None, None, None

    def close(self):
        self.release_preview()
        self.window.destroy()

    def queue_preview(self, *_):
        if self.loading:
            return
        self.stop_preview()
        self.preview_after = self.window.after(180, self.play_preview)

    def preview_values(self):
        values = {key: var.get() for key, var in self.vars.items()}
        values["transition"] = EFFECTS[EFFECT_LABELS.index(values["transition"])]
        values["transition-timing"] = TIMING_MODES[TIMING_LABELS.index(values["transition-timing"])]
        return values

    def preview_settings(self):
        return settings(Job("slideshow", self.preview_values(), self.host.outdir()))

    def load_frames(self):
        selected = self.listing.curselection()
        if not selected:
            raise ValueError("请先选中一张图片。")
        index = selected[0]
        paths = [self.files[(index - 1) % len(self.files)], self.files[index]]
        values = self.host.values()
        job = Job("slideshow", values, self.host.outdir())
        layout, bounds = layout_settings(job), compression_settings(job)
        raw = values.get("image-edits", "")
        size = tuple(int(float(values[key])) for key in ("width", "height"))
        if not 2 <= size[0] <= 7680 or not 2 <= size[1] <= 4320:
            raise ValueError("预览尺寸须在 2×2～7680×4320 范围内。")
        references = paths + ([Path(layout["background-image"])] if layout["background-image"] else [])
        key = ([(str(path), path.stat().st_mtime_ns) for path in references], raw, layout, bounds, size)
        if key != self.frame_key:
            self.release_random()
            background = open_image(layout["background-image"]) if layout["background-image"] else None
            operations = edits(raw)
            frames = []
            for path in paths:
                image = prepared_image({"file": path, "edits": operations.get(str(path), []), "compression": bounds})
                image = compose(image, size, layout, background)
                image.thumbnail((340, 240), Image.Resampling.LANCZOS)
                frames.append(image)
            for old in self.frames or ():
                old.close()
            self.frames, self.frame_key = frames, key
        return index

    def show_frame(self, progress, effect):
        if self.random_state is not None and self.random_state.effect != effect:
            self.release_random()
        if self.random_state is None and 0 < progress < 1:
            self.random_state = prepare_random(effect, self.frames[1], before=self.frames[0])
        if isinstance(self.random_state, (UnevenTransition, PixelateTransition)):
            timing = (self.preview_clock.timing if self.preview_clock else
                      timing_settings(Job("slideshow", self.preview_values(), self.host.outdir())))
            if timing["mode"] == "duration":
                self.random_state.update_duration(progress)
        previous = getattr(self, "rendered", None)
        self.rendered = preview_frame(*self.frames, effect, progress, self.random_state)
        self.photo = ImageTk.PhotoImage(self.rendered, master=self.window)
        self.preview.configure(image=self.photo, text="")
        self.progress.set(progress * 100)
        if previous is not None:
            previous.close()
        if progress >= 1:
            self.release_random()

    def scrub(self, value):
        self.stop_preview()
        self.preview_clock = None
        try:
            self.load_frames()
            _, effect, _ = self.preview_settings()
            self.show_frame(float(value) / 100, effect)
            self.status.set("转场进度：{:.0f}%".format(float(value)))
        except (OSError, ValueError, OverflowError) as exc:
            self.status.set(str(exc))

    def play_preview(self):
        self.stop_preview()
        self.release_random()
        self.preview_clock = None
        try:
            index = self.load_frames()
            _, effect, duration = self.preview_settings()
            self.status.set("{} → {} · {}".format((index - 1) % len(self.files) + 1, index + 1,
                                                  EFFECT_LABELS[EFFECTS.index(effect)]))
            timing = timing_settings(Job("slideshow", self.preview_values(), self.host.outdir()))
            self.preview_clock = TransitionClock(timing, duration)
            self.preview_effect = effect
            self.show_frame(self.preview_clock.progress, effect)
            if self.preview_clock.progress < 1:
                self.preview_after = self.window.after(self.preview_clock.delay, self.tick_preview)
        except (OSError, ValueError, OverflowError) as exc:
            self.status.set("预览失败：" + str(exc))

    def tick_preview(self):
        self.preview_after = None
        progress = self.preview_clock.tick()
        self.show_frame(progress, self.preview_effect)
        if progress < 1:
            self.preview_after = self.window.after(self.preview_clock.delay, self.tick_preview)

    def resume_preview(self):
        if self.preview_clock and self.preview_after is None and self.preview_clock.progress < 1:
            self.preview_clock.resume()
            self.preview_after = self.window.after(self.preview_clock.delay, self.tick_preview)

    def refresh(self, selected):
        self.listing.delete(0, "end")
        defaults = self.host.values()
        for i, path in enumerate(self.files):
            item = dict(defaults, **self.custom.get(str(path), {}))
            effect = item.get("transition", "fade")
            label = EFFECT_LABELS[EFFECTS.index(effect)] if effect in EFFECTS else effect
            self.listing.insert("end", "{}. {} · {}秒 · {}{}".format(
                i + 1, path.name, item.get("interval", "4"), label,
                " *" if str(path) in self.custom else ""))
        for index in selected:
            self.listing.selection_set(index)

    def select(self, event=None):
        selected = self.listing.curselection()
        if not selected:
            return
        path = self.files[selected[0]]
        values = dict(self.host.values(), **self.custom.get(str(path), {}))
        self.loading = True
        try:
            for key, var in self.vars.items():
                value = values.get(key, TIMING_DEFAULTS.get(key, ""))
                if key == "transition" and value in EFFECTS:
                    value = EFFECT_LABELS[EFFECTS.index(value)]
                if key == "transition-timing" and value in TIMING_MODES:
                    value = TIMING_LABELS[TIMING_MODES.index(value)]
                var.set(value)
        finally:
            self.loading = False
        self.play_preview()

    def save(self):
        self.host.vars["slide-settings"].set(json.dumps([
            dict(file=str(path), **self.custom[str(path)]) for path in dict.fromkeys(self.files)
            if str(path) in self.custom
        ], ensure_ascii=False))

    def apply(self, all_slides=False):
        indices = list(range(len(self.files))) if all_slides else list(self.listing.curselection())
        if not indices:
            return
        try:
            values = self.preview_values()
            settings(Job("slideshow", values, self.host.outdir()))
            for index in indices:
                key = str(self.files[index])
                origin = self.custom.get(key, {}).get("psk-origin")
                self.custom[key] = values.copy()
                if origin:
                    self.custom[key]["psk-origin"] = origin
            self.save()
            self.refresh(indices)
        except ValueError as exc:
            messagebox.showerror("逐张设置", str(exc), parent=self.window)

    def reset(self):
        indices = list(self.listing.curselection())
        for index in indices:
            self.custom.pop(str(self.files[index]), None)
        self.save()
        self.refresh(indices)
        self.select()


def validate_music(host):
    from .engine.slideshow_audio import validate
    from .engine import common
    window = tk.Toplevel(host.win)
    window.title("验证音乐队列")
    status = tk.StringVar(master=window, value="正在验证…")
    ttk.Label(window, textvariable=status, padding=18, wraplength=500).pack()
    cancel = threading.Event()
    ttk.Button(window, text="关闭", command=lambda: (cancel.set(), window.destroy())).pack(pady=8)
    window.protocol("WM_DELETE_WINDOW", lambda: (cancel.set(), window.destroy()))
    results = queue.Queue()
    values, outdir = host.values(), host.outdir()

    def work():
        job = Job("slideshow", values, outdir, cancel=cancel,
                  progress=lambda _, text: results.put((False, text)))
        common._current.job = job
        try:
            results.put((True, validate(job)))
        except (OSError, RuntimeError, ValueError) as exc:
            results.put((True, str(exc)))
        finally:
            common._current.job = None

    def update():
        if not window.winfo_exists():
            cancel.set()
            return
        done = False
        while not results.empty():
            done, text = results.get_nowait()
            status.set(text)
        if not done:
            window.after(80, update)

    threading.Thread(target=work, daemon=True).start()
    window.after(80, update)
