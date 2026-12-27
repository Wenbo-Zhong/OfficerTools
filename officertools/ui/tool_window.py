"""Shared tool form, queue and window composition."""
from __future__ import annotations

import json
import sys
import queue
import threading
import tkinter as tk
import tkinter.filedialog as filedialog
import tkinter.scrolledtext as scrolledtext
from pathlib import Path
from tkinter import messagebox, ttk
from officertools.catalog import Tool
from officertools.engine.common import open_folder
from officertools.engine.dispatch import UI_ONLY
from officertools.icons import category_colors, tool_icon
from officertools.platform_support import platform_profile
from typing import TYPE_CHECKING
from officertools.state import state_dir
from . import theme
from .tasks import TaskActions
from .pdf_actions import PdfActions
from .slideshow_actions import SlideshowActions
from .widgets import ScrollArea, pill
from .viewers import ViewerTool, PdfViewerTool
from .editors import ColorTool, AnnotateTool, MagnifierTool

if TYPE_CHECKING:
    from .app import App


class ToolWindow(TaskActions, PdfActions, SlideshowActions):
    def __init__(self, app: App, tool: Tool):
        self.app = app
        self.tool = tool
        app.tool_windows.add(self)
        self.win = tk.Toplevel(app.root)
        self.win.title(tool.name)
        self.win.configure(bg=theme.PAGE)
        self.win.geometry(app._geo(780, 680))
        self.win.minsize(app.px(640), app.px(500))
        self.vars = {}
        self.events = queue.Queue()
        self.worker = None
        self._poll_id = None
        self.cancel_event = threading.Event()
        self.active_job = None
        self.pointer_highlight = None
        self.record_hotkeys = None
        self.win.bind("<Destroy>", self.cancel_window_job, add="+")
        self.win.protocol("WM_DELETE_WINDOW", lambda: self.close_window(self.win.destroy))
        self.output_folder = None
        self._wrapping_labels = []
        pad = app.px(22)
        host = tk.Frame(self.win, bg=theme.PAGE)
        host.pack(fill="both", expand=True)
        self.area = ScrollArea(host, theme.PAGE)
        frm = tk.Frame(self.area.inner, bg=theme.PAGE)
        frm.pack(fill="both", expand=True, padx=pad, pady=pad)
        header = tk.Frame(frm, bg=theme.PAGE)
        header.pack(fill="x", pady=(0, app.px(12)))
        tk.Label(header, image=tool_icon(app, tool, 64), bg=theme.PAGE).pack(side="left", padx=(0, app.px(14)))
        titles = tk.Frame(header, bg=theme.PAGE)
        titles.pack(side="left", fill="x", expand=True)
        tk.Label(titles, text=tool.category, font=app.font_small, bg=theme.PAGE, fg=category_colors(app.theme == "dark")[tool.category][0]).pack(anchor="w")
        tk.Label(titles, text=tool.name, font=app.font_title, bg=theme.PAGE, fg=theme.INK).pack(anchor="w", pady=(2, 0))
        summary = tk.Label(frm, text=tool.summary, font=app.font, bg=theme.PAGE, fg=theme.MUTED,
                           wraplength=app.px(700), justify="left", anchor="w")
        summary.pack(anchor="w", fill="x", pady=(4, app.px(14)))
        self._wrapping_labels.append(summary)
        if tool.id in UI_ONLY or tool.id == "calc":
            self._special(frm)
        else:
            if tool.id == "pdf-page-master":
                pill(frm, "打开 PDF 页面工作台", self.open_pdf_workspace, app, primary=True).pack(anchor="w")
            self._form(frm)
            if tool.id == "pdf-links":
                pill(frm, "在页面上框选链接区域", self.open_link_editor, app, primary=True).pack(anchor="w", pady=6)
            if tool.id in ("img-crop", "img-watermark"):
                pill(frm, "打开画布预览", self.open_image_layout, app, primary=True).pack(anchor="w", pady=6)
            if tool.id == "textdiff":
                pill(frm, "并排比较", self.open_text_comparison, app).pack(anchor="w", pady=6)
            if tool.id == "dup-photos":
                pill(frm, "并排查看相似图片", self.open_photo_review, app).pack(anchor="w", pady=6)
            if tool.id in ("dup-files", "dup-audio"):
                pill(frm, "查看与清理重复项", self.open_duplicate_review, app, primary=True).pack(anchor="w", pady=6)
            if tool.id in ("screen-record", "autocopy"):
                bar = ttk.Frame(frm)
                bar.pack(fill="x", pady=6)
                self.pause_button = ttk.Button(bar, text="暂停", command=self.toggle_pause, state="disabled")
                self.pause_button.pack(side="left", padx=4)
                if tool.id == "screen-record" and sys.platform == "win32":
                    ttk.Label(bar, text="Ctrl+Shift+F9 暂停/继续 · Ctrl+Shift+F10 停止").pack(side="left", padx=5)
            if tool.id == "pdf-deskew":
                presets = ttk.Frame(frm)
                presets.pack(fill="x", pady=6)
                pill(presets, "导入扫描预设", self.scan_preset, app).pack(side="left", padx=4)
                pill(presets, "保存扫描预设", lambda: self.scan_preset(save=True), app).pack(side="left", padx=4)
                pill(presets, "预览处理前后", self.open_scan_preview, app, primary=True).pack(side="left", padx=4)
            if tool.id == "slideshow":
                self.vars["slide-settings"] = tk.StringVar(master=self.win, value="[]")
                self.vars["image-edits"] = tk.StringVar(master=self.win, value="[]")
                from officertools.engine.slideshow_layout import DEFAULTS
                from officertools.engine.slideshow_compression import DEFAULTS as COMPRESSION_DEFAULTS
                for key, value in dict(DEFAULTS, **COMPRESSION_DEFAULTS).items():
                    self.vars[key] = tk.StringVar(master=self.win, value=value)
                project = ttk.Frame(frm)
                project.pack(fill="x", pady=6)
                pill(project, "打开幻灯片工程", self.slideshow_project, app).pack(side="left", padx=4)
                pill(project, "保存幻灯片工程", lambda: self.slideshow_project(save=True), app).pack(side="left", padx=4)
                pill(project, "导出原版 PSK", self.slideshow_export_psk, app).pack(side="left", padx=4)
                pill(project, "图片编辑、裁剪与纠偏", self.slideshow_images, app).pack(side="left", padx=4)
                controls = ttk.Frame(frm)
                controls.pack(fill="x", pady=6)
                pill(controls, "逐张时长与转场 / 全部应用", self.slideshow_settings, app).pack(side="left", padx=4)
                from officertools.slideshow_ui import validate_music
                pill(controls, "验证音乐队列", lambda: validate_music(self), app).pack(side="left", padx=4)
                pill(controls, "背景、边框与图片位置", self.slideshow_layout, app).pack(side="left", padx=4)
                pill(frm, "图片压缩与尺寸", self.slideshow_compression, app).pack(anchor="w", pady=6)
            if tool.id == "pdf-watermark":
                self.watermark_layers = []
                self.layer_label = tk.StringVar(master=self.win)
                self.update_layer_label()
                layers = ttk.Frame(frm)
                layers.pack(fill="x", pady=6)
                ttk.Label(layers, textvariable=self.layer_label).pack(side="left", padx=4)
                for label, callback in (
                    ("加入当前图层", self.add_watermark_layer),
                    ("管理方案", self.manage_watermark_layers),
                ):
                    pill(layers, label, callback, app).pack(side="left", padx=4)
        frm.bind("<Configure>", self._fit_wrapping_labels, add="+")
        self.log = scrolledtext.ScrolledText(
            frm, height=10, font=app.font, wrap="word",
            bg=theme.CARD, fg=theme.INK, insertbackground=theme.INK, relief="flat",
            highlightbackground=theme.LINE, highlightthickness=1, bd=0, padx=10, pady=8,
        )
        self.log.pack(fill="x", pady=(pad, 0))
        self.log.vbar.configure(bg=theme.SCROLL, activebackground=theme.SCROLL_HOVER, troughcolor=theme.CARD, relief="flat", bd=0)

    def open_photo_review(self):
        from officertools.photo_review import PhotoReview
        PhotoReview(self.win, self.values(), self.outdir())

    def open_duplicate_review(self):
        from officertools.duplicate_review import DuplicateReview
        DuplicateReview(self.win, self.tool.id, self.values(), self.outdir())

    def open_image_layout(self):
        from officertools.image_layout import ImageLayout
        try:
            ImageLayout(self.win, self.tool.id, self.vars)
        except (OSError, ValueError) as exc:
            messagebox.showerror("图片预览", str(exc), parent=self.win)

    def open_text_comparison(self):
        from officertools.text_comparison import show_comparison
        show_comparison(self.win, self.values())

    def _fit_wrapping_labels(self, event):
        width = max(self.app.px(140), min(self.app.px(700), event.width - self.app.px(8)))
        for label in self._wrapping_labels:
            label.configure(wraplength=width)

    def _form(self, frm):
        app = self.app
        for field in self.tool.fields:
            tk.Label(frm, text=field.label, font=app.font_small, bg=theme.PAGE, fg=theme.MUTED).pack(anchor="w", pady=(app.px(8), 2))
            if field.kind in ("text", "number"):
                var = tk.StringVar(master=self.win, value=field.default)
                if field.key in ("audio-device", "system-audio-device"):
                    role = "system" if field.key == "system-audio-device" else "microphone"
                    if role == "system" and sys.platform == "darwin":
                        var.set("系统声音（ScreenCaptureKit）")
                    devices = ttk.Combobox(frm, textvariable=var, font=app.font,
                                           state="readonly" if role == "system" and sys.platform == "darwin" else "normal")
                    devices.pack(fill="x")
                    audio_controls = ttk.Frame(frm)
                    audio_controls.pack(fill="x", pady=4)
                    pill(audio_controls, "检测音频设备",
                         lambda d=devices, r=role: self.detect_audio_devices(d, r), app).pack(side="left", padx=4)
                    pill(audio_controls, "测试音量",
                         lambda d=devices, r=role: self.test_audio_level(d.get(), r), app).pack(side="left", padx=4)
                else:
                    tk.Entry(frm, textvariable=var, show="•" if "password" in field.key else "", font=app.font, bg=theme.CARD, fg=theme.INK, relief="flat", highlightbackground=theme.LINE, highlightthickness=1, insertbackground=theme.INK).pack(fill="x", ipady=app.px(3))
                self.vars[field.key] = var
                if self.tool.id == "pdf-remove-watermark" and field.key == "sample-password":
                    pill(frm, "查看并勾选 PDF 中的图片", self.choose_watermark_samples, app,
                         primary=True).pack(anchor="w", pady=6)
                if self.tool.id == "pdf-remove-watermark" and field.key == "repair-rect":
                    pill(frm, "在扫描底图上框选修补区", self.choose_scan_repair, app).pack(anchor="w", pady=6)
                if field.key == "display" and sys.platform == "darwin":
                    pill(frm, "检测显示器", self.detect_displays, app).pack(anchor="w", pady=4)
                if field.key == "bbox":
                    actions = tk.Frame(frm, bg=theme.CARD)
                    actions.pack(anchor="w", pady=4)
                    pill(actions, "在屏幕上选择区域", lambda v=var: self.select_region(v), app).pack(side="left")
                    if sys.platform == "win32" and self.tool.id in ("screen-record", "gif-record"):
                        var.trace_add("write", lambda *_: setattr(self, "selected_layout", None))
                        for label, primary in (("主屏幕", True), ("全部屏幕", False)):
                            pill(actions, label, lambda v=var, p=primary: self.set_display_region(v, p),
                                 app).pack(side="left", padx=(6, 0))
            elif field.kind == "choice":
                var = tk.StringVar(master=self.win, value=field.default or (field.options[0] if field.options else ""))
                if self.tool.id == "slideshow" and field.key == "transition-timing":
                    from officertools.engine.slideshow_timing import MODES, LABELS
                    display = self.slideshow_timing_label = tk.StringVar(master=self.win, value=LABELS[MODES.index(var.get())])
                    choice = ttk.Combobox(frm, textvariable=display, values=LABELS, state="readonly", font=app.font)
                    choice.bind("<<ComboboxSelected>>", lambda _, v=var, d=display: v.set(MODES[LABELS.index(d.get())]))
                    var.trace_add("write", lambda *_, v=var, d=display: d.set(
                        LABELS[MODES.index(v.get())] if v.get() in MODES else v.get()))
                else:
                    choice = ttk.Combobox(frm, textvariable=var, values=field.options, state="readonly", font=app.font)
                choice.pack(fill="x", ipady=2)
                self.vars[field.key] = var
            elif field.kind == "check":
                var = tk.StringVar(master=self.win, value=field.default or "0")
                check = ttk.Checkbutton(frm, variable=var, onvalue="1", offvalue="0")
                check.pack(anchor="w")
                if field.key in ("extended-edit", "ppt-tables"):
                    key, required = (("word-mode", "positioned") if self.tool.id == "pdf-to-word"
                                     else ("ppt-mode", "editable"))
                    mode = self.vars[key]

                    def sync_editing(*_, control=check, choice=mode, value=required):
                        control.state(["!disabled" if choice.get() == value else "disabled"])

                    mode.trace_add("write", sync_editing)
                    sync_editing()
                self.vars[field.key] = var
            elif field.kind == "multiline":
                text = tk.Text(frm, height=5, font=app.font, wrap="word", bg=theme.CARD, fg=theme.INK, relief="flat", highlightbackground=theme.LINE, highlightthickness=1, insertbackground=theme.INK, padx=8, pady=6)
                text.insert("1.0", field.default)
                text.pack(fill="x")
                self.vars[field.key] = text
            elif field.kind in ("file", "files", "dir"):
                row = tk.Frame(frm, bg=theme.PAGE)
                row.pack(fill="x")
                var = tk.StringVar(master=self.win)
                tk.Entry(row, textvariable=var, font=app.font, bg=theme.CARD, fg=theme.INK, relief="flat", highlightbackground=theme.LINE, highlightthickness=1, insertbackground=theme.INK).pack(side="left", fill="x", expand=True, ipady=app.px(3))
                pill(row, "浏览", lambda f=field, v=var: self.browse(f, v), app).pack(side="left", padx=(8, 0))
                if field.kind == "files":
                    pill(row, "+文件夹", lambda v=var: self.add_folder(v), app).pack(side="left", padx=4)
                    pill(row, "+清单", lambda v=var: self.import_file_list(v), app).pack(side="left", padx=4)
                    pill(row, "排序/移除", lambda v=var:self.manage_queue(v), app).pack(side="left")
                self.vars[field.key] = var
            if field.help:
                help_label = tk.Label(frm, text=field.help, font=app.font_small, bg=theme.PAGE, fg=theme.MUTED,
                                      wraplength=app.px(700), justify="left", anchor="w")
                help_label.pack(anchor="w", fill="x", pady=(2, 0))
                self._wrapping_labels.append(help_label)
        bar = tk.Frame(frm, bg=theme.PAGE)
        bar.pack(fill="x", pady=(app.px(16), 0))
        pill(bar, "开始", self.execute, app, primary=True).pack(side="left")
        pill(bar, "打开输出文件夹", self.open_out, app).pack(side="left", padx=8)
        pill(bar, "输出位置", self.choose_output, app).pack(side="left")
        pill(bar, "取消", self.cancel_event.set, app).pack(side="left", padx=8)
        from officertools.engine.automation import AUTOMATABLE
        if self.tool.id in AUTOMATABLE:
            from officertools.automation_ui import save_rule
            pill(frm, "保存为目录规则", lambda: save_rule(self), app).pack(anchor="w", pady=(8, 0))
        self.progress = ttk.Progressbar(frm, maximum=100, style="App.Horizontal.TProgressbar")
        self.progress.pack(fill="x", pady=(8, 0))

    def manage_queue(self, var):
        dialog = tk.Toplevel(self.win)
        dialog.title("文件队列：按列表顺序处理")
        dialog.geometry(self.app._geo(700, 400))
        frame = ttk.Frame(dialog)
        frame.pack(fill="both", expand=True, padx=12, pady=12)
        # Listbox repeatedly measures every path when its widest row changes.
        # Treeview draws visible rows and can reorder their IDs without reloading text.
        ttk.Style(dialog).configure("FileQueue.Treeview", font=self.app.font,
                                    rowheight=self.app.font.metrics("linespace") + self.app.px(4))
        listing = ttk.Treeview(frame, selectmode="extended", show="tree", style="FileQueue.Treeview")
        bar = ttk.Scrollbar(frame, orient="vertical", command=listing.yview,
                            style="Page.{}.Vertical.TScrollbar".format(theme.CURRENT_THEME))
        listing.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        listing.pack(side="left", fill="both", expand=True)
        paths = {}
        for path in var.get().split("|"):
            if path:
                paths[listing.insert("", "end", text=path)] = path

        def select_all(_event):
            listing.selection_set(listing.get_children())
            return "break"

        for shortcut in platform_profile().shortcuts("a"):
            listing.bind(shortcut, select_all)

        def move(delta):
            selected = set(listing.selection())
            if not selected:
                return
            order = list(listing.get_children())
            if order[0 if delta < 0 else -1] in selected:
                return
            indices = range(len(order))
            for i in (indices if delta < 0 else reversed(indices)):
                if order[i] in selected:
                    order[i], order[i + delta] = order[i + delta], order[i]
            listing.set_children("", *order)

        def remove(items):
            if items:
                listing.delete(*items)

        def save():
            var.set("|".join(paths[item] for item in listing.get_children()))
            dialog.destroy()

        buttons = ttk.Frame(dialog)
        buttons.pack(fill="x", padx=12, pady=8)
        for label, command in (("上移", lambda: move(-1)), ("下移", lambda: move(1)),
                               ("移除", lambda: remove(listing.selection())),
                               ("清空", lambda: remove(listing.get_children())), ("完成", save)):
            pill(buttons, label, command, self.app).pack(side="left", padx=4)

    def choose_output(self):
        path = filedialog.askdirectory(parent=self.win)
        if path:
            self.output_folder = Path(path)
            self.write("输出到：" + path)

    def set_display_region(self, var, primary):
        from officertools.engine.media.desktop import desktop_region, windows_monitors
        try:
            layout = windows_monitors()
            var.set(",".join(map(str, desktop_region(layout, primary))))
            self.selected_layout = layout
        except (ValueError, RuntimeError, OSError) as exc:
            self.write(str(exc))

    def select_region(self,var):
        from PIL import ImageGrab, ImageTk
        from officertools.engine.media.desktop import desktop_region, overlay_geometry, windows_monitors
        root_visible = self.app.root.state() != "withdrawn"
        self.win.withdraw()
        self.app.root.withdraw()
        def show():
            try:
                left=top=0
                if sys.platform == "darwin":
                    from officertools.engine.common import Job
                    from officertools.engine.media.recording_devices import mac_display, mac_region_preview
                    display = mac_display(Job(self.tool.id, self.values(), self.outdir()))
                    capture = mac_region_preview(display)
                    left, top = round(display["x"]), round(display["y"])
                elif sys.platform == "win32":
                    layout = windows_monitors()
                    left, top, width, height = desktop_region(layout)
                    capture = ImageGrab.grab(all_screens=True)
                    if capture.size != (width, height) or windows_monitors() != layout:
                        raise RuntimeError("屏幕尺寸或布局发生变化，请重新框选。")
                else:
                    capture=ImageGrab.grab(all_screens=True)
                overlay=tk.Toplevel(self.win)
                overlay.overrideredirect(True)
                overlay.attributes("-topmost",True)
                overlay.geometry(overlay_geometry(capture.width, capture.height, left, top))
                canvas=tk.Canvas(overlay,highlightthickness=0,cursor="crosshair")
                canvas.pack(fill="both",expand=True)
                photo=ImageTk.PhotoImage(capture)
                canvas.photo=photo
                canvas.create_image(0,0,anchor="nw",image=photo)
                canvas.create_text(24,24,anchor="nw",text="拖动选择区域，Esc 取消",fill="#ff3355",font=self.app.font)
                state={}
                def finish(event=None):
                    overlay.destroy()
                    self.win.deiconify()
                    if root_visible:
                        self.app.root.deiconify()
                def down(event):
                    state["start"]=(event.x,event.y)
                def drag(event):
                    if "start" in state:
                        canvas.delete("selection")
                        canvas.create_rectangle(*state["start"],event.x,event.y,outline="#ff3355",width=3,tags="selection")
                def up(event):
                    if "start" in state:
                        x,y=state["start"]
                        w,h=abs(event.x-x),abs(event.y-y)
                        if w>1 and h>1:
                            # Windows uses physical pixels. The macOS adapter
                            # converts its own logical coordinates on capture.
                            var.set("{},{},{},{}".format(left+min(x,event.x),top+min(y,event.y),w,h))
                            if sys.platform == "win32" and self.tool.id in ("screen-record", "gif-record"):
                                self.selected_layout = layout
                    finish()
                canvas.bind("<ButtonPress-1>",down)
                canvas.bind("<B1-Motion>",drag)
                canvas.bind("<ButtonRelease-1>",up)
                overlay.bind("<Escape>",finish)
                overlay.focus_force()
            except Exception as exc:
                self.win.deiconify()
                if root_visible: self.app.root.deiconify()
                self.write(str(exc))
        self.win.after(200,show)

    def add_folder(self, var):
        path = filedialog.askdirectory(parent=self.win)
        if path:
            current = [p for p in var.get().split("|") if p]
            current.extend(str(p) for p in sorted(Path(path).rglob("*")) if p.is_file())
            var.set("|".join(dict.fromkeys(current)))

    def import_file_list(self, var):
        path = filedialog.askopenfilename(parent=self.win, title="导入文件清单：每行一个文件路径",
                                         filetypes=(("文本清单", "*.txt"), ("所有文件", "*")))
        if not path:
            return
        from officertools.file_queue import merge_paths, read_file_list
        try:
            imported = read_file_list(path)
            current = [item for item in var.get().split("|") if item]
            merged = merge_paths(current, imported)
        except (OSError, ValueError, RuntimeError) as exc:
            self.write(str(exc))
            messagebox.showerror("文件清单未导入", str(exc), parent=self.win)
            return
        var.set("|".join(merged))
        added = len(merged) - len(current)
        self.write("已从清单添加 {} 个文件，忽略 {} 个重复路径。".format(added, len(imported) - added))

    def browse(self, field, var):
        if field.kind == "dir":
            path = filedialog.askdirectory(parent=self.win)
            if path:
                var.set(path)
            return
        if field.kind == "files":
            paths = filedialog.askopenfilenames(parent=self.win)
            if paths:
                current = [p for p in var.get().split("|") if p]
                var.set("|".join(dict.fromkeys(current + list(paths))))
            return
        path = filedialog.askopenfilename(parent=self.win)
        if path:
            var.set(path)

    def detect_audio_devices(self, selector, role="microphone"):
        from officertools.engine.media.recording import recording_audio_devices
        results = queue.Queue()

        def detect():
            try:
                results.put((recording_audio_devices(role), None))
            except (OSError, RuntimeError) as exc:
                results.put(([], str(exc)))

        def show():
            try:
                devices, error = results.get_nowait()
            except queue.Empty:
                self.win.after(100, show)
                return
            selector.configure(values=("", *devices))
            self.write(error or ("可用设备：" + "、".join(devices) if devices else "未找到可用音频设备。"))
            if devices:
                selector.focus_set()

        threading.Thread(target=detect, daemon=True).start()
        self.win.after(100, show)

    def detect_displays(self):
        from officertools.engine.media.recording_devices import mac_devices
        try:
            for item in mac_devices()["displays"]:
                self.write("显示器 {}：位置 ({}, {})，尺寸 {}×{}，缩放 {}。".format(
                    item["index"], item["x"], item["y"], item["width"], item["height"], item["scale"]))
        except (OSError, RuntimeError, ValueError) as exc:
            self.write(str(exc))

    def test_audio_level(self, device, role="microphone"):
        from officertools.engine.media.recording import recording_audio_level
        outcome = queue.Queue()

        def test():
            try:
                outcome.put(recording_audio_level(device, role))
            except (OSError, RuntimeError, ValueError) as exc:
                outcome.put(str(exc))

        def show():
            try:
                self.write(outcome.get_nowait())
            except queue.Empty:
                self.win.after(100, show)

        self.write("正在测试所选设备的音量。")
        threading.Thread(target=test, daemon=True).start()
        self.win.after(100, show)

    def values(self):
        data = {}
        for key, widget in self.vars.items():
            if isinstance(widget, tk.Text):
                data[key] = widget.get("1.0", "end").strip("\n")
            else:
                data[key] = widget.get()
        if getattr(self, "watermark_layers", None):
            data["layers"] = json.dumps(self.watermark_layers, ensure_ascii=False)
        return data

    def outdir(self):
        folder = self.output_folder or state_dir() / "output" / self.tool.id
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def write(self, text):
        self.log.insert("end", text + "\n")
        self.log.see("end")

    def open_out(self):
        open_folder(self.outdir())

    def _special(self, frm):
        tid = self.tool.id
        if tid == "calc":
            self._form(frm)
            return
        if tid == "pick-color":
            self.special = ColorTool(self)
        elif tid == "image-viewer":
            self.special = ViewerTool(self)
        elif tid == "pdf-reader":
            self.special = PdfViewerTool(self)
        elif tid == "annotate":
            self.special = AnnotateTool(self)
        elif tid == "magnifier":
            self.special = MagnifierTool(self)
        elif tid == "folder-automation":
            from officertools.automation_ui import AutomationPanel
            self.special = AutomationPanel(self, frm)
