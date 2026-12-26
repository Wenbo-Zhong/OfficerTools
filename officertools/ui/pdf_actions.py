"""PdfActions for shared tool windows."""
from __future__ import annotations

import json
import queue
import threading
import tkinter as tk
import tkinter.filedialog as filedialog
from pathlib import Path
from tkinter import messagebox, ttk
from officertools.engine.common import Job

class PdfActions:
    def choose_scan_repair(self):
        from pypdf.errors import PdfReadError
        from .watermark_picker import RepairPicker
        try:
            return RepairPicker(self)
        except (OSError, ValueError, RuntimeError, PdfReadError) as exc:
            messagebox.showerror("框选扫描修补区", str(exc), parent=self.win)

    def choose_watermark_samples(self):
        from .watermark_picker import WatermarkPicker
        try:
            return WatermarkPicker(self)
        except (OSError, ValueError, RuntimeError) as exc:
            messagebox.showerror("选择图片水印", str(exc), parent=self.win)

    def open_pdf_workspace(self):
        from officertools.pdf_workspace import PdfWorkspace
        PdfWorkspace(self.win)

    def open_link_editor(self):
        from officertools.pdf_link_editor import PdfLinkEditor
        try:
            self.link_editor = PdfLinkEditor(self.win, self.vars)
        except (OSError, ValueError, RuntimeError) as exc:
            messagebox.showerror("链接区域", str(exc), parent=self.win)

    def update_layer_label(self):
        count = len(self.watermark_layers)
        self.layer_label.set("方案：{} 层".format(count) if count else "使用当前表单水印")

    def open_scan_preview(self):
        options = self.values()
        files = [path for path in options.get("file", "").split("|") if path.strip()]
        if not files:
            messagebox.showinfo("扫描预览", "请先添加 PDF 或 TIFF 文件。", parent=self.win)
            return
        chooser = tk.Toplevel(self.win)
        chooser.title("选择扫描预览文件与页码")
        chooser.transient(self.win)
        chooser.grab_set()
        frm = ttk.Frame(chooser, padding=16)
        frm.pack(fill="both", expand=True)
        ttk.Label(frm, text="从输入队列选择文件").pack(anchor="w")
        entries = ["{}. {}".format(n + 1, path) for n, path in enumerate(files)]
        selected = ttk.Combobox(frm, values=entries, state="readonly", width=65)
        selected.current(0)
        selected.pack(fill="x", pady=8)
        ttk.Label(frm, text="预览页码（从 1 开始）").pack(anchor="w")
        page_var = tk.StringVar(master=chooser, value="1")
        ttk.Entry(frm, textvariable=page_var).pack(fill="x", pady=8)

        def preview():
            try:
                page = int(page_var.get())
                if page < 1:
                    raise ValueError()
            except ValueError:
                messagebox.showerror("扫描预览", "请输入大于 0 的整数页码。", parent=chooser)
                return
            options["file"] = files[selected.current()]
            chooser.destroy()
            self.show_scan_preview(options, page)

        ttk.Button(frm, text="预览处理前后", command=preview).pack(anchor="e")

    def show_scan_preview(self, options, page):
        from tempfile import TemporaryDirectory
        from PIL import ImageTk
        from officertools.engine.pdf.scan import scan_preview

        window = tk.Toplevel(self.win)
        window.title("扫描处理预览：" + Path(options["file"]).name)
        status = ttk.Label(window, text="正在处理第 {} 页…".format(page), padding=10)
        status.pack(fill="x")
        result = queue.Queue()
        cancellation = threading.Event()
        window.bind("<Destroy>", lambda event: cancellation.set() if event.widget == window else None)

        def process():
            try:
                with TemporaryDirectory(prefix="officertools-preview-") as directory:
                    preview = scan_preview(Job("pdf-deskew", options, directory, cancel=cancellation), page)
                result.put((preview, None))
            except Exception as exc:
                result.put((None, str(exc)))

        def show():
            try:
                preview, error = result.get_nowait()
            except queue.Empty:
                window.after(80, show)
                return
            if error is not None:
                status.configure(text=error)
                return
            before, after, message = preview
            status.configure(text="第 {} 页 · {}".format(page, message))
            body = ttk.Frame(window, padding=10)
            body.pack(fill="both", expand=True)
            width = min(self.app.px(450), window.winfo_screenwidth() // 2 - 50)
            height = min(self.app.px(580), window.winfo_screenheight() - 180)
            for label, image in (("处理前", before), ("处理后", after)):
                pane = ttk.Frame(body)
                pane.pack(side="left", fill="both", expand=True, padx=8)
                ttk.Label(pane, text=label).pack(anchor="w")
                if image is None:
                    ttk.Label(pane, text="此页将跳过").pack(pady=30)
                else:
                    image.thumbnail((max(1, width), max(1, height)))
                    photo = ImageTk.PhotoImage(image, master=window)
                    widget = ttk.Label(pane, image=photo)
                    widget.image = photo
                    widget.pack()

        threading.Thread(target=process, daemon=True).start()
        window.after(80, show)

    def scan_preset(self, save=False):
        keys = {"dpi", "max-angle", "mode", "trim", "margin", "scan-color",
                "drop-blank", "min-edge", "quality", "auto-orient", "orientation-confidence", "orientation-rotate",
                "deskew-method", "midline", "crop-pages", "interpolation", "rotation-fill", "scan-jpeg"}
        choose = filedialog.asksaveasfilename if save else filedialog.askopenfilename
        path = choose(parent=self.win, defaultextension=".json", filetypes=[("JSON", "*.json")])
        if not path:
            return
        try:
            file = Path(path)
            if save:
                settings = {key: var.get() for key, var in self.vars.items() if key in keys}
                file.write_text(json.dumps(settings, indent=2), encoding="utf-8")
            else:
                settings = json.loads(file.read_text(encoding="utf-8-sig"))
                if (not isinstance(settings, dict) or not settings or not set(settings) <= keys
                        or any(not isinstance(value, str) for value in settings.values())):
                    raise ValueError("文件中没有有效的扫描预设。")
                for key, value in settings.items():
                    self.vars[key].set(value)
        except (OSError, ValueError) as exc:
            messagebox.showerror("扫描预设", str(exc), parent=self.win)

    def add_watermark_layer(self):
        from officertools.engine.pdf.watermarks import WATERMARK_FIELDS
        if len(self.watermark_layers) >= 32:
            messagebox.showinfo("水印方案", "最多添加 32 层水印。", parent=self.win)
            return
        current = self.values()
        self.watermark_layers.append({key: current[key] for key in WATERMARK_FIELDS if key in current})
        self.update_layer_label()

    def manage_watermark_layers(self):
        from officertools.engine.pdf.watermarks import parse_watermark_layers

        dialog = tk.Toplevel(self.win)
        dialog.title("管理水印方案")
        dialog.transient(self.win)
        dialog.grab_set()
        entries = tk.Listbox(dialog, width=55, height=12)
        entries.pack(fill="both", expand=True, padx=12, pady=12)
        actions = ttk.Frame(dialog, padding=(8, 0, 8, 8))
        actions.pack(fill="x")

        def refresh(selected=None):
            entries.delete(0, "end")
            for number, layer in enumerate(self.watermark_layers, 1):
                kind = layer.get("watermark-type", "auto")
                if kind == "pdf":
                    name = "PDF：" + Path(layer.get("pdf", "")).name
                elif kind == "shape":
                    name = "形状：" + layer.get("shape", "rectangle")
                else:
                    name = Path(layer["image"]).name if layer.get("image") else layer.get("text") or "内部资料"
                entries.insert("end", "{}. {} · {}".format(number, name, layer.get("position", "center")))
            if selected is not None and self.watermark_layers:
                entries.selection_set(min(selected, len(self.watermark_layers) - 1))
            self.update_layer_label()

        def modify(step=None):
            selected = entries.curselection()
            if not selected:
                return
            index = selected[0]
            if step is None:
                self.watermark_layers.pop(index)
                refresh(index)
            elif 0 <= index + step < len(self.watermark_layers):
                other = index + step
                self.watermark_layers[index], self.watermark_layers[other] = (
                    self.watermark_layers[other], self.watermark_layers[index])
                refresh(other)

        def transfer(save=False):
            if save and not self.watermark_layers:
                return
            choose = filedialog.asksaveasfilename if save else filedialog.askopenfilename
            path = choose(parent=dialog, defaultextension=".json", filetypes=[("JSON", "*.json")])
            if not path:
                return
            try:
                if save:
                    Path(path).write_text(json.dumps(self.watermark_layers, ensure_ascii=False, indent=2), encoding="utf-8")
                else:
                    self.watermark_layers = parse_watermark_layers(Path(path).read_text(encoding="utf-8-sig"))
                    refresh(0)
            except (OSError, ValueError) as exc:
                messagebox.showerror("水印方案", str(exc), parent=dialog)

        for label, callback in (("上移", lambda: modify(-1)), ("下移", lambda: modify(1)),
                                ("移除", modify), ("导入", transfer), ("保存", lambda: transfer(True))):
            ttk.Button(actions, text=label, command=callback).pack(side="left", padx=2)
        refresh()
