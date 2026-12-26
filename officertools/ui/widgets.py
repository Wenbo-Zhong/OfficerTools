"""Shared buttons and smooth scrolling."""
from __future__ import annotations

import math
import time
import tkinter as tk
from tkinter import ttk
from officertools.platform_support import platform_profile
from . import theme

class ScrollArea(object):
    """Vertical scroller whose wheel works over the child widgets, not only the bare canvas."""

    def __init__(self, parent, bg):
        self._animation = None
        self._target = None
        self._last_frame = 0.0
        self._inner_size = None
        self.dragging = False
        self.on_drag_end = None
        self.canvas = tk.Canvas(parent, bg=bg, highlightthickness=0, bd=0)
        self.bar = ttk.Scrollbar(
            parent, orient="vertical", command=self._scrollbar,
            style="{}.{}.Vertical.TScrollbar".format("Side" if bg == theme.SIDE else "Page", theme.CURRENT_THEME),
        )
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self.win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", self._on_inner)
        self.canvas.bind("<Configure>", self._on_canvas)
        self.canvas.bind("<Destroy>", self._destroy)
        for button in (1, 2):
            self.bar.bind(f"<ButtonPress-{button}>", self._press)
            self.bar.bind(f"<ButtonRelease-{button}>", self._release)
        self.bar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas._scroll_area = self
        self.inner._scroll_area = self

    def _on_inner(self, event):
        # Moving a canvas window also sends Configure events. Only a resize
        # changes the scroll region, and setting it again repaints the canvas.
        size = event.width, event.height
        if size == self._inner_size:
            return
        self._inner_size = size
        self._update_region()

    def _update_region(self):
        bounds = self.canvas.bbox("all")
        if bounds:
            height = max(bounds[3], self.canvas.winfo_height())
            self.canvas.configure(scrollregion=(0, 0, bounds[2], height))
            if self._target is not None:
                self._target = min(self._target, max(0, height - self.canvas.winfo_height()))

    def _on_canvas(self, event):
        self.canvas.itemconfigure(self.win, width=event.width)
        self._update_region()

    def _press(self, event):
        self._stop()
        part = self.bar.identify(event.x, event.y)
        self.dragging = part.endswith(("thumb", "grip")) or (event.num == 2 and part.endswith("trough"))

    def _release(self, _event):
        if self.dragging and self.on_drag_end is not None:
            self.on_drag_end()
        self._stop()

    def _destroy(self, _event):
        self.on_drag_end = None
        self._stop()

    def _stop(self):
        if self._animation is not None:
            self.canvas.after_cancel(self._animation)
            self._animation = None
        self.dragging = False
        self._target = None

    def reset(self):
        self._stop()
        self.canvas.yview_moveto(0)

    def _scrollbar(self, *args):
        if not self.dragging or args[0] != "moveto":
            self._stop()
        self.canvas.yview(*args)

    def _frame(self):
        self._animation = None
        if self._target is None:
            return
        height = max(self.inner.winfo_height(), self.canvas.winfo_height())
        self._target = max(0, min(self._target, height - self.canvas.winfo_height()))
        position = self.canvas.yview()[0] * height
        now = time.perf_counter()
        elapsed = min(0.05, now - self._last_frame)
        self._last_frame = now
        remaining = self._target - position
        if abs(remaining) <= 1:
            self.canvas.yview_moveto(self._target / height)
            self._stop()
            return
        step = remaining * (1 - math.exp(-elapsed / 0.055))
        # Canvas positions are integral pixels; avoid rounding away the last steps.
        if abs(step) < 1:
            step = math.copysign(1, remaining)
        self.canvas.yview_moveto((position + step) / height)
        # A 16 ms timeout can take two timer ticks on Windows. Movement is
        # still based on elapsed time, independent of the callback frequency.
        self._animation = self.canvas.after(12, self._frame)

    def wheel(self, event):
        distance = platform_profile().wheel_distance(event)
        if not distance or self.dragging:
            return
        height = max(self.inner.winfo_height(), self.canvas.winfo_height())
        scale = float(self.canvas.tk.call("tk", "scaling")) * 72 / 96
        position = self.canvas.yview()[0] * height
        origin = self._target if self._target is not None else position
        self._target = max(0, min(origin + distance * scale, height - self.canvas.winfo_height()))
        if self._target == position:
            self._stop()
            return
        if self._animation is None:
            self._last_frame = time.perf_counter()
            self._animation = self.canvas.after(12, self._frame)

    def touchpad(self, _event, delta_x, delta_y):
        self._stop()
        self.canvas.tk.call("tk::ScrollByPixels", str(self.canvas), delta_x, delta_y)


def install_wheel(root):
    def on_wheel(event):
        x, y = root.winfo_pointerxy()
        widget = root.winfo_containing(x, y)
        while widget is not None:
            if isinstance(widget, tk.Text):
                return
            area = getattr(widget, "_scroll_area", None)
            if area is not None:
                area.wheel(event)
                return "break"
            widget = getattr(widget, "master", None)

    root.bind_all("<MouseWheel>", on_wheel)
    root.bind_all("<Button-4>", on_wheel)
    root.bind_all("<Button-5>", on_wheel)

    def on_touchpad(event):
        widget = getattr(event, "widget", None)
        if widget is None:
            x, y = root.winfo_pointerxy()
            widget = root.winfo_containing(x, y)
        while widget is not None:
            if isinstance(widget, tk.Text):
                return
            area = getattr(widget, "_scroll_area", None)
            if area is not None:
                try:
                    dx, dy = root.tk.call("tk::PreciseScrollDeltas", event.delta)
                    dx, dy = float(dx), float(dy)
                except (tk.TclError, TypeError, ValueError):
                    return "break"
                handler = getattr(area, "touchpad", None)
                if handler:
                    handler(event, dx, dy)
                else:
                    canvas = getattr(area, "canvas", area)
                    canvas.tk.call("tk::ScrollByPixels", str(canvas), dx, dy)
                return "break"
            widget = getattr(widget, "master", None)

    # Tk 9 emits high-resolution trackpad input as a separate event. Older
    # Tk releases do not recognize this binding, so keep mouse-wheel support.
    try:
        root.bind_all("<TouchpadScroll>", on_touchpad)
    except tk.TclError:
        pass


def pill(parent, text, command, app, primary=False):
    if platform_profile().native_buttons:
        return ttk.Button(
            parent, text=text, command=command, style="TButton",
            default="active" if primary else "normal", cursor="hand2",
        )
    return ttk.Button(
        parent, text=text, command=command,
        style="Primary.Pill.TButton" if primary else "Pill.TButton",
        cursor="hand2",
    )
