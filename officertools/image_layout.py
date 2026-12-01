"""Preview crop bounds and watermark placement on the first input image."""
from pathlib import Path
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageTk

from officertools.engine.images import render_watermark


class ImageLayout:
    def __init__(self, parent, tool, fields):
        paths = [path for path in fields["files"].get().split("|") if path.strip()]
        if not paths:
            raise ValueError("请先添加图片。")
        with Image.open(paths[0]) as source:
            self.original = source.convert("RGBA")
        self.fields = fields
        self.watermark = tool == "img-watermark"
        if self.watermark:
            anchor = tuple(max(0, min(1, float(fields[key].get() or 50) / 100))
                           for key in ("watermark-x", "watermark-y"))
            self.alpha = max(0, min(255, int(float(fields["opacity"].get() or 80))))
        self.pending = None
        self.start = None
        self.window = tk.Toplevel(parent)
        self.window.title("画布预览 · " + Path(paths[0]).name)
        self.window.transient(parent)
        self.window.grab_set()
        size = (min(780, parent.winfo_screenwidth() - 100),
                min(510, parent.winfo_screenheight() - 210))
        preview = self.original.copy()
        preview.thumbnail(tuple(max(1, dimension) for dimension in size))
        self.preview_size = preview.size
        self.status = tk.StringVar(master=self.window)
        ttk.Label(self.window, textvariable=self.status, padding=8).pack(fill="x")
        self.canvas = tk.Canvas(self.window, width=preview.width, height=preview.height,
                                highlightthickness=0, background="#283044")
        self.canvas.pack(padx=10)
        self.item = self.canvas.create_image(0, 0, anchor="nw")
        ttk.Button(self.window, text="应用到表单", command=self.apply).pack(pady=8)
        self.display(preview)
        self.canvas.bind("<ButtonPress-1>", self.press)
        self.canvas.bind("<B1-Motion>", self.move)
        self.canvas.bind("<ButtonRelease-1>", self.release)
        if self.watermark:
            self.redraw_watermark(anchor, fields["watermark-mode"].get())
            self.status.set("点击或拖拽定位水印，位置按各张图片的宽高比例应用。")
        else:
            self.status.set("拖拽选区。应用后，同一组像素边距用于列表中的图片。")

    def display(self, image):
        self.photo = ImageTk.PhotoImage(image, master=self.window)
        self.canvas.itemconfigure(self.item, image=self.photo)

    def point(self, event):
        width, height = self.preview_size
        return min(width, max(0, event.x)), min(height, max(0, event.y))

    def press(self, event):
        self.start = self.point(event)
        self.move(event)

    def move(self, event):
        if self.start is None:
            return
        end = self.point(event)
        self.canvas.delete("selection")
        if self.watermark:
            x, y = end
            self.canvas.create_oval(x-5, y-5, x+5, y+5, outline="#5b8dff", width=2, tags="selection")
        else:
            self.canvas.create_rectangle(*self.start, *end, outline="#5b8dff", width=2, tags="selection")

    def release(self, event):
        if self.start is None:
            return
        end = self.point(event)
        width, height = self.preview_size
        start, self.start = self.start, None
        if self.watermark:
            anchor = end[0] / width, end[1] / height
            self.redraw_watermark(anchor, "single")
            self.pending = {"watermark-mode": "single", "watermark-x": repr(anchor[0]*100),
                            "watermark-y": repr(anchor[1]*100)}
            self.status.set("水印位置：水平 {:.1%}，垂直 {:.1%}".format(*anchor))
            return
        left, right = sorted(round(x * self.original.width / width) for x in (start[0], end[0]))
        top, bottom = sorted(round(y * self.original.height / height) for y in (start[1], end[1]))
        self.pending = None
        if left == right or top == bottom:
            self.status.set("请拖拽选择有效的裁剪区域。")
            return
        self.pending = {"mode": "margin", "left": str(left), "top": str(top),
                        "right": str(self.original.width-right), "bottom": str(self.original.height-bottom)}
        self.status.set("裁剪尺寸：{} × {} 像素".format(right-left, bottom-top))

    def redraw_watermark(self, anchor, mode):
        text = self.fields["text"].get().strip() or "草稿"
        image = render_watermark(self.original, text, self.alpha, mode, anchor)
        image.thumbnail(self.preview_size)
        self.display(image)

    def apply(self):
        if self.pending:
            for key, value in self.pending.items():
                self.fields[key].set(value)
            self.window.destroy()
