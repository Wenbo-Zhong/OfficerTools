"""Select link rectangles on the actual, rotated PDF page."""
import tkinter as tk
from tkinter import ttk

import fitz
from PIL import Image, ImageTk


class PdfLinkEditor:
    def __init__(self, parent, variables):
        self.variables = variables
        paths = variables["file"].get().split("|")
        if not paths[0]:
            raise ValueError("请先选择 PDF 文件。")
        self.doc = fitz.open(paths[0])
        password = variables["password"].get() if "password" in variables else ""
        if self.doc.needs_pass and not self.doc.authenticate(password):
            self.doc.close()
            raise ValueError("请输入正确的 PDF 密码。")
        if not len(self.doc):
            self.doc.close()
            raise ValueError("PDF 中没有页面。")
        self.window = tk.Toplevel(parent)
        self.window.title("在页面上选择链接区域")
        self.window.geometry("800x660")
        self.start = None
        self.bounds = None
        self.rect = None
        self.page = tk.IntVar(master=self.window, value=1)
        bar = ttk.Frame(self.window, padding=8)
        bar.pack(fill="x")
        ttk.Label(bar, text="页码").pack(side="left")
        self.selector = ttk.Combobox(bar, textvariable=self.page, state="readonly",
                                     values=tuple(range(1, len(self.doc)+1)), width=8)
        self.selector.pack(side="left", padx=6)
        self.selector.bind("<<ComboboxSelected>>", self.draw)
        ttk.Button(bar, text="使用框选区域", command=self.apply).pack(side="left", padx=8)
        self.status = ttk.Label(self.window, text="在预览上拖出链接矩形，再点击“使用框选区域”。", padding=8)
        self.status.pack(side="bottom", fill="x")
        self.canvas = tk.Canvas(self.window, bg="#283044", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self.draw)
        self.canvas.bind("<ButtonPress-1>", self.begin)
        self.canvas.bind("<B1-Motion>", self.drag)
        self.canvas.bind("<ButtonRelease-1>", self.drag)
        self.window.bind("<Destroy>", self.close, add="+")

    def close(self, event):
        if event.widget == self.window:
            self.doc.close()

    def draw(self, event=None):
        page = self.doc[self.page.get()-1]
        scale = min(max(1, self.canvas.winfo_width()-20)/page.rect.width,
                    max(1, self.canvas.winfo_height()-20)/page.rect.height)
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
        self.photo = ImageTk.PhotoImage(Image.frombytes("RGB", (pix.width, pix.height), pix.samples),
                                        master=self.window)
        x, y = (self.canvas.winfo_width()-pix.width)/2, (self.canvas.winfo_height()-pix.height)/2
        self.bounds = x, y, pix.width/page.rect.width, pix.height/page.rect.height
        self.canvas.delete("all")
        self.canvas.create_image(x, y, anchor="nw", image=self.photo)
        self.rect = None
        self.start = None

    def point(self, event):
        x, y, sx, sy = self.bounds
        rect = self.doc[self.page.get()-1].rect
        return min(rect.width, max(0, (event.x-x)/sx)), min(rect.height, max(0, (event.y-y)/sy))

    def begin(self, event):
        if self.bounds:
            self.start = self.point(event)

    def drag(self, event):
        if self.start is None:
            return
        end = self.point(event)
        self.rect = fitz.Rect(min(self.start[0], end[0]), min(self.start[1], end[1]),
                              max(self.start[0], end[0]), max(self.start[1], end[1]))
        x, y, sx, sy = self.bounds
        self.canvas.delete("selection")
        self.canvas.create_rectangle(x+self.rect.x0*sx, y+self.rect.y0*sy,
                                     x+self.rect.x1*sx, y+self.rect.y1*sy,
                                     outline="#638aff", width=3, tags="selection")

    def apply(self):
        if self.rect is None or self.rect.width < 1 or self.rect.height < 1:
            self.status.configure(text="请先框选至少 1 点宽、1 点高的矩形。")
            return
        self.variables["rect"].set(",".join("{:.3f}".format(value) for value in self.rect))
        self.variables["ranges"].set(str(self.page.get()))
        self.window.destroy()
