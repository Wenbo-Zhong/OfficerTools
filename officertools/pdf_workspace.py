"""Interactive page ordering and crop previews for PDF documents."""
import os
import tempfile
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

import fitz
from PIL import Image, ImageTk
from .engine.page_geometry import bounds as crop_bounds, polygon, split as split_polygon, clip_pdf_page


class PdfWorkspace:
    def __init__(self, parent):
        self.win = tk.Toplevel(parent)
        self.win.title("PDF 页面工作台")
        self.win.geometry("940x680")
        self.doc = None
        self.path = None
        self.password = ""
        self.pages = ()
        self.undo = []
        self.redo = []
        self.thumbnails = {}
        self.thumb_task = None
        self.drag = None
        self.start = None
        self.stroke = []
        self.bounds = None
        self.mode = tk.StringVar(master=self.win, value="框选裁剪")
        self.status = tk.StringVar(value="拖拽缩略图调整页序，在右侧预览上框选裁剪区域。")
        bar = ttk.Frame(self.win, padding=8)
        bar.pack(fill="x")
        for label, callback in (
            ("打开 PDF", self.open), ("撤销", lambda: self.restore(self.undo, self.redo)),
            ("重做", lambda: self.restore(self.redo, self.undo)),
            ("清除裁剪", lambda: self.crop(None)), ("导出 PDF", self.save),
        ):
            ttk.Button(bar, text=label, command=callback).pack(side="left", padx=3)
        edit = ttk.Frame(self.win, padding=(8, 0, 8, 8))
        edit.pack(fill="x")
        for label, callback in (
            ("复制选中页", self.duplicate), ("插入空白页", self.insert_blank),
            ("删除选中页", self.delete),
        ):
            ttk.Button(edit, text=label, command=callback).pack(side="left", padx=3)
        ttk.Combobox(bar, textvariable=self.mode, state="readonly", width=10,
                     values=("框选裁剪", "横向切线", "纵向切线", "斜向切线", "自由切线")).pack(side="left", padx=8)
        self.mode.trace_add("write", self.mode_changed)
        ttk.Label(self.win, textvariable=self.status, padding=8).pack(side="bottom", fill="x")
        body = ttk.Frame(self.win)
        body.pack(fill="both", expand=True)
        side = ttk.Frame(body)
        side.pack(side="left", fill="y")
        self.win.row_style = ttk.Style(self.win)
        self.win.row_style.configure("PdfWorkspace.Treeview", rowheight=78)
        self.tree = ttk.Treeview(side, show="tree", selectmode="extended", style="PdfWorkspace.Treeview")
        self.tree.column("#0", width=160)
        scroll = ttk.Scrollbar(side, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(fill="y", expand=True)
        self.canvas = tk.Canvas(body, bg="#283044", highlightthickness=0)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.preview)
        self.tree.bind("<ButtonPress-1>", self.drag_begin)
        self.tree.bind("<ButtonRelease-1>", self.drag_end)
        self.canvas.bind("<Configure>", self.preview)
        self.canvas.bind("<ButtonPress-1>", self.crop_begin)
        self.canvas.bind("<B1-Motion>", self.crop_move)
        self.canvas.bind("<ButtonRelease-1>", self.crop_end)
        self.win.bind("<Destroy>", self.close, add="+")

    def close(self, event):
        if event.widget == self.win:
            self.cancel_thumbnails()
            if self.doc:
                self.doc.close()

    def mode_changed(self, *_):
        self.status.set("自由切线：从当前页面边界拖动到另一处边界，路径不可交叉。"
                        if self.mode.get() == "自由切线" else
                        "斜向切线：拖动确定方向，直线自动延伸到页面边界。"
                        if self.mode.get() == "斜向切线" else "在预览上拖动裁剪或切分页面。")

    def cancel_thumbnails(self):
        if self.thumb_task is not None:
            self.win.after_cancel(self.thumb_task)
            self.thumb_task = None

    def open(self):
        path = filedialog.askopenfilename(parent=self.win, filetypes=[("PDF", "*.pdf")])
        if not path:
            return
        if self.undo and not messagebox.askokcancel("打开 PDF", "放弃当前页面编辑？", parent=self.win):
            return
        doc = None
        password = ""
        try:
            doc = fitz.open(path)
            if doc.needs_pass:
                password = simpledialog.askstring("打开 PDF", "输入 PDF 密码", show="•", parent=self.win)
                if password is None:
                    doc.close()
                    return
                if not doc.authenticate(password):
                    raise ValueError("PDF 密码不正确。")
            if not doc.is_pdf or not len(doc):
                raise ValueError("请选择包含页面的 PDF。")
        except Exception as exc:
            if doc is not None:
                doc.close()
            messagebox.showerror("打开失败", str(exc), parent=self.win)
            return
        self.cancel_thumbnails()
        if self.doc:
            self.doc.close()
        self.doc, self.path, self.password = doc, Path(path), password
        self.pages = tuple((i, None) for i in range(len(doc)))
        self.undo.clear()
        self.redo.clear()
        self.thumbnails.clear()
        self.refresh(("0",))

    def refresh(self, selected):
        self.cancel_thumbnails()
        self.tree.delete(*self.tree.get_children())
        for position, (source, crop) in enumerate(self.pages):
            self.tree.insert("", "end", iid=str(position), text="第 {} 页{}".format(position + 1, " · 已裁剪" if crop else ""),
                             image=self.thumbnails.get(source, ""))
        self.tree.selection_set(selected)
        if selected:
            self.tree.see(selected[0])
        self.status.set("{} 页 · 拖拽调整页序 · 在预览上框选裁剪".format(len(self.pages)))
        self.preview()
        self.thumb_task = self.win.after_idle(self.load_thumbnail, 0)

    def render(self, source, width, height):
        if isinstance(source, tuple):
            w, h = source
            scale = min(width / w, height / h)
            return ImageTk.PhotoImage(Image.new("RGB", (max(1, int(w*scale)), max(1, int(h*scale))), "white"),
                                      master=self.win)
        page = self.doc[source]
        scale = min(width / page.rect.width, height / page.rect.height)
        pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
        image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
        return ImageTk.PhotoImage(image, master=self.win)

    def load_thumbnail(self, position):
        self.thumb_task = None
        if position >= len(self.pages):
            return
        source = self.pages[position][0]
        try:
            if source not in self.thumbnails:
                self.thumbnails[source] = self.render(source, 58, 68)
            self.tree.item(str(position), image=self.thumbnails[source])
        except (RuntimeError, ValueError) as exc:
            self.status.set("第 {} 页缩略图无法加载：{}".format(position + 1, exc))
        self.thumb_task = self.win.after(1, self.load_thumbnail, position + 1)

    def preview(self, _event=None):
        self.canvas.delete("all")
        self.start = None
        self.bounds = None
        selected = self.tree.selection()
        if not selected:
            return
        source, crop = self.pages[int(selected[0])]
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        try:
            self.photo = self.render(source, max(1, width - 20), max(1, height - 20))
        except (RuntimeError, ValueError) as exc:
            self.status.set("预览失败：{}".format(exc))
            return
        w, h = self.photo.width(), self.photo.height()
        x, y = (width - w) / 2, (height - h) / 2
        self.bounds = x, y, w, h
        self.canvas.create_image(x, y, image=self.photo, anchor="nw")
        if crop:
            self.canvas.create_polygon(*[value for px, py in polygon(crop) for value in (x+px*w, y+py*h)],
                                       outline="#638aff", fill="", width=3)

    def change(self, pages, selected):
        pages = tuple(pages)
        if pages != self.pages:
            self.undo.append((self.pages, self.tree.selection()))
            self.redo.clear()
            self.pages = pages
            self.refresh(selected)

    def duplicate(self):
        indexes = sorted(map(int, self.tree.selection()))
        if not indexes:
            return
        insertion = indexes[-1] + 1
        copies = tuple(self.pages[i] for i in indexes)
        self.change(self.pages[:insertion] + copies + self.pages[insertion:],
                    tuple(str(insertion+i) for i in range(len(copies))))

    def insert_blank(self):
        if self.doc is None:
            return
        selected = self.tree.selection()
        insertion = int(selected[-1]) + 1 if selected else len(self.pages)
        source, crop = self.pages[int(selected[0])] if selected else self.pages[-1]
        size = source if isinstance(source, tuple) else tuple(self.doc[source].rect[2:])
        if crop:
            left, top, right, bottom = crop_bounds(crop)
            size = (size[0]*(right-left), size[1]*(bottom-top))
        self.change(self.pages[:insertion] + ((size, None),) + self.pages[insertion:], (str(insertion),))

    def delete(self):
        indexes = set(map(int, self.tree.selection()))
        if not indexes:
            return
        if len(indexes) == len(self.pages):
            self.status.set("请至少保留一页。")
            return
        remaining = tuple(page for i, page in enumerate(self.pages) if i not in indexes)
        self.change(remaining, (str(min(min(indexes), len(remaining)-1)),))

    def restore(self, history, other):
        if history:
            other.append((self.pages, self.tree.selection()))
            self.pages, selected = history.pop()
            self.refresh(selected)

    def drag_begin(self, event):
        row = self.tree.identify_row(event.y)
        if row:
            selected = self.tree.selection()
            self.drag = (row, selected if row in selected else (row,), event.y)
        if row and row in self.tree.selection() and not event.state & 5:
            return "break"

    def drag_end(self, event):
        drag, self.drag = self.drag, None
        row = self.tree.identify_row(event.y)
        if not drag or not row or not self.tree.bbox(row):
            return
        origin, selected, start_y = drag
        if abs(event.y - start_y) < 5:
            if not event.state & 5:
                self.tree.selection_set(origin)
            return
        indexes = sorted(map(int, selected))
        _, top, _, height = self.tree.bbox(row)
        target = int(row) + (event.y >= top + height / 2)
        insertion = target - sum(index < target for index in indexes)
        pages = [page for i, page in enumerate(self.pages) if i not in indexes]
        pages[insertion:insertion] = [self.pages[i] for i in indexes]
        self.change(pages, tuple(str(insertion+i) for i in range(len(indexes))))

    def point(self, event):
        x, y, w, h = self.bounds
        return min(1, max(0, (event.x-x)/w)), min(1, max(0, (event.y-y)/h))

    def crop_begin(self, event):
        if self.bounds:
            self.start = self.point(event)
            self.stroke = [self.start]

    def crop_move(self, event):
        if self.start is None:
            return
        x, y, w, h = self.bounds
        end = self.point(event)
        self.canvas.delete("draft")
        if self.mode.get() in ("斜向切线", "自由切线"):
            if self.mode.get() == "自由切线":
                if abs(end[0]-self.stroke[-1][0])+abs(end[1]-self.stroke[-1][1]) > .005:
                    self.stroke.append(end)
                points = [*self.stroke, end]
            else:
                points = [self.start, end]
            self.canvas.create_line(*[v for px, py in points for v in (x+px*w, y+py*h)],
                                    fill="#638aff", width=3, tags="draft")
            return
        if self.mode.get() != "框选裁剪":
            if self.mode.get() == "横向切线":
                coords = (x, y+end[1]*h, x+w, y+end[1]*h)
            else:
                coords = (x+end[0]*w, y, x+end[0]*w, y+h)
            self.canvas.create_line(*coords, fill="#638aff", width=3, tags="draft")
            return
        self.canvas.create_rectangle(x+self.start[0]*w, y+self.start[1]*h, x+end[0]*w, y+end[1]*h,
                                     outline="#638aff", width=3, tags="draft")

    def crop_end(self, event):
        if self.start is None:
            return
        end = self.point(event)
        if self.mode.get() in ("斜向切线", "自由切线"):
            path = [*self.stroke, end] if self.mode.get() == "自由切线" else [self.start, end]
            self.start = None
            self.canvas.delete("draft")
            self.split_path(path, self.mode.get() == "斜向切线")
            return
        if self.mode.get() != "框选裁剪":
            self.start = None
            self.canvas.delete("draft")
            self.split_page(end, horizontal=self.mode.get() == "横向切线")
            return
        left, right = sorted((self.start[0], end[0]))
        top, bottom = sorted((self.start[1], end[1]))
        self.start = None
        self.canvas.delete("draft")
        if right-left > .01 and bottom-top > .01:
            self.crop((left, top, right, bottom))

    def split_page(self, point, horizontal):
        x, y = point
        self.split_path(((0, y), (1, y)) if horizontal else ((x, 0), (x, 1)), True)

    def split_path(self, path, straight=False):
        selected = self.tree.selection()
        if not selected:
            return
        i = int(selected[0])
        source, crop = self.pages[i]
        try:
            pieces = split_polygon(crop, path, straight)
        except ValueError as exc:
            self.status.set(str(exc))
            return
        replacement = tuple((source, rect) for rect in pieces)
        self.change(self.pages[:i] + replacement + self.pages[i+1:], (str(i),))

    def crop(self, crop):
        selected = self.tree.selection()
        if selected:
            pages = list(self.pages)
            i = int(selected[0])
            pages[i] = (pages[i][0], crop)
            self.change(pages, selected)

    def save(self):
        if self.doc is None:
            return
        path = filedialog.asksaveasfilename(parent=self.win, defaultextension=".pdf",
                                            initialfile=self.path.stem + "_edited.pdf",
                                            filetypes=[("PDF", "*.pdf")])
        if not path:
            return
        if Path(path).resolve() == self.path.resolve():
            messagebox.showerror("导出失败", "请选择不同于原文件的路径。", parent=self.win)
            return
        try:
            export_pdf(self.path, self.password, self.pages, Path(path))
        except Exception as exc:
            messagebox.showerror("导出失败", str(exc), parent=self.win)
        else:
            self.status.set("已导出 {} 页 · {}".format(len(self.pages), path))


def export_pdf(source, password, pages, destination):
    """Reorder in a fresh document and apply crops in unrotated page coordinates."""
    with fitz.open(str(source)) as doc:
        if doc.needs_pass and not doc.authenticate(password):
            raise ValueError("PDF 密码不正确。")
        seen = set()
        order = []
        for index, _ in pages:
            if isinstance(index, tuple):
                doc.new_page(width=index[0], height=index[1])
                order.append(len(doc) - 1)
            elif index in seen:
                doc.fullcopy_page(index)
                order.append(len(doc) - 1)
            else:
                seen.add(index)
                order.append(index)
        doc.select(order)
        for position, (_, crop) in enumerate(pages):
            if crop is None:
                continue
            page = doc[position]
            rect = page.rect
            if not isinstance(crop[0], (int, float)):
                clip_pdf_page(doc, page, crop)
            left, top, right, bottom = crop_bounds(crop)
            visible = fitz.Rect(left*rect.width, top*rect.height, right*rect.width, bottom*rect.height)
            unrotated = visible * page.derotation_matrix
            offset = page.cropbox_position
            page.set_cropbox(unrotated + (offset.x, offset.y, offset.x, offset.y))
        with tempfile.TemporaryDirectory(dir=destination.parent) as folder:
            staged = Path(folder) / "output.pdf"
            doc.save(str(staged), garbage=3, deflate=True, encryption=fitz.PDF_ENCRYPT_KEEP)
            os.replace(staged, destination)
