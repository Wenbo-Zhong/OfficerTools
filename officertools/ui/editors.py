"""Screen and image editing tools."""
from __future__ import annotations

import math
import tkinter as tk
import tkinter.filedialog as filedialog
from pathlib import Path
from tkinter import ttk
from . import theme
from .widgets import pill
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .tool_window import ToolWindow

class ColorTool(object):
    def __init__(self, host: ToolWindow):
        self.host = host
        self.image = None
        pill(host.win, "打开图片", self.load, host.app, primary=True).pack(anchor="w", padx=22)
        pill(host.win,"从屏幕取色",self.capture,host.app).pack(anchor="w",padx=22,pady=4)
        pill(host.win,"复制颜色",self.copy,host.app).pack(anchor="w",padx=22)
        self.canvas = tk.Canvas(host.win, background="#111", highlightthickness=0)
        bar = ttk.Scrollbar(host.win, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.canvas.pack(fill="both", expand=True, padx=14, pady=8)
        self.canvas._scroll_area = self.canvas
        self.canvas.wheel = lambda event: self.canvas.yview_scroll(int(-event.delta / 120 * 3) or (-3 if event.delta > 0 else 3), "units")
        self.canvas.bind("<Button-1>", self.pick)
        self.sample = tk.Label(host.win, text="点击图片读取原始像素", font=host.app.font, anchor="w", bg=theme.PAGE, fg=theme.INK)
        self.sample.pack(fill="x", padx=14, pady=(0, 8))

    def load(self):
        from PIL import Image

        path = filedialog.askopenfilename(parent=self.host.win)
        if not path:
            return
        self.image = Image.open(path).convert("RGB")
        self._draw()

    def _draw(self):
        from PIL import Image, ImageTk

        im = self.image
        self.canvas.update_idletasks()
        cw = max(self.canvas.winfo_width(), 200)
        ch = max(self.canvas.winfo_height(), 200)
        scale = min(cw / im.width, ch / im.height, 1)
        self.view_scale = scale
        shown = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.Resampling.LANCZOS) if scale < 0.999 else im
        self.photo = ImageTk.PhotoImage(shown)
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, anchor="nw", image=self.photo)

    def capture(self):
        from PIL import ImageGrab
        root_visible=self.host.app.root.state()!="withdrawn"
        self.host.win.withdraw()
        self.host.app.root.withdraw()
        def grab():
            try:
                self.image=ImageGrab.grab(all_screens=True).convert("RGB")
            except Exception as exc:
                self.host.write(str(exc))
            finally:
                if root_visible: self.host.app.root.deiconify()
                self.host.win.deiconify()
            if self.image: self._draw()
        self.host.win.after(200,grab)

    def copy(self):
        if hasattr(self,"hex_value"):
            self.host.win.clipboard_clear()
            self.host.win.clipboard_append(self.hex_value)

    def pick(self, event):
        if self.image is None:
            return
        x = min(self.image.width - 1, max(0, int(event.x / self.view_scale)))
        y = min(self.image.height - 1, max(0, int(event.y / self.view_scale)))
        r, g, b = self.image.getpixel((x, y))
        hexv = "#{:02X}{:02X}{:02X}".format(r, g, b)
        self.hex_value=hexv
        self.sample.configure(text="{}    RGB({}, {}, {})    像素 ({}, {}) / 原图 {}×{}".format(hexv, r, g, b, x, y, self.image.width, self.image.height), background=hexv)


class AnnotateTool(object):
    def __init__(self, host: ToolWindow):
        self.host = host
        self.color = "#e11d48"
        self.start = None
        self.strokes = []
        self.mode = tk.StringVar(value="画笔")
        self.width = tk.StringVar(value="3")
        bar = tk.Frame(host.win, bg=theme.PAGE)
        bar.pack(fill="x", padx=22, pady=6)
        pill(bar, "截取全屏", self.capture, host.app, primary=True).pack(side="left")
        pill(bar, "打开图片", self.load, host.app).pack(side="left", padx=6)
        pill(bar, "保存 PNG", self.save, host.app).pack(side="left")
        pill(bar, "撤销", self.undo, host.app).pack(side="left", padx=4)
        options=tk.Frame(host.win,bg=theme.PAGE)
        options.pack(fill="x",padx=22)
        ttk.Combobox(options,textvariable=self.mode,values=("画笔","直线","箭头","矩形","椭圆","文字"),state="readonly",width=8).pack(side="left")
        ttk.Combobox(options,textvariable=self.width,values=("1","2","3","5","8","12"),state="readonly",width=4).pack(side="left",padx=6)
        pill(options,"颜色",self.choose_color,host.app).pack(side="left")
        wrap = tk.Frame(host.win, bg=theme.PAGE)
        wrap.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(wrap, background="#111", cursor="crosshair", highlightthickness=0)
        ybar = ttk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview)
        xbar = ttk.Scrollbar(wrap, orient="horizontal", command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=ybar.set, xscrollcommand=xbar.set)
        ybar.pack(side="right", fill="y")
        xbar.pack(side="bottom", fill="x")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas._scroll_area = self.canvas
        self.canvas.wheel = lambda event, canvas=self.canvas: canvas.yview_scroll(int(-event.delta / 120 * 3) or (-3 if event.delta > 0 else 3), "units")
        self.canvas.bind("<ButtonPress-1>", self.down)
        self.canvas.bind("<B1-Motion>", self.drag)
        self.canvas.bind("<ButtonRelease-1>", self.up)

    def choose_color(self):
        from tkinter.colorchooser import askcolor
        value=askcolor(self.color,parent=self.host.win)[1]
        if value:
            self.color=value

    def undo(self):
        if self.strokes:
            self.strokes.pop()
            self.redraw_annotations()

    def redraw_annotations(self):
        from PIL import ImageDraw, ImageTk
        from officertools.engine.pdf import _cjk_font
        im=self.image.copy()
        draw=ImageDraw.Draw(im)
        for mode,points,color,width,text in self.strokes:
            if mode in ("画笔","直线","箭头"):
                draw.line(points,fill=color,width=width)
                if mode=="箭头":
                    (x0,y0),(x,y)=points[0],points[-1]
                    angle=math.atan2(y-y0,x-x0)
                    length=max(12,width*4)
                    draw.polygon([(x,y),(x-length*math.cos(angle-.45),y-length*math.sin(angle-.45)),(x-length*math.cos(angle+.45),y-length*math.sin(angle+.45))],fill=color)
            elif mode=="文字":
                draw.text(points[0],text,font=_cjk_font(max(16,width*6)),fill=color)
            else:
                (x0,y0),(x1,y1)=points[0],points[-1]
                box=(min(x0,x1),min(y0,y1),max(x0,x1),max(y0,y1))
                (draw.rectangle if mode=="矩形" else draw.ellipse)(box,outline=color,width=width)
        self.rendered=im
        self.photo=ImageTk.PhotoImage(im)
        self.canvas.delete("all")
        self.canvas.create_image(0,0,anchor="nw",image=self.photo)

    def point(self,event):
        return (self.canvas.canvasx(event.x),self.canvas.canvasy(event.y))

    def capture(self):
        from officertools.engine.common import Job
        from officertools.engine.capture import screenshot

        result = screenshot(Job("screenshot", {}, self.host.outdir()))
        self._open(result.files[0])

    def load(self):
        path = filedialog.askopenfilename(parent=self.host.win)
        if path:
            self._open(Path(path))

    def _open(self, path):
        from PIL import Image, ImageTk

        self.path = Path(path)
        self.image = Image.open(path).convert("RGB")
        self.strokes=[]
        self.rendered=self.image.copy()
        self.photo = ImageTk.PhotoImage(self.image)
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, anchor="nw", image=self.photo, tags="base")
        self.canvas.configure(scrollregion=(0, 0, self.image.width, self.image.height))
        self.host.write("原图 {}×{}，保存时不会缩小。".format(self.image.width, self.image.height))

    def down(self, event):
        if not hasattr(self,"image"):
            return
        self.start = self.point(event)
        self.points=[self.start]

    def drag(self, event):
        if not self.start:
            return
        point=self.point(event)
        if self.mode.get()=="画笔":
            self.points.append(point)
        self.canvas.delete("preview")
        coords=(*self.start,*point)
        mode=self.mode.get()
        if mode in ("矩形","椭圆"):
            (self.canvas.create_rectangle if mode=="矩形" else self.canvas.create_oval)(*coords,outline=self.color,width=int(self.width.get()),tags="preview")
        else:
            self.canvas.create_line(*(sum(self.points,()) if mode=="画笔" else coords),fill=self.color,width=int(self.width.get()),tags="preview",arrow="last" if mode=="箭头" else "none")

    def up(self, event):
        if not self.start:
            return
        from tkinter import simpledialog
        mode=self.mode.get()
        text=""
        if mode=="文字":
            text=simpledialog.askstring("文字标注","请输入文字",parent=self.host.win) or ""
        points=self.points+[self.point(event)] if mode=="画笔" else [self.start,self.point(event)]
        if mode!="文字" or text:
            self.strokes.append((mode,points,self.color,int(self.width.get()),text))
        self.redraw_annotations()
        self.start = None

    def save(self):
        if not hasattr(self, "image"):
            return
        im = self.rendered
        dest = self.host.outdir() / "annotated.png"
        im.save(dest, format="PNG")
        self.host.write("已保存 " + str(dest))


class MagnifierTool(object):
    def __init__(self, host: ToolWindow):
        self.host = host
        self.factor = tk.StringVar(value="2")
        bar = tk.Frame(host.win, bg=theme.PAGE)
        bar.pack(fill="x", padx=22, pady=6)
        tk.Label(bar, text="倍数", font=host.app.font, bg=theme.PAGE, fg=theme.MUTED).pack(side="left")
        ttk.Combobox(bar, textvariable=self.factor, values=("2", "3", "4"), width=4, state="readonly").pack(side="left", padx=6)
        pill(bar, "开始", self.loop, host.app, primary=True).pack(side="left")
        pill(bar,"停止",self.stop,host.app).pack(side="left",padx=6)
        self.canvas = tk.Canvas(host.win, background="#111", highlightthickness=0, width=480, height=320)
        self.canvas.pack(padx=8, pady=8)
        self.running = False

    def loop(self):
        if self.running:
            return
        self.running = True
        self.tick()

    def stop(self):
        self.running=False

    def tick(self):
        if not self.running or not self.host.win.winfo_exists():
            return
        from PIL import Image, ImageGrab, ImageTk

        factor = int(self.factor.get() or "2")
        x = self.host.win.winfo_pointerx()
        y = self.host.win.winfo_pointery()
        half = 80
        box = (x - half, y - half, x + half, y + half)
        try:
            im = ImageGrab.grab(bbox=box)
        except Exception as exc:
            self.host.write(str(exc))
            return
        shown = im.resize((im.width * factor, im.height * factor), Image.Resampling.NEAREST)
        self.photo = ImageTk.PhotoImage(shown)
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, anchor="nw", image=self.photo)
        self.host.win.after(80, self.tick)
