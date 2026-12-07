"""SlideshowActions for shared tool windows."""
from __future__ import annotations

import tkinter.filedialog as filedialog
from pathlib import Path
from tkinter import messagebox

class SlideshowActions:
    def slideshow_settings(self):
        from officertools.slideshow_ui import SlideEditor
        try:
            self.slideshow_editor = SlideEditor(self)
        except (OSError, ValueError) as exc:
            messagebox.showerror("逐张设置", str(exc), parent=self.win)

    def slideshow_layout(self):
        from officertools.slideshow_ui import LayoutEditor
        self.slideshow_layout_editor = LayoutEditor(self)

    def slideshow_images(self):
        from officertools.slideshow_image_ui import ImageEditor
        try:
            self.slideshow_image_editor = ImageEditor(self)
        except (OSError, ValueError) as exc:
            messagebox.showerror("幻灯片图片编辑", str(exc), parent=self.win)

    def slideshow_compression(self):
        from officertools.slideshow_ui import CompressionEditor
        self.slideshow_compression_editor = CompressionEditor(self)

    def slideshow_project(self, save=False):
        from officertools.engine.slideshow_project import load_project, save_project
        choose = filedialog.asksaveasfilename if save else filedialog.askopenfilename
        filetypes = [("幻灯片工程", "*.json")]
        if not save:
            filetypes = [("幻灯片工程", "*.json *.psk"), ("原版 PSK 工程", "*.psk")] + filetypes
        path = choose(parent=self.win, defaultextension=".json", filetypes=filetypes)
        if not path:
            return
        try:
            if save:
                save_project(path, self.values())
                self.write("已保存幻灯片工程；工程引用原图片与音乐文件，请一起保留。")
            elif Path(path).suffix.lower() == ".psk":
                from officertools.slideshow_import_ui import ImportDialog
                self.slideshow_import_dialog = ImportDialog(self, path)
            else:
                values = load_project(path)
                self.restore_slideshow_project(values)
                self.write("已恢复图片顺序与编辑、逐张转场、音乐队列、循环和导出设置。")
        except (OSError, ValueError) as exc:
            messagebox.showerror("幻灯片工程", str(exc), parent=self.win)

    def restore_slideshow_project(self, values):
        # Apply only after the entire project has been validated. Old projects
        # restore defaults instead of inheriting another project's settings.
        values = dict(values)
        for field in self.tool.fields:
            values.setdefault(field.key, field.default)
        for key, value in values.items():
            self.vars[key].set(value)

    def slideshow_export_psk(self):
        path = filedialog.askopenfilename(parent=self.win, title="选择提供效果与计时的原版 PSK 样板",
                                         filetypes=[("原版 PSK 工程", "*.psk")])
        if not path:
            return
        try:
            from officertools.slideshow_export_ui import ExportDialog
            self.slideshow_export_dialog = ExportDialog(self, path)
        except (OSError, RuntimeError, ValueError) as exc:
            messagebox.showerror("PSK 导出", str(exc), parent=self.win)
