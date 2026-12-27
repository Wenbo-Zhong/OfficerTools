"""Choose one or more PDF image streams without guessing object numbers."""
from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import ttk, messagebox

from PIL import Image, ImageDraw, ImageTk

from officertools.engine.common import Job
from officertools.engine.pdf.document import open_pdf
from officertools.engine.pdf.image_streams import decoded_image, page_images, sample_number, sample_selection
from .widgets import pill


class RepairPicker:
    """Edit a common box or one display-pixel rectangle per marked page."""

    def __init__(self, host):
        from officertools.engine.pdf.scan_repair import RepairPages
        self.host = host
        options = host.values()
        self.multiple = "|" in options["file"]
        options["file"] = options["file"].split("|")[0]
        if not options["file"]:
            raise ValueError("请先添加扫描 PDF。")
        self.name = Path(options["file"]).name
        self.source = RepairPages(Job(host.tool.id, options, host.outdir()))
        self.pages = self.source.pages
        self.boxes = self.source.boxes.copy()
        self.color = options.get("repair-color", "all")
        self.common = None
        self.start = self.rect = self.size = None
        self.window = tk.Toplevel(host.win)
        self.window.bind("<Destroy>", lambda e: self.source.close() if e.widget == self.window else None)
        self.window.transient(host.win)
        self.window.bind("<Escape>", lambda _: self.window.destroy())
        try:
            self.setup(options)
        except Exception:
            self.window.destroy()
            raise

    def setup(self, options):
        host = self.host
        self.rotated = any(self.source.reader.pages[i].rotation % 360 for i in self.pages)
        by_page = self.rotated or bool(self.boxes) or (len(self.pages) > 1 and not options.get("repair-rect"))
        self.by_page = tk.BooleanVar(self.window, by_page)
        body = ttk.Frame(self.window, padding=host.app.px(12))
        body.pack(fill="both", expand=True)
        toolbar = ttk.Frame(body)
        toolbar.pack(fill="x")
        self.previous = ttk.Button(toolbar, text="上一页", command=lambda: self.show(self.position-1))
        self.previous.pack(side="left")
        self.page = ttk.Combobox(toolbar, values=[i+1 for i in self.pages], width=6, state="readonly")
        self.page.pack(side="left", padx=5)
        self.page.bind("<<ComboboxSelected>>", lambda _: self.show(self.page.current()))
        self.next = ttk.Button(toolbar, text="下一页", command=lambda: self.show(self.position+1))
        self.next.pack(side="left")
        self.scope = ttk.Checkbutton(toolbar, text="逐页框选", variable=self.by_page, command=self.change_scope)
        self.scope.pack(side="left", padx=12)
        self.clear = ttk.Button(toolbar, text="清除本页", command=self.clear_box)
        self.clear.pack(side="right")
        self.hint = ttk.Label(body)
        self.hint.pack(anchor="w", pady=(8, 0))
        if self.multiple:
            ttk.Label(body, text="当前显示队列首份 PDF。整批文件共用这里的页码和选区，请逐份核对预览。").pack(anchor="w")
        self.canvas = tk.Canvas(body, borderwidth=0, highlightthickness=0, cursor="crosshair")
        self.canvas.pack(pady=8)
        self.canvas.bind("<Button-1>", self.begin)
        self.canvas.bind("<B1-Motion>", self.drag)
        self.canvas.bind("<ButtonRelease-1>", lambda event: self.drag(event, commit=True))
        self.apply = ttk.Button(body, text="使用选区并启用预览", command=self.accept, state="disabled")
        self.apply.pack(side="right")
        ttk.Button(body, text="取消", command=self.window.destroy).pack(side="right", padx=8)
        self.status = ttk.Label(body)
        self.status.pack(side="left")
        self.show(self.pages.index(next(iter(self.boxes), self.pages[0])))
        self.window.grab_set()

    def show(self, position):
        if not 0 <= position < len(self.pages):
            return
        self.position = position
        self.page.current(position)
        self.index = self.pages[position]
        self.window.title(f"框选修补区 · {self.name} · 第 {self.index+1} 页")
        self.previous.configure(state="normal" if position else "disabled")
        self.next.configure(state="normal" if position+1 < len(self.pages) else "disabled")
        self.canvas.delete("all")
        self.photo = self.start = self.size = None
        try:
            image, _ = self.source.read(self.index)
        except (ValueError, RuntimeError) as exc:
            if len(self.pages) == 1:
                raise
            self.canvas.configure(width=440, height=140, cursor="arrow")
            self.canvas.create_text(220, 70, text=f"本页无法框选。\n{exc}", width=395, justify="center")
        else:
            self.size = image.size
            image.thumbnail((int(self.window.winfo_screenwidth()*.75), int(self.window.winfo_screenheight()*.59)),
                            Image.Resampling.LANCZOS)
            self.display = image.size
            self.photo = ImageTk.PhotoImage(image, master=self.window)
            self.canvas.configure(width=image.width, height=image.height, cursor="crosshair")
            self.canvas.create_image(0, 0, image=self.photo, anchor="nw")
        self.refresh()

    def change_scope(self):
        # Never copy a page-specific rectangle to other pages implicitly.
        self.common = None
        self.start = None
        self.refresh()

    def clear_box(self):
        if self.by_page.get():
            self.boxes.pop(self.index, None)
        else:
            self.common = None
        self.start = None
        self.refresh()

    def refresh(self):
        local = self.by_page.get()
        box = self.boxes.get(self.index) if local else self.common
        self.rect = ",".join(map(str, box)) if box else None
        self.canvas.delete("selection")
        if box and self.size:
            x, y, w, h = box
            sx, sy = self.display[0]/self.size[0], self.display[1]/self.size[1]
            self.canvas.create_rectangle(x*sx, y*sy, (x+w)*sx, (y+h)*sy,
                                         outline="#128763", width=2, tags="selection")
        self.scope.configure(state="disabled" if self.rotated else "normal")
        self.clear.configure(text="清除本页" if local else "清除选区", state="normal" if box else "disabled")
        if local:
            marked = "、".join(str(i+1) for i in sorted(self.boxes)[:6]) or "无"
            if len(self.boxes) > 6:
                marked += "…"
            text = f"每页一框，仅修补已框选页。已选 {len(self.boxes)} 页（{marked}）"
        else:
            text = "共用选区，所有选定页使用同一像素矩形。"
        self.hint.configure(text=text)
        self.apply.configure(state="normal" if (self.boxes if local else self.common) else "disabled")
        hint = {"red": "仅修补红色，请核对蒙版。", "blue": "仅修补蓝色，请核对蒙版。"}
        self.status.configure(text=self.rect or hint.get(self.color, "拖动框选，四周留出背景。"))

    def begin(self, event):
        if self.size is None:
            return
        self.start = event.x, event.y
        self.drag(event)

    def drag(self, event, *, commit=False):
        if self.start is None:
            return
        x0, x1 = sorted((self.start[0], event.x))
        y0, y1 = sorted((self.start[1], event.y))
        if commit:
            self.start = None
        self.canvas.delete("selection")
        w, h = self.display
        width, height = self.size
        left, top = x0*width//w, y0*height//h
        right, bottom = (x1*width+w-1)//w, (y1*height+h-1)//h
        if (x0 < x1 and y0 < y1 and 0 < left and 0 < top and right < width and bottom < height
                and (self.color != "all" or min(right-left, bottom-top) < 128)):
            box = (left, top, right-left, bottom-top)
            if not commit:
                self.canvas.create_rectangle(x0, y0, x1, y1, outline="#128763", width=2, tags="selection")
                self.status.configure(text=",".join(map(str, box)))
                return
            if self.by_page.get():
                self.boxes[self.index] = box
            else:
                self.common = box
            self.refresh()
            return
        self.rect = None
        self.canvas.create_rectangle(x0, y0, x1, y1, outline="#e74660", width=2, tags="selection")
        warning = "请避开边缘。" if self.color != "all" else "请避开边缘，短边小于 128 个原图像素。"
        self.status.configure(text=warning)
        self.apply.configure(state="disabled")

    def accept(self):
        if self.by_page.get():
            area = ";".join(f"{i+1}:" + ",".join(map(str, self.boxes[i])) for i in sorted(self.boxes))
        else:
            area = self.rect
        if area:
            for key, value in (("repair-rect", area), ("repair-mask", ""),
                               ("match", "scan-repair"), ("preview", "1")):
                self.host.vars[key].set(value)
            self.window.destroy()


class WatermarkPicker:
    page_size = 6

    def __init__(self, host):
        self.host = host
        app = host.app
        options = host.values()
        self.match = options["match"] if options["match"] in ("pdf-exact", "pdf-similar") else "stream-md5"
        path = options["sample-pdf"] or options["file"].split("|")[0]
        if not path:
            raise ValueError("请先选择样本 PDF，或在输入队列中添加 PDF。")
        self.password = options["sample-password"] if options["sample-pdf"] else options["password"]
        self.path = Path(path)
        self.doc = open_pdf(Job(host.tool.id, {"file": path, "password": self.password}, host.outdir()))
        try:
            if not self.doc.is_pdf or not len(self.doc):
                raise ValueError("请选择包含页面的 PDF 文件。")
            self.selected = set()
            self.page = 1
            try:
                self.page = min(len(self.doc), sample_number(options["sample-page"]))
                if options["match"] == self.match and options["sample-pdf"]:
                    self.selected.update(sample_selection(str(self.page), options["sample-index"]))
            except ValueError:
                pass  # The dialog can replace an invalid manual selection.
            self.window = tk.Toplevel(host.win)
            self.window.bind("<Destroy>", self._close, add="+")
            self.window.title("选择图片水印 · " + self.path.name)
            self.window.transient(host.win)
            self.window.bind("<Escape>", lambda _: self.window.destroy())
            body = ttk.Frame(self.window, padding=app.px(14))
            body.pack(fill="both", expand=True)
            ttk.Label(body, text="勾选要移除的独立图片，可跨页选择。请勿勾选整页扫描底图。").pack(anchor="w")
            nav = ttk.Frame(body)
            nav.pack(fill="x", pady=8)
            self.previous = ttk.Button(nav, text="上一页", command=lambda: self.show(self.page-1))
            self.previous.pack(side="left")
            self.entry = tk.StringVar(master=self.window)
            page = ttk.Entry(nav, width=6, textvariable=self.entry, justify="center")
            page.pack(side="left", padx=4)
            page.bind("<Return>", lambda _: self.jump())
            ttk.Label(nav, text="/ {} 页".format(len(self.doc))).pack(side="left")
            ttk.Button(nav, text="跳转", command=self.jump).pack(side="left", padx=4)
            self.next = ttk.Button(nav, text="下一页", command=lambda: self.show(self.page+1))
            self.next.pack(side="left")
            self.more = ttk.Button(nav, text="下一组", command=lambda: self.show(self.page, self.offset+self.page_size))
            self.more.pack(side="right")
            self.less = ttk.Button(nav, text="上一组", command=lambda: self.show(self.page, self.offset-self.page_size))
            self.less.pack(side="right", padx=4)
            self.grid = ttk.Frame(body)
            self.grid.pack(fill="both", expand=True)
            for i in range(3):
                self.grid.columnconfigure(i, weight=1, uniform="samples")
            self.status = ttk.Label(body, wraplength=app.px(560))
            self.status.pack(anchor="w", pady=8)
            bar = ttk.Frame(body)
            bar.pack(fill="x")
            pill(bar, "清空选择", self.clear, app).pack(side="left")
            self.apply = pill(bar, "使用所选样本", self.accept, app, primary=True)
            self.apply.pack(side="right")
            pill(bar, "取消", self.window.destroy, app).pack(side="right", padx=8)
            self.show(self.page)
            self.window.grab_set()
        except Exception:
            if hasattr(self, "window"):
                self.window.destroy()
            if not self.doc.is_closed:
                self.doc.close()
            raise

    def _close(self, event):
        if event.widget == self.window:
            self.doc.close()

    def jump(self):
        try:
            page = int(self.entry.get())
            if not 1 <= page <= len(self.doc):
                raise ValueError()
        except ValueError:
            self.entry.set(str(self.page))
            messagebox.showinfo("样本页码", "请输入 1 到 {} 之间的页码。".format(len(self.doc)), parent=self.window)
            return
        self.show(page)

    def show(self, page, offset=0):
        self.page, self.offset = page, offset
        self.entry.set(str(page))
        self.images = page_images(self.doc[page-1])
        for button, enabled in ((self.previous, page > 1), (self.next, page < len(self.doc)),
                                (self.less, offset > 0), (self.more, offset+self.page_size < len(self.images))):
            button.configure(state="normal" if enabled else "disabled")
        for child in self.grid.winfo_children():
            child.destroy()
        self.checks = {}
        if not self.images:
            ttk.Label(self.grid, text="此页没有独立图片，请换一页查看。", padding=32).grid(row=0, columnspan=3)
        for slot, (xref, mask, width, height) in enumerate(self.images[offset:offset+self.page_size]):
            key = page, offset+slot+1
            card = ttk.Frame(self.grid, padding=5)
            card.grid(row=slot//3, column=slot%3, sticky="nsew")
            text = "#{}   {}×{}{}".format(key[1], width, height, " · 蒙版" if mask else "")
            try:
                # Bound preview allocations. Raw matching itself does not need a decoded bitmap.
                if width * height > 16_000_000:
                    raise ValueError("图片过大")
                image = decoded_image(self.doc, xref, mask)
                px = self.host.app.px
                tile = Image.new("RGB", (px(178), px(108)), "#f4f4f4")
                draw = ImageDraw.Draw(tile)
                step = px(10)
                for y in range(0, tile.height, step):
                    for x in range(step * ((y//step) % 2), tile.width, 2*step):
                        draw.rectangle((x, y, x+step-1, y+step-1), fill="#dddddd")
                image.thumbnail(tile.size, Image.Resampling.LANCZOS)
                tile.paste(image, ((tile.width-image.width)//2, (tile.height-image.height)//2), image)
                photo = ImageTk.PhotoImage(tile, master=self.window)
            except (ValueError, RuntimeError, OSError):
                photo = None
                text += "\n无法预览"
            var = tk.BooleanVar(master=self.window, value=key in self.selected)
            check = ttk.Checkbutton(card, text=text, compound="top", variable=var,
                                    command=lambda k=key, v=var: self.toggle(k, v.get()))
            if photo:
                check.configure(image=photo)
                check.image = photo
            check.pack(anchor="center", pady=6)
            self.checks[key] = check
        self.update_status()

    def toggle(self, key, enabled):
        (self.selected.add if enabled else self.selected.discard)(key)
        self.update_status()

    def clear(self):
        self.selected.clear()
        self.show(self.page, self.offset)

    def update_status(self):
        self.apply.configure(state="normal" if self.selected else "disabled")
        names = ["{}:{}".format(*pair) for pair in sorted(self.selected)[:10]]
        self.status.configure(text="本页 {} 张 · 已选 {} 张  {}{}".format(
            len(self.images), len(self.selected), "、".join(names), "…" if len(self.selected) > 10 else ""))

    def accept(self):
        if not self.selected:
            return
        options = {"sample-pdf": str(self.path), "sample-password": self.password,
                   "sample-page": str(self.page), "match": self.match, "preview": "1",
                   "sample-index": ",".join("{}:{}".format(*pair) for pair in sorted(self.selected))}
        for key, value in options.items():
            self.host.vars[key].set(value)
        self.window.destroy()
