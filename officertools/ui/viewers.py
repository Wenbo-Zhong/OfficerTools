"""Image and PDF viewing controls."""
from __future__ import annotations

import tkinter as tk
import tkinter.filedialog as filedialog
from tkinter import ttk
from officertools.platform_support import platform_profile
from . import theme
from .widgets import pill
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .tool_window import ToolWindow

class ViewerTool(object):
    def __init__(self, host: ToolWindow):
        self.host = host
        self.zoom = 1.0
        bar = tk.Frame(host.win, bg=theme.PAGE)
        bar.pack(fill="x", padx=22)
        pill(bar, "打开", self.load, host.app, primary=True).pack(side="left")
        pill(bar, "100%", lambda: self.set_zoom(1), host.app).pack(side="left", padx=6)
        pill(bar, "放大", lambda: self.set_zoom(self.zoom * 1.25), host.app).pack(side="left")
        pill(bar, "缩小", lambda: self.set_zoom(self.zoom / 1.25), host.app).pack(side="left", padx=6)
        wrap = tk.Frame(host.win, bg=theme.PAGE)
        wrap.pack(fill="both", expand=True, padx=14, pady=8)
        self.canvas = tk.Canvas(wrap, background="#20242a", highlightthickness=0)
        ybar = ttk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview)
        xbar = ttk.Scrollbar(wrap, orient="horizontal", command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=ybar.set, xscrollcommand=xbar.set)
        ybar.pack(side="right", fill="y")
        xbar.pack(side="bottom", fill="x")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas._scroll_area = self.canvas

        self.canvas.wheel = self._wheel
        self.canvas.touchpad = self._touchpad

    def _touchpad(self, _event, delta_x, delta_y):
        self.canvas.tk.call("tk::ScrollByPixels", str(self.canvas), delta_x, delta_y)

    def _wheel(self, event):
        delta = getattr(event, "delta", 0)
        if getattr(event, "num", None) == 4:
            step = -3
        elif getattr(event, "num", None) == 5:
            step = 3
        elif delta:
            step = int(-delta / 120 * 3) or (-3 if delta > 0 else 3)
        else:
            return
        if getattr(event, "state", 0) & 0x1:
            self.canvas.xview_scroll(step, "units")
        else:
            self.canvas.yview_scroll(step, "units")

    def load(self):
        from PIL import Image

        path = filedialog.askopenfilename(parent=self.host.win)
        if path:
            self.image = Image.open(path).convert("RGB")
            self.zoom = 1.0
            self.redraw()

    def set_zoom(self, zoom):
        self.zoom = max(0.1, min(8, zoom))
        self.redraw()

    def redraw(self):
        from PIL import Image, ImageTk

        if not hasattr(self, "image"):
            return
        w = max(1, int(self.image.width * self.zoom))
        h = max(1, int(self.image.height * self.zoom))
        shown = self.image.resize((w, h), Image.Resampling.NEAREST if self.zoom >= 1 else Image.Resampling.LANCZOS)
        self.photo = ImageTk.PhotoImage(shown)
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, anchor="nw", image=self.photo)
        self.canvas.configure(scrollregion=(0, 0, w, h))


class PdfViewerTool(ViewerTool):
    def __init__(self, host):
        super().__init__(host)
        self.document = None
        self.page = 0
        self.page_number = tk.StringVar(value="1")
        self.search = tk.StringVar()
        if platform_profile().pdf_search_row:
            navigation = tk.Frame(host.win, bg=theme.PAGE)
            navigation.pack(fill="x", padx=22, pady=(4, 1))
            search_bar = tk.Frame(host.win, bg=theme.PAGE)
            search_bar.pack(fill="x", padx=22, pady=(1, 4))
        else:
            navigation = tk.Frame(host.win, bg=theme.PAGE)
            navigation.pack(fill="x", padx=22, pady=4)
            search_bar = navigation
        pill(navigation,"上一页",lambda:self.go(self.page-1),host.app).pack(side="left")
        pill(navigation,"下一页",lambda:self.go(self.page+1),host.app).pack(side="left",padx=4)
        tk.Entry(navigation,textvariable=self.page_number,width=5).pack(side="left")
        pill(navigation,"跳页",self.jump,host.app).pack(side="left",padx=4)
        tk.Entry(search_bar,textvariable=self.search,width=14).pack(side="left")
        pill(search_bar,"查找下一页",self.find,host.app).pack(side="left",padx=4)
        self.canvas.wheel = self._wheel_page
        self.canvas.touchpad = self._touchpad_page
        host.win.bind("<Destroy>",self.close,add="+")

    def _wheel_page(self, event):
        """Scroll within a page, then let macOS wheel/trackpad gestures change pages."""
        if not platform_profile().pdf_wheel_changes_page or not self.document:
            return self._wheel(event)
        number = getattr(event, "num", None)
        delta = getattr(event, "delta", 0)
        direction = -1 if number == 4 or delta > 0 else 1 if number == 5 or delta < 0 else 0
        if not direction:
            return
        first, last = self.canvas.yview()
        at_edge = (direction > 0 and last >= 0.999) or (direction < 0 and first <= 0.001)
        if at_edge:
            next_page = self.page + direction
            if 0 <= next_page < len(self.document):
                self.go(next_page)
                self.canvas.yview_moveto(0 if direction > 0 else 1)
            return
        step = -3 if direction < 0 else 3
        self.canvas.yview_scroll(step, "units")

    def _touchpad_page(self, event, delta_x, delta_y):
        if not self.document or not delta_y:
            return self._touchpad(event, delta_x, delta_y)
        first, last = self.canvas.yview()
        direction = 1 if delta_y < 0 else -1
        at_edge = (direction > 0 and last >= 0.999) or (direction < 0 and first <= 0.001)
        if at_edge:
            next_page = self.page + direction
            if 0 <= next_page < len(self.document):
                self.go(next_page)
                self.canvas.yview_moveto(0 if direction > 0 else 1)
            return
        self._touchpad(event, delta_x, delta_y)

    def close(self,event):
        if event.widget == self.host.win and self.document:
            self.document.close()
            self.document=None

    def load(self):
        import fitz
        from tkinter import simpledialog, messagebox
        path=filedialog.askopenfilename(parent=self.host.win,filetypes=[("PDF","*.pdf")])
        if not path:
            return
        try:
            document=fitz.open(path)
            if document.needs_pass:
                password=simpledialog.askstring("打开 PDF","请输入打开密码",show="•",parent=self.host.win)
                if not password or not document.authenticate(password):
                    document.close()
                    raise RuntimeError("密码不正确或已取消。")
            if self.document:
                self.document.close()
            self.document=document
            self.go(0)
        except Exception as exc:
            messagebox.showerror("无法打开 PDF",str(exc),parent=self.host.win)

    def jump(self):
        try:
            self.go(int(self.page_number.get())-1)
        except ValueError:
            self.host.write("请输入有效页码。")

    def go(self,index):
        if not self.document:
            return
        self.page=max(0,min(len(self.document)-1,index))
        from officertools.engine.pdf.document import page_image
        self.image=page_image(self.document[self.page],120)
        self.page_number.set(str(self.page+1))
        self.redraw()
        self.canvas.yview_moveto(0)
        self.host.write("第 {} / {} 页".format(self.page+1,len(self.document)))

    def find(self):
        if not self.document or not self.search.get():
            return
        text=self.search.get().casefold()
        for offset in range(1,len(self.document)+1):
            index=(self.page+offset)%len(self.document)
            if text in self.document[index].get_text().casefold():
                self.go(index)
                return
        self.host.write("未找到文字。扫描页需要先识别文字。")
